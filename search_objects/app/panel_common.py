"""What the login, the Livit admin and the client panel share."""

from botocore.exceptions import BotoCoreError, ClientError
from flask import Blueprint, abort, current_app, flash, jsonify, request

from app.models import Store, User
from app.models.store import KEY_KINDS, KEY_SLOTS
from app.services.analytics import InvalidTimeframeError, build_snapshot, resolve_window
from app.services.auth import check_csrf, csrf_token, require_secret_key
from app.services.branding import BrandDataError, save_brand
from app.services.stores import issue_api_key, revoke_api_key
from app.services.storage import public_url
from app.services.usage import daily_totals, month_totals

USAGE_DAYS = 14


def protect(bp: Blueprint) -> None:
    """Check every form of the blueprint, and keep its pages out of caches and frames."""

    @bp.before_request
    def protect_forms():
        require_secret_key()
        if request.method == "POST":
            check_csrf()

    @bp.after_request
    def protect_pages(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        return response


def usage_context(store: Store) -> dict:
    return {
        "month": month_totals([store.id])[store.id],
        "days": daily_totals(store.id, USAGE_DAYS),
    }


def analytics_answer(store: Store | None):
    """Answer the numbers of the analytics page as JSON, for one store or for all of them.

    The timeframe is a preset (?range=1d) or a custom window (?from=...&to=..., ISO 8601).
    Never cached, so the page stays live.
    """
    try:
        window = resolve_window(
            request.args.get("range"), request.args.get("from"), request.args.get("to")
        )
    except InvalidTimeframeError as error:
        return jsonify({"error": str(error)}), 400
    response = jsonify(build_snapshot(*window, store_id=store.id if store else None))
    response.headers["Cache-Control"] = "no-store"
    return response


def _requested_slot() -> tuple[str, str]:
    kind, slot = request.form.get("kind"), request.form.get("slot")
    if kind not in KEY_KINDS or slot not in KEY_SLOTS:
        abort(400)
    return kind, slot


def issue_requested_key(store: Store, user: User) -> str:
    """Create or replace the key named in the form and return its text."""
    return issue_api_key(store, *_requested_slot(), issued_by=user.email)


def revoke_requested_key(store: Store) -> None:
    revoke_api_key(store, *_requested_slot())


def save_requested_brand(store: Store) -> None:
    """Save the color and the logo of the form, and tell the person how it went."""
    logo = request.files.get("logo")
    try:
        save_brand(
            store,
            color=request.form.get("brand_color", ""),
            logo=logo.read() if logo else None,
            remove_logo="remove_logo" in request.form,
        )
    except BrandDataError as error:
        flash(str(error), "error")
    except (BotoCoreError, ClientError):
        current_app.logger.exception("The logo could not be stored")
        flash("No se pudo guardar el logo. Intentá nuevamente.", "error")
    else:
        flash("Cambios guardados.", "ok")


def register_helpers(app) -> None:
    app.jinja_env.globals["csrf_token"] = csrf_token
    app.jinja_env.globals["livit_url"] = lambda: (
        current_app.config["PUBLIC_BASE_URL"] or request.url_root.rstrip("/")
    )
    app.jinja_env.globals["media_url"] = public_url
    app.jinja_env.filters["thousands"] = lambda value: f"{value:,}".replace(",", ".")
    app.jinja_env.filters["usd"] = lambda value: (
        "Sin datos" if value is None else f"USD {value:.2f}".replace(".", ",")
    )
