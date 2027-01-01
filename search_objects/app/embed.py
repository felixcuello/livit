"""Embedded try-on: the page that stores insert in their sites, and the script that opens it."""

from flask import Blueprint, current_app, render_template, request

from app.models.store import KEY_PUBLIC
from app.services.branding import DEFAULT_COLOR, text_color_on
from app.services.embed import embed_token
from app.services.storage import public_url
from app.services.stores import find_api_key

bp = Blueprint("embed", __name__)

SCRIPT_CACHE_SECONDS = 3600
PAGE_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
    "img-src 'self' blob: data:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors {ancestors}"
)


def _answer(page: str, status: int, ancestors: str):
    response = current_app.make_response((page, status))
    response.headers["Content-Security-Policy"] = PAGE_POLICY.format(ancestors=ancestors)
    # The page carries a token, so no cache may give it to another site.
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "strict-origin"
    return response


def _unavailable(status: int):
    return _answer(render_template("embed_unavailable.html"), status, "*")


@bp.get("/embed")
def page():
    """The try-on of the store that owns the public key (?key=), with an optional ?sku=."""
    if not current_app.config["SECRET_KEY"]:
        current_app.logger.error("SECRET_KEY is needed to serve the embedded try-on")
        return _unavailable(503)
    api_key = find_api_key(request.args.get("key", ""))
    if api_key is None or api_key.kind != KEY_PUBLIC or not api_key.store.is_active:
        return _unavailable(403)
    # Browsers check frame-ancestors only inside other pages, so opening it alone is refused here.
    if request.headers.get("Sec-Fetch-Dest", "iframe") != "iframe":
        return _unavailable(403)
    store = api_key.store
    color = store.brand_color or DEFAULT_COLOR
    page = render_template(
        "embed.html",
        store=store,
        token=embed_token(api_key),
        sku=request.args.get("sku", ""),
        is_dialog=request.args.get("mode") == "dialog",
        logo=public_url(store.brand_logo) if store.brand_logo else None,
        color=color,
        text_color=text_color_on(color),
    )
    return _answer(page, 200, " ".join(store.allowed_origins) or "'none'")


@bp.get("/embed.js")
def script():
    """The script that the stores load. Its address must not change."""
    response = current_app.send_static_file("js/embed_loader.js")
    response.headers["Cache-Control"] = f"public, max-age={SCRIPT_CACHE_SECONDS}"
    return response
