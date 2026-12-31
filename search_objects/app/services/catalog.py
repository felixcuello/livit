import io
import re
from urllib.parse import urlsplit

from PIL import Image as PilImage
from PIL import UnidentifiedImageError
from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload, selectinload

from app.extensions import db
from app.models import Image, Product, Provider, Store
from app.services.storage import delete_image, public_url, upload_image

MAX_RESULTS = 50

# Both go into the photo keys of the bucket ("<store>/<sku>/<file>"), so only plain names are valid.
SKU_PATTERN = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,63}")
FILENAME_PATTERN = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}\.(jpg|jpeg|png|webp)")
PHOTO_FORMATS = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}
MAX_TEXT_LENGTH = {"name": 255, "description": 5_000, "replace_prompt": 5_000, "provider": 255, "url": 2048}


class CatalogDataError(ValueError):
    """Invalid product data; the message is safe to show to the caller."""


def _is_web_url(value: str) -> bool:
    # The try-on turns it into a link, so other schemes such as "javascript:" are refused.
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def search_products(store_id: int, query: str) -> list[Product]:
    """Find products of a store whose name or description contains the query, ignoring case and accents.

    Photos and provider are loaded together with the products to avoid one query per product.
    The match is a substring scan (no index), which is fine for a small catalog.
    """
    if not query:
        return []
    statement = (
        select(Product)
        .options(joinedload(Product.provider), selectinload(Product.images))
        .where(
            Product.store_id == store_id,
            or_(
                Product.name.icontains(query, autoescape=True),
                Product.description.icontains(query, autoescape=True),
            ),
        )
        .order_by(Product.id)
        .limit(MAX_RESULTS)
    )
    return list(db.session.scalars(statement))


def find_product(store_id: int, uuid: str) -> Product | None:
    """Return a product with its photos, only if it belongs to the store."""
    return db.session.scalar(
        select(Product)
        .options(joinedload(Product.provider), selectinload(Product.images))
        .where(Product.store_id == store_id, Product.uuid == uuid)
    )


def product_to_dict(product: Product) -> dict:
    # JSON shape returned to the browser; photos are public URLs in the order they were imported.
    photos = sorted(product.images, key=lambda image: image.id)
    return {
        "uuid": product.uuid,
        "sku": product.external_sku,
        "name": product.name,
        "description": product.description,
        "provider": product.provider.name if product.provider else None,
        "url": product.url,
        "images": [public_url(photo.uri) for photo in photos],
    }


def find_by_sku(store_id: int, sku: str) -> Product | None:
    """Return a product by the SKU of the store's own catalog."""
    return db.session.scalar(
        select(Product)
        .options(joinedload(Product.provider), selectinload(Product.images))
        .where(Product.store_id == store_id, Product.external_sku == sku)
    )


def _find_or_add_provider(name: str) -> Provider:
    provider = db.session.scalar(select(Provider).where(Provider.name == name).limit(1))
    if provider is None:
        provider = Provider(name=name)
        db.session.add(provider)
    return provider


def save_product(store: Store, sku: str, data: dict) -> tuple[Product, bool]:
    """Create or update the product of a SKU. Returns it, and whether it is new.

    Only the fields that are present change, so a caller that does not send the replace_prompt
    never erases it.
    """
    if not SKU_PATTERN.fullmatch(sku):
        raise CatalogDataError("El SKU solo puede tener letras, números, puntos y guiones, hasta 64.")
    values = {}
    for field, limit in MAX_TEXT_LENGTH.items():
        if field in data:
            value = data[field]
            if value is not None and not isinstance(value, str):
                raise CatalogDataError(f"El campo {field} tiene que ser un texto.")
            values[field] = (value or "").strip() or None
            if values[field] and len(values[field]) > limit:
                raise CatalogDataError(f"El campo {field} admite hasta {limit} caracteres.")
    if values.get("url") and not _is_web_url(values["url"]):
        raise CatalogDataError("El campo url tiene que ser una dirección web completa.")
    product = find_by_sku(store.id, sku)
    is_new = product is None
    if (is_new or "name" in values) and not values.get("name"):
        raise CatalogDataError("Falta el nombre del producto.")
    if "provider" in values:
        name = values["provider"]
        values["provider"] = _find_or_add_provider(name) if name else None
    if is_new:
        product = Product(store_id=store.id, external_sku=sku)
    for field, value in values.items():
        setattr(product, field, value)
    db.session.add(product)
    db.session.commit()
    return product, is_new


def save_photo(product: Product, filename: str, data: bytes) -> bool:
    """Store a photo of the product, or replace the one with that name. Returns whether it is new.

    The first photo that was added is the one used to replace objects.
    """
    match = FILENAME_PATTERN.fullmatch(filename)
    if not match:
        raise CatalogDataError("El nombre de la foto no es válido. Se aceptan .jpg, .jpeg, .png y .webp.")
    expected = PHOTO_FORMATS[match.group(1)]
    try:
        with PilImage.open(io.BytesIO(data)) as photo:
            photo_format = photo.format
            photo.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, PilImage.DecompressionBombError):
        raise CatalogDataError("La foto no es válida o está dañada.") from None
    if photo_format != expected:
        raise CatalogDataError(f"La foto es {photo_format}, pero su nombre termina en .{match.group(1)}.")
    key = f"{product.store.slug}/{product.external_sku}/{filename}"
    upload_image(key, data, PilImage.MIME[photo_format])
    if any(image.uri == key for image in product.images):
        return False
    db.session.add(Image(product_id=product.id, uri=key))
    db.session.commit()
    return True


def delete_product(product: Product) -> None:
    """Delete a product and its photos. Its past replacements stay in the analytics."""
    keys = [image.uri for image in product.images]
    db.session.delete(product)
    db.session.commit()
    for key in keys:
        delete_image(key)
