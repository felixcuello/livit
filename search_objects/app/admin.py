"""Livit admin (/admin): every store, with its limits, usage, users and API keys."""

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import DemoRequest, Product, Store, User
from app.models.store import (
    DEFAULT_REPLACEMENTS_PER_MONTH,
    DEFAULT_REQUESTS_PER_MINUTE,
    DEFAULT_REQUESTS_PER_MONTH,
    STORE_ACTIVE,
    STORE_SUSPENDED,
)
from app.panel_common import (
    issue_requested_key,
    protect,
    revoke_requested_key,
    save_requested_brand,
    usage_context,
)
from app.services.auth import (
    UserDataError,
    create_client_user,
    password_link_token,
    require_livit_admin,
)
from app.services.costs import month_image_costs
from app.services.stores import StoreDataError, parse_origins, validate_slug
from app.services.usage import month_totals

bp = Blueprint("admin", __name__, url_prefix="/admin")
protect(bp)

MAX_LIMIT = 100_000_000
DEMO_REQUESTS_SHOWN = 200
LIMIT_FIELDS = {
    "requests_per_minute": DEFAULT_REQUESTS_PER_MINUTE,
    "requests_per_month": DEFAULT_REQUESTS_PER_MONTH,
    "replacements_per_month": DEFAULT_REPLACEMENTS_PER_MONTH,
}


@bp.get("/")
@require_livit_admin
def stores():
    """List every store with what it used this month."""
    all_stores = list(db.session.scalars(select(Store).order_by(Store.name, Store.id)))
    ids = [store.id for store in all_stores]
    return render_template(
        "admin/stores.html", stores=all_stores, usage=month_totals(ids), costs=month_image_costs(ids)
    )


def _read_store_form(store: Store) -> None:
    """Copy the form into the store, or raise StoreDataError."""
    name = request.form.get("name", "").strip()
    if not name or len(name) > 255:
        raise StoreDataError("Falta el nombre del cliente, o es demasiado largo.")
    origins = parse_origins(request.form.get("allowed_origins", ""))
    limits = {field: request.form.get(field, type=int) for field in LIMIT_FIELDS}
    if any(limit is None or not 0 <= limit <= MAX_LIMIT for limit in limits.values()):
        raise StoreDataError("Los límites tienen que ser números enteros, desde 0.")
    store.name = name
    store.allowed_origins = origins
    store.analytics_enabled = "analytics_enabled" in request.form
    for field, limit in limits.items():
        setattr(store, field, limit)


@bp.route("/stores/new", methods=["GET", "POST"])
@require_livit_admin
def new_store():
    if request.method == "GET":
        return render_template("admin/new_store.html", form=LIMIT_FIELDS)
    try:
        store = Store(slug=validate_slug(request.form.get("slug", "")))
        _read_store_form(store)
        db.session.add(store)
        db.session.commit()
    except StoreDataError as error:
        flash(str(error), "error")
    except IntegrityError:
        db.session.rollback()
        flash("Ya existe un cliente con ese identificador.", "error")
    else:
        flash("Cliente creado. Ahora dale acceso a una persona para que genere las API keys.", "ok")
        return redirect(url_for("admin.store_detail", uuid=store.uuid))
    return render_template("admin/new_store.html", form=request.form), 400


def _store_or_404(uuid: str) -> Store:
    store = db.session.scalar(select(Store).where(Store.uuid == uuid))
    if store is None:
        abort(404)
    return store


def _render_store(store: Store, form=None, new_key=None, password_link=None, status: int = 200):
    form = form or {
        "name": store.name,
        "allowed_origins": "\n".join(store.allowed_origins),
        "analytics_enabled": store.analytics_enabled,
        **{field: getattr(store, field) for field in LIMIT_FIELDS},
    }
    page = render_template(
        "admin/store.html",
        store=store,
        form=form,
        new_key=new_key,
        cost=month_image_costs([store.id])[store.id],
        product_count=db.session.scalar(
            select(func.count(Product.id)).where(Product.store_id == store.id)
        ),
        password_link=password_link,
        **usage_context(store),
    )
    return page, status


