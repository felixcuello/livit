"""Catalog part of the API (/v1/catalog): each client loads and updates its own products.

It changes the catalog, so it takes secret keys only. Products are identified by the client's SKU.
"""

from botocore.exceptions import BotoCoreError, ClientError
from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy.exc import IntegrityError

from app.api import api_error, with_absolute_photos
from app.extensions import db
from app.models import Product
from app.models.store import KEY_SECRET
from app.services.catalog import (
    CatalogDataError,
    delete_product,
    find_by_sku,
    product_to_dict,
    save_photo,
    save_product,
)

bp = Blueprint("catalog", __name__, url_prefix="/catalog")


@bp.before_request
def require_secret_key():
    if g.key_kind != KEY_SECRET:
        return api_error(403, "secret_key_required", "El catálogo solo se cambia con una key secreta.")
    return None


@bp.errorhandler(CatalogDataError)
def invalid_data(error):
    return api_error(400, "invalid_product", str(error))


@bp.errorhandler(BotoCoreError)
@bp.errorhandler(ClientError)
def storage_failed(error):
    current_app.logger.error("Photo storage failed: %s", error)
    return api_error(503, "unavailable", "No se pudo guardar la foto. Intentá nuevamente.")


def _answer(product: Product, status: int = 200):
    photos = sorted(product.images, key=lambda image: image.id)
    return jsonify(
        {
            **with_absolute_photos(product_to_dict(product)),
            "sku": product.external_sku,
            "replace_prompt": product.replace_prompt,
            "photo_names": [photo.uri.rsplit("/", 1)[-1] for photo in photos],
        }
    ), status


def _not_found():
    return api_error(404, "product_not_found", "El producto no existe.")


@bp.get("/<sku>")
def get_product(sku):
    product = find_by_sku(g.store.id, sku)
    return _answer(product) if product else _not_found()


@bp.put("/<sku>")
def put_product(sku):
    """Create or update a product from JSON: name, description, provider, replace_prompt."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return api_error(400, "invalid_product", "Mandá los datos del producto en JSON.")
    try:
        product, is_new = save_product(g.store, sku, data)
    except IntegrityError:
        # Another request created the same SKU at the same time.
        db.session.rollback()
        return api_error(409, "conflict", "El producto se está creando. Intentá nuevamente.")
    return _answer(product, 201 if is_new else 200)


@bp.delete("/<sku>")
def remove_product(sku):
    product = find_by_sku(g.store.id, sku)
    if product is None:
        return _not_found()
    delete_product(product)
    return "", 204


@bp.put("/<sku>/photos/<filename>")
def put_photo(sku, filename):
    """Store the photo sent as the body of the request."""
    product = find_by_sku(g.store.id, sku)
    if product is None:
        return _not_found()
    is_new = save_photo(product, filename, request.get_data())
    return _answer(find_by_sku(g.store.id, sku), 201 if is_new else 200)
