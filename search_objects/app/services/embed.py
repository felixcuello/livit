"""Tokens of the embedded try-on.

The page of the try-on is Livit's own, so the browser cannot prove to the API which site it is
in. The page proves it instead: browsers show it only in the sites of the store, and it carries
a token that the API accepts in place of the public key.
"""

from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.extensions import db
from app.models import ApiKey

EMBED_TOKEN_PREFIX = "lvt_emb_"
TOKEN_SECONDS = 12 * 3600


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="embed")


def _key_mark(api_key: ApiKey) -> str:
    # Changes when the key is replaced, so the pages opened with the old one stop working too.
    return api_key.key_hash[:16]


def embed_token(api_key: ApiKey) -> str:
    return EMBED_TOKEN_PREFIX + _serializer().dumps([api_key.id, _key_mark(api_key)])


def find_key_of_embed_token(token: str) -> ApiKey | None:
    """Return the public key the token was made from, if both still work."""
    if not current_app.config["SECRET_KEY"]:
        return None
    try:
        key_id, mark = _serializer().loads(
            token.removeprefix(EMBED_TOKEN_PREFIX), max_age=TOKEN_SECONDS
        )
    except BadSignature:
        return None
    api_key = db.session.get(ApiKey, key_id)
    if api_key is None or api_key.revoked_at is not None or mark != _key_mark(api_key):
        return None
    return api_key
