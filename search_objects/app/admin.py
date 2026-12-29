"""Livit admin (/admin): stores, API keys, limits and usage."""

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import ApiKey, Product, Store
from app.models.store import (
    DEFAULT_REPLACEMENTS_PER_MONTH,
    DEFAULT_REQUESTS_PER_MINUTE,
    DEFAULT_REQUESTS_PER_MONTH,
    KEY_PUBLIC,
    KEY_SECRET,
    STORE_ACTIVE,
    STORE_SUSPENDED,
)
from app.services.admin_auth import (
    check_csrf,
    csrf_token,
    current_admin,
    log_in,
    require_admin,
    require_secret_key,
)
from app.services.costs import month_image_costs
from app.services.stores import (
    StoreDataError,
    create_api_key,
    parse_origins,
    revoke_api_key,
    validate_slug,
)
from app.services.usage import daily_totals, month_totals

bp = Blueprint("admin", __name__, url_prefix="/admin")

USAGE_DAYS = 14
MAX_LIMIT = 100_000_000
LIMIT_FIELDS = {
    "requests_per_minute": DEFAULT_REQUESTS_PER_MINUTE,
    "requests_per_month": DEFAULT_REQUESTS_PER_MONTH,
    "replacements_per_month": DEFAULT_REPLACEMENTS_PER_MONTH,
}


@bp.before_request
def protect_forms():
    require_secret_key()
    if request.method == "POST":
        check_csrf()


@bp.after_request
def protect_pages(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Frame-Options"] = "DENY"
    return response


@bp.context_processor
def inject_helpers():
    return {"csrf_token": csrf_token}


@bp.app_template_filter("thousands")
def thousands(value: int) -> str:
    return f"{value:,}".replace(",", ".")


@bp.app_template_filter("usd")
def usd(value: float | None) -> str:
    return "Sin datos" if value is None else f"USD {value:.2f}".replace(".", ",")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_admin():
        return redirect(url_for("admin.stores"))
    if request.method == "GET":
        return render_template("admin/login.html", email="")
    email = request.form.get("email", "")
    if log_in(email, request.form.get("password", "")):
        return redirect(url_for("admin.stores"))
    flash("El email o la contraseña no son correctos. Tras varios intentos hay que esperar 15 minutos.", "error")
    return render_template("admin/login.html", email=email), 401


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("admin.login"))


@bp.get("/")
@require_admin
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
        raise StoreDataError("Falta el nombre del negocio, o es demasiado largo.")
    origins = parse_origins(request.form.get("allowed_origins", ""))
    limits = {field: request.form.get(field, type=int) for field in LIMIT_FIELDS}
    if any(limit is None or not 0 <= limit <= MAX_LIMIT for limit in limits.values()):
        raise StoreDataError("Los límites tienen que ser números enteros, desde 0.")
    store.name = name
    store.allowed_origins = origins
    for field, limit in limits.items():
        setattr(store, field, limit)


@bp.route("/stores/new", methods=["GET", "POST"])
@require_admin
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
        flash("Ya existe un negocio con ese identificador.", "error")
    else:
        flash("Negocio creado. Ahora creale una API key.", "ok")
        return redirect(url_for("admin.store_detail", uuid=store.uuid))
    return render_template("admin/new_store.html", form=request.form), 400


def _store_or_404(uuid: str) -> Store:
    store = db.session.scalar(select(Store).where(Store.uuid == uuid))
    if store is None:
        abort(404)
    return store


def _render_store(store: Store, form=None, new_key: str | None = None, status: int = 200):
    form = form or {
        "name": store.name,
        "allowed_origins": "\n".join(store.allowed_origins),
        **{field: getattr(store, field) for field in LIMIT_FIELDS},
    }
    page = render_template(
        "admin/store.html",
        store=store,
        form=form,
        new_key=new_key,
        month=month_totals([store.id])[store.id],
        cost=month_image_costs([store.id])[store.id],
        days=daily_totals(store.id, USAGE_DAYS),
        product_count=db.session.scalar(
            select(func.count(Product.id)).where(Product.store_id == store.id)
        ),
    )
    return page, status


@bp.get("/stores/<uuid>")
@require_admin
def store_detail(uuid):
    return _render_store(_store_or_404(uuid))


@bp.post("/stores/<uuid>")
@require_admin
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
@require_admin
def change_status(uuid):
    store = _store_or_404(uuid)
    status = request.form.get("status")
    if status not in (STORE_ACTIVE, STORE_SUSPENDED):
        abort(400)
    store.status = status
    db.session.commit()
    flash("Negocio activado." if store.is_active else "Negocio suspendido: sus keys dejaron de funcionar.", "ok")
    return redirect(url_for("admin.store_detail", uuid=uuid))


@bp.post("/stores/<uuid>/keys")
@require_admin
def create_key(uuid):
    """Create a key and show it in this answer only; it is never stored as text."""
    store = _store_or_404(uuid)
    name = request.form.get("name", "").strip()
    kind = request.form.get("kind")
    if not name or len(name) > 128 or kind not in (KEY_PUBLIC, KEY_SECRET):
        flash("Falta el nombre de la key o su tipo.", "error")
        return _render_store(store, status=400)
    _, text = create_api_key(store, name, kind)
    return _render_store(store, new_key=text)


@bp.post("/stores/<uuid>/keys/<key_uuid>/revoke")
@require_admin
def revoke_key(uuid, key_uuid):
    store = _store_or_404(uuid)
    api_key = db.session.scalar(
        select(ApiKey).where(ApiKey.store_id == store.id, ApiKey.uuid == key_uuid)
    )
    if api_key is None:
        abort(404)
    revoke_api_key(api_key)
    flash(f"La key \"{api_key.name}\" fue revocada.", "ok")
    return redirect(url_for("admin.store_detail", uuid=uuid))
