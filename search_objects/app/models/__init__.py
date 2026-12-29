# Models must import db from app.extensions so Alembic can collect metadata.
from app.models.admin_user import AdminUser
from app.models.analytics import (
    DetectedObject,
    ObjectReplacement,
    PhotoSubmission,
    ProductSearch,
    Visit,
)
from app.models.image import Image
from app.models.product import Product
from app.models.provider import Provider
from app.models.store import ApiKey, Store, UsageCounter

__all__ = [
    "AdminUser",
    "ApiKey",
    "DetectedObject",
    "Image",
    "ObjectReplacement",
    "PhotoSubmission",
    "Product",
    "ProductSearch",
    "Provider",
    "Store",
    "UsageCounter",
    "Visit",
]
