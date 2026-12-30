"""Public site of Livit: what it is, and the form to ask for a demo."""

from datetime import timedelta

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from sqlalchemy import func, select

from app.extensions import db
from app.models import DemoRequest
from app.panel_common import protect
from app.services.clock import utc_now

bp = Blueprint("site", __name__)
demo_bp = Blueprint("demo", __name__, url_prefix="/demo")
protect(demo_bp)

FIELD_LIMITS = {"name": 255, "email": 255, "company": 255, "website": 255, "message": 2_000}
REQUIRED = ("name", "email", "company")
# The form is open to anyone, so a flood of requests stops here.
MAX_REQUESTS_PER_DAY = 200


@bp.get("/")
def home():
    return render_template("site/home.html")


@demo_bp.get("")
def form():
    return render_template("site/demo.html", form={}, sent="sent" in request.args)


@demo_bp.post("")
def send():
    sent = redirect(url_for("demo.form", sent=1))
    # People do not see this field, so only programs fill it in.
    if request.form.get("phone"):
        return sent
    data = {field: request.form.get(field, "").strip()[:limit] for field, limit in FIELD_LIMITS.items()}
    error = None
    if not all(data[field] for field in REQUIRED):
        error = "Completá tu nombre, tu email y tu empresa."
    elif "@" not in data["email"]:
        error = "El email no es válido."
    if error:
        flash(error, "error")
        return render_template("site/demo.html", form=data, sent=False), 400
    since = utc_now() - timedelta(days=1)
    recent = db.session.scalar(
        select(func.count(DemoRequest.id)).where(DemoRequest.created_at >= since)
    )
    if recent >= MAX_REQUESTS_PER_DAY:
        current_app.logger.error("The daily limit of demo requests was reached")
        flash("No pudimos recibir el pedido. Probá de nuevo mañana.", "error")
        return render_template("site/demo.html", form=data, sent=False), 429
    db.session.add(DemoRequest(**{field: value or None for field, value in data.items()}))
    db.session.commit()
    return sent
