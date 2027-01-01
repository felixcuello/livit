"""Public API of Livit (/v1). Every store calls it with its own key.

Public keys work only from the sites listed in the store. Secret keys work only from servers.
The embedded try-on sends a token instead, made by app/embed.py from the public key of the store.
"""

from flask import Blueprint, Response, current_app, g, jsonify, request

from app.models.store import KEY_PUBLIC, KEY_SECRET
from app.services.analytics import find_visit, record_product_search, start_visit
from app.services.catalog import find_by_sku, find_product, product_to_dict, search_products
from app.services.detector import (
    LOADING_RETRY_SECONDS,
    DetectorNotReadyError,
    InvalidImageError,
    clamp_threshold,
    get_detector,
    load_image,
)
from app.services.embed import EMBED_TOKEN_PREFIX, find_key_of_embed_token
from app.services.replacement import ReplacementError
from app.services.stores import find_api_key, touch_api_key
from app.services.tryon import detect_in_photo, replace_in_photo
from app.services.usage import MINUTE, REPLACEMENTS, LimitExceededError, count_request

bp = Blueprint("api", __name__, url_prefix="/v1")

VISIT_HEADER = "X-Livit-Visit"
MAX_LABEL_LENGTH = 128
MAX_SAMPLE_LENGTH = 64
PREFLIGHT_CACHE_SECONDS = 600


def api_error(status: int, code: str, message: str):
    """Build the JSON error of the API: a stable code for programs and a text for people."""
    response = jsonify({"error": {"code": code, "message": message}})
    response.status_code = status
    return response


@bp.before_request
def authenticate():
    """Identify the store by its key, check where the call comes from and count it."""
    if request.method == "OPTIONS":
        # Browsers ask permission without sending the key; the real request is checked later.
        response = current_app.make_default_options_response()
        response.headers["Access-Control-Allow-Origin"] = request.headers.get("Origin", "*")
        response.headers["Access-Control-Allow-Methods"] = "GET, POST"
        response.headers["Access-Control-Allow-Headers"] = f"Authorization, {VISIT_HEADER}"
        response.headers["Access-Control-Max-Age"] = str(PREFLIGHT_CACHE_SECONDS)
        response.headers["Vary"] = "Origin"
        return response

    scheme, _, text = request.headers.get("Authorization", "").partition(" ")
    text = text.strip() if scheme.lower() == "bearer" else ""
    is_embedded = text.startswith(EMBED_TOKEN_PREFIX)
    api_key = find_key_of_embed_token(text) if is_embedded else find_api_key(text) if text else None
    if api_key is None and is_embedded:
        return api_error(401, "embed_expired", "La sesión del probador venció. Volvé a cargar la página.")
    if api_key is None:
        return api_error(401, "invalid_key", "La API key no existe o fue revocada.")

    store = api_key.store
    origin = request.headers.get("Origin")
    # The embedded page is Livit's own, and it was only given to the sites of the store.
    if api_key.kind == KEY_PUBLIC and not is_embedded:
        if origin not in store.allowed_origins:
            return api_error(403, "origin_not_allowed", "Este sitio no está habilitado para usar la API key.")
        g.allowed_origin = origin
    elif api_key.kind == KEY_SECRET and origin is not None:
        return api_error(403, "secret_key_in_browser", "Las keys secretas solo se usan desde un servidor.")

    if not store.is_active:
        return api_error(403, "store_suspended", "La cuenta está suspendida.")
    try:
        count_request(store)
    except LimitExceededError as error:
        return limit_error(error)
    touch_api_key(api_key)

    g.store = store
    g.key_kind = api_key.kind
    g.visit = None
    visit_uuid = request.headers.get(VISIT_HEADER)
    if visit_uuid:
        g.visit = find_visit(store, visit_uuid)
        if g.visit is None:
            return api_error(400, "invalid_visit", "La visita no existe.")
    return None


@bp.after_request
def allow_origin(response: Response) -> Response:
    # Errors are sent with the header too, so the store's page can read them.
    if "allowed_origin" in g:
        response.headers["Access-Control-Allow-Origin"] = g.allowed_origin
        response.headers["Access-Control-Expose-Headers"] = "Retry-After"
        response.headers["Vary"] = "Origin"
    response.headers["Cache-Control"] = "no-store"
    return response


def limit_error(error: LimitExceededError):
    if error.period == MINUTE:
        response = api_error(429, "rate_limited", "Demasiadas solicitudes. Probá de nuevo en un minuto.")
    elif error.metric == REPLACEMENTS:
        response = api_error(429, "replacement_limit", "Se alcanzó el límite mensual de reemplazos.")
    else:
        response = api_error(429, "request_limit", "Se alcanzó el límite mensual de solicitudes.")
    response.headers["Retry-After"] = str(error.retry_after)
    return response