@bp.get("/stores/<uuid>")
@require_livit_admin
def store_detail(uuid):
    return _render_store(_store_or_404(uuid))


@bp.post("/stores/<uuid>")
@require_livit_admin
def update_store(uuid):
    store = _store_or_404(uuid)
    try:
        _read_store_form(store)
    except StoreDataError as error:
        flash(str(error), "error")
        return _render_store(store, form=request.form, status=400)
    db.session.commit()
    flash("Cambios guardados.", "ok")
    return redirect(url_for("admin.store_detail", uuid=uuid))


@bp.post("/stores/<uuid>/status")
@require_livit_admin
def change_status(uuid):
    store = _store_or_404(uuid)
    status = request.form.get("status")
    if status not in (STORE_ACTIVE, STORE_SUSPENDED):
        abort(400)
    store.status = status
    db.session.commit()
    flash("Cliente activado." if store.is_active else "Cliente suspendido: sus keys dejaron de funcionar.", "ok")
    return redirect(url_for("admin.store_detail", uuid=uuid))


@bp.post("/stores/<uuid>/keys")
@require_livit_admin
def issue_key(uuid):
    """Create a key and show it in this answer only; it is never stored as text."""
    store = _store_or_404(uuid)
    return _render_store(store, new_key=issue_requested_key(store, g.user))


@bp.post("/stores/<uuid>/keys/revoke")
@require_livit_admin
def revoke_key(uuid):
    revoke_requested_key(_store_or_404(uuid))
    flash("La key dejó de funcionar.", "ok")
    return redirect(url_for("admin.store_detail", uuid=uuid))


@bp.post("/stores/<uuid>/brand")
@require_livit_admin
def save_brand(uuid):
    save_requested_brand(_store_or_404(uuid))
    return redirect(url_for("admin.store_detail", uuid=uuid))


@bp.get("/demos")
@require_livit_admin
def demo_requests():
    """List who asked for a demo in the public site, newest first."""
    requests = db.session.scalars(
        select(DemoRequest).order_by(DemoRequest.id.desc()).limit(DEMO_REQUESTS_SHOWN)
    ).all()
    return render_template("admin/demos.html", requests=requests)


def _password_link(user: User) -> dict:
    base = current_app.config["PUBLIC_BASE_URL"] or request.url_root.rstrip("/")
    path = url_for("auth.choose_password", token=password_link_token(user))
    return {"email": user.email, "url": f"{base}{path}"}


@bp.post("/stores/<uuid>/users")
@require_livit_admin
def create_user(uuid):
    store = _store_or_404(uuid)
    try:
        user = create_client_user(store, request.form.get("email", ""))
    except UserDataError as error:
        flash(str(error), "error")
        return _render_store(store, status=400)
    return _render_store(store, password_link=_password_link(user))


def _user_or_404(uuid: str, user_uuid: str) -> User:
    user = db.session.scalar(
        select(User).join(Store, Store.id == User.store_id).where(Store.uuid == uuid, User.uuid == user_uuid)
    )
    if user is None:
        abort(404)
    return user


@bp.post("/stores/<uuid>/users/<user_uuid>/link")
@require_livit_admin
def new_password_link(uuid, user_uuid):
    """Show a new link to choose the password, for a user who lost it or never set it."""
    user = _user_or_404(uuid, user_uuid)
    return _render_store(user.store, password_link=_password_link(user))


@bp.post("/stores/<uuid>/users/<user_uuid>/delete")
@require_livit_admin
def delete_user(uuid, user_uuid):
    user = _user_or_404(uuid, user_uuid)
    email = user.email
    db.session.delete(user)
    db.session.commit()
    flash(f"{email} ya no puede entrar.", "ok")
    return redirect(url_for("admin.store_detail", uuid=uuid))
