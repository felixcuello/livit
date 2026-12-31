"""Client panel (/panel): the users of a store see its usage and manage its API keys.

Its analytics are a paid service that Livit turns on for each store.

The store always comes from the logged in user, never from the request. Limits, sites and the
status of the store are read only here: only Livit admins change them. The look of the embedded
try-on can be changed by both.
"""

from flask import Blueprint, flash, g, redirect, render_template, url_for

from app.panel_common import (
    analytics_answer,
    issue_requested_key,
    protect,
    revoke_requested_key,
    save_requested_brand,
    usage_context,
)
from app.services.auth import require_client

bp = Blueprint("panel", __name__, url_prefix="/panel")
protect(bp)


def _render(new_key: str | None = None):
    store = g.user.store
    return render_template("client_panel.html", store=store, new_key=new_key, **usage_context(store))


@bp.get("/")
@require_client
def home():
    return _render()


@bp.get("/analytics")
@require_client
def analytics():
    if not g.user.store.analytics_enabled:
        return redirect(url_for("panel.home"))
    return render_template(
        "analytics.html",
        selected=g.user.store,
        data_url=url_for("panel.analytics_data"),
        back_url=url_for("panel.home"),
    )


@bp.get("/analytics/data")
@require_client
def analytics_data():
    if not g.user.store.analytics_enabled:
        return redirect(url_for("panel.home"))
    return analytics_answer(g.user.store)


@bp.post("/keys")
@require_client
def issue_key():
    return _render(new_key=issue_requested_key(g.user.store, g.user))


@bp.post("/keys/revoke")
@require_client
def revoke_key():
    revoke_requested_key(g.user.store)
    flash("La key dejó de funcionar.", "ok")
    return redirect(url_for("panel.home"))


@bp.post("/brand")
@require_client
def save_brand():
    save_requested_brand(g.user.store)
    return redirect(url_for("panel.home"))
