"""Client panel (/panel): the users of a store see its usage and manage its API keys.

The store always comes from the logged in user, never from the request. Limits, sites and the
status of the store are read only here: only Livit admins change them.
"""

from flask import Blueprint, flash, g, redirect, render_template, url_for

from app.panel_common import issue_requested_key, protect, revoke_requested_key, usage_context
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
