import hashlib
import re
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from flask import current_app
from sqlalchemy import select

from app.extensions import db
from app.models import ApiKey, Store
from app.models.store import KEY_PUBLIC, KEY_SECRET
from app.services.clock import utc_now

KEY_PREFIXES = {KEY_PUBLIC: "lvt_pub_", KEY_SECRET: "lvt_sec_"}
HINT_LENGTH = 14
LAST_USED_PRECISION = timedelta(minutes=1)
SLUG_PATTERN = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


class StoreDataError(ValueError):
    """Invalid data for a store; the message is safe to show to the user."""


def default_store() -> Store | None:
    """Return the store behind the built-in site."""
    slug = current_app.config["DEFAULT_STORE_SLUG"]
    return db.session.scalar(select(Store).where(Store.slug == slug))


def validate_slug(value: str) -> str:
    slug = value.strip().lower()
    if len(slug) > 64 or not SLUG_PATTERN.fullmatch(slug):
        raise StoreDataError("El identificador solo puede tener letras minúsculas, números y guiones.")
    return slug


def parse_origins(text: str) -> list[str]:
    """Turn a text with one site per line into origins, or raise StoreDataError.

    An origin is scheme, host and optional port, exactly as browsers send it. Only localhost may
    use http, because a public key on an http page could be used by anyone on the network.
    """
    origins = []
    for line in text.split():
        try:
            parts = urlsplit(line)
            host, port = parts.hostname, parts.port
        except ValueError:
            host = port = None
        is_local = host in ("localhost", "127.0.0.1")
        valid_scheme = host and (parts.scheme == "https" or (parts.scheme == "http" and is_local))
        if not valid_scheme or parts.path not in ("", "/") or parts.query or parts.username:
            raise StoreDataError(f"\"{line}\" no es un sitio válido. Usá el formato https://www.ejemplo.com.")
        default_port = 443 if parts.scheme == "https" else 80
        origin = f"{parts.scheme}://{host}" + (f":{port}" if port and port != default_port else "")
        if origin not in origins:
            origins.append(origin)
    return origins


def _hash_key(key: str) -> str:
    # Keys are long random values, so a plain hash is enough (they cannot be guessed offline).
    return hashlib.sha256(key.encode()).hexdigest()


def _locked_slot(store: Store, kind: str, slot: str) -> ApiKey | None:
    # The store row is locked first, so two people cannot fill the same slot at the same time.
    db.session.execute(select(Store.id).where(Store.id == store.id).with_for_update())
    return db.session.scalar(
        select(ApiKey)
        .where(ApiKey.store_id == store.id, ApiKey.kind == kind, ApiKey.slot == slot)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def issue_api_key(store: Store, kind: str, slot: str, issued_by: str | None = None) -> str:
    """Put a new key in a slot and return its text, which cannot be recovered later.

    The key that was in the slot stops working at once; the other slot is not touched.
    """
    api_key = _locked_slot(store, kind, slot)
    if api_key is None:
        api_key = ApiKey(store_id=store.id, kind=kind, slot=slot)
        db.session.add(api_key)
    text = KEY_PREFIXES[kind] + secrets.token_urlsafe(32)
    api_key.key_hash = _hash_key(text)
    api_key.hint = text[:HINT_LENGTH]
    api_key.issued_at = utc_now()
    api_key.issued_by = issued_by
    api_key.last_used_at = None
    api_key.revoked_at = None
    db.session.commit()
    return text


def revoke_api_key(store: Store, kind: str, slot: str) -> None:
    """Make the key of a slot stop working, leaving the slot empty."""
    api_key = _locked_slot(store, kind, slot)
    if api_key is not None and api_key.revoked_at is None:
        api_key.revoked_at = utc_now()
    db.session.commit()


def find_api_key(text: str) -> ApiKey | None:
    """Return the working key that matches the text, or None when it is unknown or revoked."""
    api_key = db.session.scalar(select(ApiKey).where(ApiKey.key_hash == _hash_key(text)))
    if api_key is None or api_key.revoked_at is not None:
        return None
    return api_key


def touch_api_key(api_key: ApiKey) -> None:
    """Remember that the key was used, writing at most once per minute."""
    now = utc_now()
    if api_key.last_used_at is None or now - api_key.last_used_at >= LAST_USED_PRECISION:
        api_key.last_used_at = now
        db.session.commit()
