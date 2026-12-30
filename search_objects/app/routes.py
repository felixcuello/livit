import mimetypes
import re

from botocore.exceptions import BotoCoreError, ClientError
from flask import Blueprint, Response, abort, current_app, render_template, request, url_for
from sqlalchemy import select

from app.extensions import db
from app.models import Store
from app.panel_common import analytics_answer
from app.services.auth import require_livit_admin
from app.services.storage import download_image

bp = Blueprint("main", __name__)

# Bucket keys are "<store>/<sku>/<file>". Only plain segments are served, never "." or "..".
MEDIA_KEY_PATTERN = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+")
MEDIA_CACHE_SECONDS = 3600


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
