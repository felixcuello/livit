import functools
import secrets
from datetime import timedelta

from flask import abort, current_app, g, redirect, request, session, url_for
from sqlalchemy import select
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db
from app.models import AdminUser
from app.services.clock import utc_now

MIN_PASSWORD_LENGTH = 12
MAX_FAILED_LOGINS = 10
LOCK_TIME = timedelta(minutes=15)


class AdminDataError(ValueError):
    """Invalid email or password for a new admin; the message is safe to show."""


def save_admin(email: str, password: str) -> bool:
    """Create an admin or change its password. Returns True when it was created."""
    email = email.strip().lower()
    if "@" not in email or len(email) > 255:
        raise AdminDataError("The email is not valid.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AdminDataError(f"The password needs at least {MIN_PASSWORD_LENGTH} characters.")
    admin = db.session.scalar(select(AdminUser).where(AdminUser.email == email))
    created = admin is None
    if created:
        admin = AdminUser(email=email)
        db.session.add(admin)
    admin.password_hash = generate_password_hash(password)
    admin.failed_logins = 0
    admin.locked_until = None
    db.session.commit()
    return created


@functools.lru_cache(maxsize=1)
def _unused_hash() -> str:
    return generate_password_hash(secrets.token_urlsafe())


def log_in(email: str, password: str) -> bool:
    """Open the admin session when the password is right and the account is not locked."""
    admin = db.session.scalar(
        select(AdminUser).where(AdminUser.email == email.strip().lower()).with_for_update()
    )
    # An unknown email takes as long as a known one, so the answer does not reveal which exist.
    matches = check_password_hash(admin.password_hash if admin else _unused_hash(), password)
    now = utc_now()
    if admin is None or (admin.locked_until and admin.locked_until > now):
        db.session.rollback()
        return False
    if not matches:
        admin.failed_logins += 1
        if admin.failed_logins >= MAX_FAILED_LOGINS:
            admin.locked_until = now + LOCK_TIME
            admin.failed_logins = 0
        db.session.commit()
        return False
    admin.failed_logins = 0
    admin.locked_until = None
    db.session.commit()
    session.clear()
    session["admin_id"] = admin.id
    # Ties the session to the password, so changing it closes every open session.
    session["password_mark"] = admin.password_hash[-16:]
    return True


def current_admin() -> AdminUser | None:
    admin_id = session.get("admin_id")
    admin = db.session.get(AdminUser, admin_id) if admin_id else None
    if admin is None or session.get("password_mark") != admin.password_hash[-16:]:
        return None
    return admin


def require_secret_key() -> None:
    if not current_app.config["SECRET_KEY"]:
        abort(503, "Falta configurar SECRET_KEY para usar el panel.")


def require_admin(view):
    """Only let the Livit team open the view; anyone else goes to the login page."""

    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        require_secret_key()
        g.admin = current_admin()
        if g.admin is None:
            return redirect(url_for("admin.login"))
        return view(*args, **kwargs)

    return wrapper


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def check_csrf() -> None:
    expected = session.get("csrf", "")
    if not expected or not secrets.compare_digest(expected, request.form.get("csrf", "")):
        abort(400, "El formulario venció. Volvé a cargar la página.")
