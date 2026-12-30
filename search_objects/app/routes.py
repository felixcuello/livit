import mimetypes
import re

from botocore.exceptions import BotoCoreError, ClientError
from flask import Blueprint, Response, abort, current_app, jsonify, render_template, request, url_for
from sqlalchemy import select

from app.extensions import db
from app.models import Store
from app.panel_common import analytics_answer
from app.services.analytics import find_visit, record_product_search, start_visit
from app.services.auth import require_livit_admin
from app.services.catalog import find_product, product_to_dict, search_products
from app.services.detector import InvalidImageError, clamp_threshold, load_image
from app.services.overlay import (
    assign_display_names,
    attach_search_urls,
    encode_jpeg_data_uri,
    overlay_objects,
)
from app.services.replacement import ReplacementError
from app.services.samples import read_sample
from app.services.storage import download_image
from app.services.stores import default_store
from app.services.tryon import detect_in_photo, replace_in_photo
from app.services.usage import LimitExceededError, count_request

bp = Blueprint("main", __name__)

# Bucket keys are "<provider>/<sku>/<file>". Only plain segments are served, never "." or "..".
MEDIA_KEY_PATTERN = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+")
MEDIA_CACHE_SECONDS = 3600


def _render(
    *,
    error=None,
    threshold=None,
    objects=None,
    overlays=None,
    image_src=None,
    image_width=None,
    image_height=None,
    status=200,
):
    if threshold is None:
        threshold = current_app.config["DEFAULT_THRESHOLD"]
    return (
        render_template(
            "detect.html",
            error=error,
            threshold=threshold,
            objects=objects,
            overlays=overlays or [],
            image_src=image_src,
            image_width=image_width,
            image_height=image_height,
        ),
        status,
    )


UNAVAILABLE_MESSAGE = "El servicio no está disponible en este momento. Intente más tarde."


def _site_store() -> tuple[Store | None, int]:
    """Count one request of the built-in site against its store.

    Returns the store and 200, or None and the status to answer with.
    """
    store = default_store()
    if store is None or not store.is_active:
        return None, 503
    try:
        count_request(store)
    except LimitExceededError:
        return None, 429
    return store, 200


def _requested_image_bytes() -> bytes | None:
    """Return the bytes of the sample chosen in the form, or of the uploaded file.

    A sample id wins over a file. Returns None when there is no usable image.
    """
    sample_id = request.form.get("sample")
    if sample_id:
        return read_sample(sample_id)
    uploaded = request.files.get("image")
    if uploaded is None or not uploaded.filename:
        return None
    return uploaded.read()


@bp.get("/")
def index():
    return _render()


@bp.post("/detect")
def detect():
    threshold = clamp_threshold(request.form.get("threshold", type=float))
    image_bytes = _requested_image_bytes()
    if image_bytes is None:
        return _render(
            error="Debe seleccionar una imagen para continuar.",
            threshold=threshold,
            status=400,
        )
    store, status = _site_store()
    if store is None:
        return _render(error=UNAVAILABLE_MESSAGE, threshold=threshold, status=status)

    try:
        image = load_image(image_bytes)
    except InvalidImageError:
        return _render(
            error="La imagen no es válida o está dañada.",
            threshold=threshold,
            status=400,
        )

    image_width, image_height = image.size
    visit = start_visit(store)
    objects = detect_in_photo(
        store, visit, image, threshold, sample_id=request.form.get("sample") or None
    )
    assign_display_names(objects)
    attach_search_urls(objects, visit.uuid if visit else None)
    overlays = overlay_objects(objects, image_width, image_height)
    return _render(
        threshold=threshold,
        objects=objects,
        overlays=overlays,
        image_src=encode_jpeg_data_uri(image),
        image_width=image_width,
        image_height=image_height,
    )


@bp.post("/replace")
def replace():
    """Replace a detected object of the uploaded image with a catalog product.

    Returns the new image as PNG, or a JSON error with a message for the user.
    """
    store, status = _site_store()
    if store is None:
        return jsonify({"error": UNAVAILABLE_MESSAGE}), status
    uploaded = request.files.get("image")
    product = find_product(store.id, request.form.get("product_uuid", ""))
    box = {key: request.form.get(key, type=int) for key in ("xmin", "ymin", "xmax", "ymax")}
    label = (request.form.get("label") or "").strip()
    # Size of the photo the box belongs to; it differs from the sent image when replacing again.
    box_width = request.form.get("image_width", type=int)
    box_height = request.form.get("image_height", type=int)
    box_image_size = (box_width, box_height) if box_width and box_height else None
    if uploaded is None or product is None or not label or None in box.values():
        return jsonify({"error": "Faltan datos para reemplazar el objeto."}), 400

    try:
        visit = find_visit(store, request.form.get("visit"))
        result = replace_in_photo(
            store, visit, uploaded.read(), product, label, box, box_image_size
        )
    except InvalidImageError:
        return jsonify({"error": "La imagen no es válida o está dañada."}), 400
    except ReplacementError as error:
        return jsonify({"error": str(error)}), 502
    except LimitExceededError:
        return jsonify({"error": UNAVAILABLE_MESSAGE}), 429
    return Response(result.png, mimetype="image/png")


@bp.get("/object_search")
def object_search():
    """Return the catalog products that match the label of a selected detection.

    The box is echoed back for the later replace step; the search only uses the label.
    """
    store, status = _site_store()
    if store is None:
        return jsonify({"error": UNAVAILABLE_MESSAGE}), status
    query = (request.args.get("q") or "").strip()
    box = {
        "xmin": request.args.get("xmin", type=int),
        "ymin": request.args.get("ymin", type=int),
        "xmax": request.args.get("xmax", type=int),
        "ymax": request.args.get("ymax", type=int),
    }
    results = [product_to_dict(product) for product in search_products(store.id, query)]
    record_product_search(store, find_visit(store, request.args.get("visit")), query, len(results))
    return jsonify({"query": query, "box": box, "results": results})


def _requested_store() -> Store | None:
    """Return the store chosen in the analytics page, or None for all of them."""
    uuid = request.args.get("store")
    if not uuid:
        return None
    store = db.session.scalar(select(Store).where(Store.uuid == uuid))
    if store is None:
        abort(404)
    return store


@bp.get("/analytics")
@require_livit_admin
def analytics():
    """Live usage dashboard of one store or all; the page polls /analytics/data for its numbers."""
    return render_template(
        "analytics.html",
        selected=_requested_store(),
        stores=db.session.scalars(select(Store).order_by(Store.name, Store.id)).all(),
        data_url=url_for("main.analytics_data"),
        back_url=url_for("admin.stores"),
    )


@bp.get("/analytics/data")
@require_livit_admin
def analytics_data():
    return analytics_answer(_requested_store())


@bp.get("/media/<path:key>")
def media(key):
    """Serve a product photo from the bucket, so browsers never need to reach the bucket itself.

    Only keys made of plain path segments that point to an image type are served.
    """
    content_type = mimetypes.guess_type(key)[0] or ""
    if not MEDIA_KEY_PATTERN.fullmatch(key) or not content_type.startswith("image/"):
        abort(404)
    try:
        data = download_image(key)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            abort(404)
        current_app.logger.exception("Bucket read failed for %s", key)
        abort(502)
    except BotoCoreError:
        current_app.logger.exception("Bucket unreachable for %s", key)
        abort(502)
    response = Response(data, mimetype=content_type)
    response.headers["Cache-Control"] = f"public, max-age={MEDIA_CACHE_SECONDS}"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
