"""The two steps of the try-on: detect the objects of a photo and replace one."""

from PIL import Image

from app.models import Product, Store, Visit
from app.services.analytics import record_photo_submission, record_replacement
from app.services.detector import detect_objects
from app.services.replacement import ReplacementResult, replace_object_in_image
from app.services.usage import release_replacement, reserve_replacement


def detect_in_photo(
    store: Store,
    visit: Visit | None,
    image: Image.Image,
    threshold: float,
    sample_id: str | None = None,
) -> list[dict]:
    """Detect the objects of a photo, give each one an id and record the photo."""
    objects = detect_objects(image, threshold=threshold)
    for index, obj in enumerate(objects):
        # Ids must be assigned before overlay stacking so list and boxes stay paired.
        obj["id"] = f"obj-{index}"
    record_photo_submission(store, visit, [obj["label"] for obj in objects], sample_id=sample_id)
    return objects


def replace_in_photo(
    store: Store,
    visit: Visit | None,
    photo: bytes,
    product: Product,
    label: str,
    box: dict,
    box_image_size: tuple[int, int] | None,
) -> ReplacementResult:
    """Replace an object and record it. A failed replacement does not use up the store's limit.

    Raises LimitExceededError, InvalidImageError or ReplacementError.
    """
    reserved_at = reserve_replacement(store)
    try:
        result = replace_object_in_image(photo, product, label, box, box_image_size)
    except Exception:
        release_replacement(store, reserved_at)
        raise
    record_replacement(store, visit, label, product, result)
    return result