@bp.errorhandler(DetectorNotReadyError)
def detector_not_ready(error):
    if error.failed:
        response = api_error(503, "detector_unavailable", "No se pudo cargar el modelo que detecta los objetos.")
    else:
        response = api_error(503, "detector_loading", "El modelo que detecta los objetos se está cargando. Probá en unos minutos.")
    response.headers["Retry-After"] = str(LOADING_RETRY_SECONDS)
    return response


def with_absolute_photos(product: dict) -> dict:
    # The API is used from other sites, so relative photo links would point to the wrong host.
    base = current_app.config["PUBLIC_BASE_URL"] or request.url_root.rstrip("/")
    return {**product, "images": [f"{base}{path}" for path in product["images"]]}


@bp.post("/visits")
def create_visit():
    """Start a visit. Its id goes in the X-Livit-Visit header of the calls that follow."""
    visit = start_visit(g.store)
    if visit is None:
        return api_error(503, "unavailable", "No se pudo iniciar la visita. Intentá nuevamente.")
    return jsonify({"visit_id": visit.uuid}), 201


@bp.post("/detect")
def detect():
    """Detect the objects of the photo sent in the "image" field.

    "sample" is the name of the photo when it is one of the site's examples and not the user's.
    """
    uploaded = request.files.get("image")
    if uploaded is None:
        return api_error(400, "missing_image", "Falta la imagen.")
    get_detector()  # refuses the photo at once, before starting a visit, if the model is not ready
    try:
        image = load_image(uploaded.read())
    except InvalidImageError:
        return api_error(400, "invalid_image", "La imagen no es válida o está dañada.")
    threshold = clamp_threshold(request.form.get("threshold", type=float))
    width, height = image.size
    visit = g.visit or start_visit(g.store)
    sample_id = (request.form.get("sample") or "").strip()[:MAX_SAMPLE_LENGTH] or None
    objects = detect_in_photo(g.store, visit, image, threshold, sample_id=sample_id)
    return jsonify(
        {
            "visit_id": visit.uuid if visit else None,
            "image": {"width": width, "height": height},
            "objects": [
                {key: obj[key] for key in ("id", "label", "confidence", "box")} for obj in objects
            ],
        }
    )


@bp.get("/products")
def products():
    """Return the store's products that match the label of an object, or the one of a SKU."""
    sku = request.args.get("sku")
    if sku is not None:
        product = find_by_sku(g.store.id, sku)
        if product is None:
            return api_error(404, "product_not_found", "El producto no existe.")
        return jsonify({"sku": sku, "products": [with_absolute_photos(product_to_dict(product))]})
    label = (request.args.get("label") or "").strip()
    if not label or len(label) > MAX_LABEL_LENGTH:
        return api_error(400, "invalid_label", "Falta el tipo de objeto, o es demasiado largo.")
    results = [
        with_absolute_photos(product_to_dict(product))
        for product in search_products(g.store.id, label)
    ]
    record_product_search(g.store, g.visit, label, len(results))
    return jsonify({"label": label, "products": results})


@bp.post("/replace")
def replace():
    """Replace an object of the photo with a product of the store. Returns a PNG image."""
    uploaded = request.files.get("image")
    label = (request.form.get("label") or "").strip()
    box = {key: request.form.get(key, type=int) for key in ("xmin", "ymin", "xmax", "ymax")}
    if uploaded is None:
        return api_error(400, "missing_image", "Falta la imagen.")
    if not label or len(label) > MAX_LABEL_LENGTH:
        return api_error(400, "invalid_label", "Falta el tipo de objeto, o es demasiado largo.")
    if None in box.values() or box["xmin"] >= box["xmax"] or box["ymin"] >= box["ymax"]:
        return api_error(400, "invalid_box", "La posición del objeto no es válida.")
    product = find_product(g.store.id, request.form.get("product_uuid", ""))
    if product is None:
        return api_error(404, "product_not_found", "El producto no existe.")
    width = request.form.get("image_width", type=int)
    height = request.form.get("image_height", type=int)
    box_image_size = (width, height) if width and height and width > 0 and height > 0 else None

    try:
        result = replace_in_photo(
            g.store, g.visit, uploaded.read(), product, label, box, box_image_size
        )
    except InvalidImageError:
        return api_error(400, "invalid_image", "La imagen no es válida o está dañada.")
    except LimitExceededError as error:
        return limit_error(error)
    except ReplacementError as error:
        return api_error(502, "replacement_failed", str(error))
    return Response(result.png, mimetype="image/png")
