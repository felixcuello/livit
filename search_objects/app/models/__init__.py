# Models must import db from app.extensions so Alembic can collect metadata.
from app.models.analytics import (
    DetectedObject,
    ObjectReplacement,
    PhotoSubmission,
    ProductSearch,
    Visit,
)
from app.models.demo_request import DemoRequest
from app.models.image import Image
from app.models.product import Product
from app.models.provider import Provider
from app.models.store import ApiKey, Store, UsageCounter
from app.models.user import User

__all__ = [
    "ApiKey",
    "DemoRequest",
    "DetectedObject",
    "Image",
    "ObjectReplacement",
    "PhotoSubmission",
    "Product",
    "ProductSearch",
    "Provider",
    "Store",
    "UsageCounter",
    "User",
    "Visit",
]
