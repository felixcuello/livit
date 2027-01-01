"""Color and logo that the embedded try-on shows for each store."""

import io
import re
import secrets

from PIL import Image as PilImage
from PIL import UnidentifiedImageError

from app.extensions import db
from app.models import Store
from app.services.storage import delete_image, upload_image

DEFAULT_COLOR = "#0f6b5c"
COLOR_PATTERN = re.compile(r"#[0-9a-f]{6}")
MAX_LOGO_BYTES = 1024 * 1024
LOGO_EXTENSIONS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}


class BrandDataError(ValueError):
    """Invalid color or logo; the message is safe to show to the user."""


def _logo_format(data: bytes) -> str:
    if len(data) > MAX_LOGO_BYTES:
        raise BrandDataError("El logo puede pesar hasta 1 MB.")
    try:
        with PilImage.open(io.BytesIO(data)) as logo:
            logo_format = logo.format
            logo.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, PilImage.DecompressionBombError):
        logo_format = None
    if logo_format not in LOGO_EXTENSIONS:
        raise BrandDataError("El logo tiene que ser una imagen PNG, JPG o WebP.")
    return logo_format


def save_brand(store: Store, color: str, logo: bytes | None, remove_logo: bool) -> None:
    """Change the color, and the logo when a new one is sent or it has to be removed."""
    color = color.strip().lower()
    if not COLOR_PATTERN.fullmatch(color):
        raise BrandDataError("El color no es válido. Usá el formato #0f6b5c.")
    old_logo = store.brand_logo
    if logo:
        logo_format = _logo_format(logo)
        # A new name each time, because browsers keep the photos of /media for a while.
        key = f"{store.slug}/logo-{secrets.token_hex(8)}.{LOGO_EXTENSIONS[logo_format]}"
        upload_image(key, logo, PilImage.MIME[logo_format])
        store.brand_logo = key
    elif remove_logo:
        store.brand_logo = None
    store.brand_color = color
    db.session.commit()
    if old_logo and old_logo != store.brand_logo:
        delete_image(old_logo)


def _luminance(color: str) -> float:
    """Relative luminance of WCAG, from 0 (black) to 1 (white)."""
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def text_color_on(color: str) -> str:
    """Return black or white, whichever reads better over the color."""
    luminance = _luminance(color)
    return "#ffffff" if 1.05 / (luminance + 0.05) >= (luminance + 0.05) / 0.05 else "#000000"
