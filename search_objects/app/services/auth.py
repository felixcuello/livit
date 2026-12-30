import functools
import secrets
from datetime import timedelta

from flask import abort, current_app, g, redirect, request, session, url_for
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db
from app.models import Store, User
from app.services.clock import utc_now

MIN_PASSWORD_LENGTH = 12
MAX_FAILED_LOGINS = 10
LOCK_TIME = timedelta(minutes=15)
PASSWORD_LINK_DAYS = 7


class UserDataError(ValueError):
    """Invalid email or password; the message is safe to show."""


def _clean_email(email: str) -> str:
    email = email.strip().lower()
    if "@" not in email or len(email) > 255:
        raise UserDataError("El email no es válido.")
    return email


def set_password(user: User, password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise UserDataError(f"La contraseña necesita al menos {MIN_PASSWORD_LENGTH} caracteres.")
    user.password_hash = generate_password_hash(password)
    user.failed_logins = 0
    user.locked_until = None


def save_livit_admin(email: str, password: str) -> bool:
    """Create a Livit admin or change its password. Returns True when it was created."""
    email = _clean_email(email)
    user = db.session.scalar(select(User).where(User.email == email))
    if user is not None and not user.is_livit_admin:
        raise UserDataError("Ese email ya es de una persona de un cliente.")
    created = user is None
    if created:
        user = User(email=email)
    set_password(user, password)
    db.session.add(user)
    db.session.commit()
    return created


def create_client_user(store: Store, email: str) -> User:
    """Create a client user of the store. They choose the password with password_link_token."""
    user = User(store_id=store.id, email=_clean_email(email))
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise UserDataError("Ya existe una persona con ese email.") from None
    return user


def _password_mark(user: User) -> str:
    # Changes with the password, so links and sessions made before the change stop working.
    return (user.password_hash or "")[-16:]


def _link_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="password-link")


def password_link_token(user: User) -> str:
    """Return a token that lets its holder choose the password of the user, once."""
    return _link_serializer().dumps([user.uuid, _password_mark(user)])


def user_from_password_token(token: str) -> User | None:
    """Return the user of a password token, or None when it expired or was already used."""
    try:
        uuid, mark = _link_serializer().loads(token, max_age=PASSWORD_LINK_DAYS * 86400)
    except BadSignature:
        return None
    user = db.session.scalar(select(User).where(User.uuid == uuid).with_for_update())
    return user if user is not None and mark == _password_mark(user) else None


@functools.lru_cache(maxsize=1)
def _unused_hash() -> str:
    return generate_password_hash(secrets.token_urlsafe())


def open_session(user: User) -> None:
    session.clear()
    session["user_id"] = user.id
    session["password_mark"] = _password_mark(user)


def log_in(email: str, password: str) -> User | None:
    """Open the session when the password is right and the account is not locked."""
    user = db.session.scalar(
        select(User).where(User.email == email.strip().lower()).with_for_update()
    )
    # An unknown email takes as long as a known one, so the answer does not reveal which exist.
    known_hash = user.password_hash if user and user.password_hash else _unused_hash()
    matches = check_password_hash(known_hash, password)
    now = utc_now()
    if user is None or not user.password_hash or (user.locked_until and user.locked_until > now):
        db.session.rollback()
        return None
    if not matches:
        user.failed_logins += 1
        if user.failed_logins >= MAX_FAILED_LOGINS:
            user.locked_until = now + LOCK_TIME
            user.failed_logins = 0
        db.session.commit()
        return None
    user.failed_logins = 0
    user.locked_until = None
    db.session.commit()
    open_session(user)
    return user


def current_user() -> User | None:
    user_id = session.get("user_id")
    user = db.session.get(User, user_id) if user_id else None
    if user is None or session.get("password_mark") != _password_mark(user):
        return None
    return user


def home_url(user: User) -> str:
    return url_for("admin.stores" if user.is_livit_admin else "panel.home")


def require_secret_key() -> None:
    if not current_app.config["SECRET_KEY"]:
        abort(503, "Falta configurar SECRET_KEY para usar el panel.")


def _require(is_allowed):
    def decorator(view):
        @functools.wraps(view)
        def wrapper(*args, **kwargs):
            require_secret_key()
            g.user = current_user()
            if g.user is None:
                return redirect(url_for("auth.login"))
            if not is_allowed(g.user):
                if request.method == "GET":
                    return redirect(home_url(g.user))
                abort(403)
            return view(*args, **kwargs)

        return wrapper

    return decorator


# Views for the Livit team only, and views for the users of a store only.
require_livit_admin = _require(lambda user: user.is_livit_admin)
require_client = _require(lambda user: not user.is_livit_admin)


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def check_csrf() -> None:
    expected = session.get("csrf", "")
    if not expected or not secrets.compare_digest(expected, request.form.get("csrf", "")):
        abort(400, "El formulario venció. Volvé a cargar la página.")
