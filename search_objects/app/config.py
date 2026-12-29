import os
from urllib.parse import quote_plus


def mysql_database_uri() -> str:
    """Build the SQLAlchemy URI from Compose MySQL env vars.

    The host is the Compose service name `db`, unless MYSQL_HOST says otherwise.
    """
    host = os.environ.get("MYSQL_HOST", "db")
    user = os.environ["MYSQL_USER"]
    password = quote_plus(os.environ["MYSQL_PASSWORD"])
    database = os.environ["MYSQL_DATABASE"]
    return f"mysql+pymysql://{user}:{password}@{host}:3306/{database}?charset=utf8mb4"


class Config:
    MAX_CONTENT_LENGTH = 10 * 1024 * 1024
    DEFAULT_THRESHOLD = 0.3
    OPENAI_IMAGE_MODEL = os.environ.get("OPENAI_IMAGE_MODEL", "gpt-image-2.5-sunburst")
    SQLALCHEMY_DATABASE_URI = mysql_database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # Signs the admin session. Without it /admin and /analytics stay closed.
    SECRET_KEY = os.environ.get("SECRET_KEY") or None
    SESSION_COOKIE_SAMESITE = "Lax"
    # Set SESSION_COOKIE_SECURE=1 wherever the app is served over HTTPS.
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE") == "1"
    # Store behind the built-in site ("/"), which does not send an API key.
    DEFAULT_STORE_SLUG = os.environ.get("DEFAULT_STORE_SLUG", "bercomat")
    # Public address of the app, used in the photo links of the API, e.g. https://api.example.com.
    PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
