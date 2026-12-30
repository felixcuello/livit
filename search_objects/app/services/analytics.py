import math
from datetime import datetime, timedelta, timezone

from flask import current_app
from sqlalchemy import func, literal_column, select
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models import Product, Store
from app.models.analytics import (
    SOURCE_SAMPLE,
    SOURCE_UPLOAD,
    DetectedObject,
    ObjectReplacement,
    PhotoSubmission,
    ProductSearch,
    Visit,
)
from app.services.replacement import ReplacementResult

RANKING_SIZE = 10
DEFAULT_RANGE = "1h"
# Timeframes offered by the page, in minutes. A month is 30 days.
RANGE_MINUTES = {"15m": 15, "1h": 60, "2h": 120, "1d": 1440, "1w": 10080, "1mo": 43200}
MAX_CUSTOM_RANGE_MINUTES = 400 * 1440
# Bucket sizes in minutes, from one minute to one day; the chart uses the smallest that fits.
BUCKET_MINUTES = (1, 2, 5, 10, 15, 30, 60, 120, 360, 720, 1440)
MAX_TIMELINE_POINTS = 100


class InvalidTimeframeError(ValueError):
    """The requested timeframe is unknown or malformed; the message is safe to show the user."""


def start_visit(store: Store) -> Visit | None:
    """Create a visit of the store, or return None when it cannot be stored."""
    try:
        visit = Visit(store_id=store.id)
        db.session.add(visit)
        db.session.commit()
        return visit
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Could not record the visit")
        return None


def find_visit(store: Store, uuid: str | None) -> Visit | None:
    """Return a visit by its public id, only if it belongs to the store."""
    if not uuid:
        return None
    return db.session.scalar(select(Visit).where(Visit.store_id == store.id, Visit.uuid == uuid))


def record_product_search(store: Store, visit: Visit | None, label: str, results: int) -> None:
    """Store one product search; a failure is logged and swallowed."""
    try:
        db.session.add(
            ProductSearch(
                store_id=store.id,
                visit_id=visit.id if visit else None,
                label=label[:128],
                results=results,
            )
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Could not record the product search")


def record_photo_submission(
    store: Store, visit: Visit | None, labels: list[str], sample_id: str | None = None
) -> None:
    """Store one photo submission and, for uploaded photos only, the labels found in it.

    Sample photos always give the same objects, so their labels would only add noise.
    A failure is logged and swallowed because analytics must never break the user flow.
    """
    try:
        source = SOURCE_SAMPLE if sample_id else SOURCE_UPLOAD
        submission = PhotoSubmission(
            store_id=store.id,
            visit_id=visit.id if visit else None,
            provider=store.slug,
            source=source,
            sample_id=sample_id,
        )
        db.session.add(submission)
        if source == SOURCE_UPLOAD:
            db.session.flush()
            db.session.add_all(
                DetectedObject(
                    photo_submission_id=submission.id,
                    label=label,
                    provider=store.slug,
                )
                for label in labels
            )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Could not record the photo submission")


def record_replacement(
    store: Store, visit: Visit | None, label: str, product: Product, result: ReplacementResult
) -> None:
    """Store one successful replacement of an object type by a catalog product.

    A failure is logged and swallowed because analytics must never break the user flow.
    """
    try:
        db.session.add(
            ObjectReplacement(
                store_id=store.id,
                visit_id=visit.id if visit else None,
                label=label[:128],
                product_id=product.id,
                product_name=product.name,
                provider=product.provider.name if product.provider else None,
                image_model=result.model,
                text_input_tokens=result.text_input_tokens,
                image_input_tokens=result.image_input_tokens,
                output_tokens=result.output_tokens,
            )
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Could not record the replacement")


def _parse_utc(value: str, name: str) -> datetime:
    """Parse an ISO 8601 timestamp into a naive UTC datetime, truncated to the minute."""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise InvalidTimeframeError(f"El parámetro '{name}' no es una fecha válida.") from None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.replace(second=0, microsecond=0)


def _bucket_minutes(span_minutes: int) -> int:
    """Pick the smallest bucket size that keeps the chart within MAX_TIMELINE_POINTS."""
    for bucket in BUCKET_MINUTES:
        if math.ceil(span_minutes / bucket) <= MAX_TIMELINE_POINTS:
            return bucket
    return BUCKET_MINUTES[-1]


def resolve_window(
    range_name: str | None, start_text: str | None, end_text: str | None
) -> tuple[datetime, datetime, int]:
    """Turn the requested timeframe into (start, end, bucket minutes); end is exclusive.

    A preset such as "1d" slides with the clock and includes the current minute.
    A custom window comes from two ISO timestamps. Raises InvalidTimeframeError if it is bad.
    """
    if start_text or end_text:
        if not (start_text and end_text):
            raise InvalidTimeframeError("Indicá el inicio y el fin del rango.")
        start, end = _parse_utc(start_text, "from"), _parse_utc(end_text, "to")
        span = int((end - start).total_seconds() // 60)
        if span <= 0:
            raise InvalidTimeframeError("El inicio debe ser anterior al fin.")
        if span > MAX_CUSTOM_RANGE_MINUTES:
            raise InvalidTimeframeError("El rango máximo es de 400 días.")
        return start, end, _bucket_minutes(span)
    span = RANGE_MINUTES.get(range_name or DEFAULT_RANGE)
    if span is None:
        raise InvalidTimeframeError("El rango no es válido.")
    now = db.session.scalar(select(func.now())).replace(second=0, microsecond=0)
    end = now + timedelta(minutes=1)
    return end - timedelta(minutes=span), end, _bucket_minutes(span)


def _in_window(model, start: datetime, end: datetime, store_id: int | None) -> list:
    """Conditions for the rows of the window, of one store or of all of them."""
    conditions = [model.created_at >= start, model.created_at < end]
    if store_id is not None:
        conditions.append(model.store_id == store_id)
    return conditions


def _top_by(column, conditions: list, joined_to_submission: bool = False) -> list[dict]:
    """Return the most frequent values of a column, most frequent first.

    Detected objects have no timestamp or store of their own, so they are filtered by their photo's.
    """
    total = func.count().label("total")
    statement = select(column, total)
    if joined_to_submission:
        statement = statement.join(
            PhotoSubmission, PhotoSubmission.id == column.class_.photo_submission_id
        )
    statement = (
        statement.where(*conditions)
        .group_by(column)
        .order_by(total.desc(), column)
        .limit(RANKING_SIZE)
    )
    return [{"name": name, "total": count} for name, count in db.session.execute(statement)]


def _timeline(
    start: datetime, end: datetime, bucket_minutes: int, photos: list, replacements: list
) -> dict:
    """Count photos and replacements per bucket of the window, one slot per bucket.

    The last two arguments are the conditions that choose the rows of each one.
    """
    span = int((end - start).total_seconds() // 60)
    slots = math.ceil(span / bucket_minutes)

    def per_bucket(model, conditions: list) -> list[int]:
        # Both numbers are integers made here, so writing them into the SQL is safe, and it
        # keeps SELECT and GROUP BY identical, which MySQL needs.
        position = func.timestampdiff(literal_column("MINUTE"), start, model.created_at)
        bucket = position.op("DIV")(literal_column(str(bucket_minutes))).label("bucket")
        rows = db.session.execute(
            select(bucket, func.count()).where(*conditions).group_by(bucket)
        )
        counts = [0] * slots
        for index, total in rows:
            if 0 <= index < slots:
                counts[index] = total
        return counts

    return {
        # The database runs in UTC, so the browser must read these as UTC.
        "buckets": [
            (start + timedelta(minutes=index * bucket_minutes)).isoformat() + "Z"
            for index in range(slots)
        ],
        "bucket_minutes": bucket_minutes,
        "photos": per_bucket(PhotoSubmission, photos),
        "replacements": per_bucket(ObjectReplacement, replacements),
    }


def build_snapshot(
    start: datetime, end: datetime, bucket_minutes: int, store_id: int | None = None
) -> dict:
    """Return every number the analytics page shows for the window, as a JSON-ready dictionary.

    Without a store it adds up all of them, which only Livit admins may see.
    """
    photos = _in_window(PhotoSubmission, start, end, store_id)
    in_replacements = _in_window(ObjectReplacement, start, end, store_id)
    by_source = dict(
        db.session.execute(
            select(PhotoSubmission.source, func.count())
            .where(*photos)
            .group_by(PhotoSubmission.source)
        ).all()
    )
    uploads = by_source.get(SOURCE_UPLOAD, 0)
    samples = by_source.get(SOURCE_SAMPLE, 0)
    detected_objects = db.session.scalar(
        select(func.count(DetectedObject.id))
        .join(PhotoSubmission, PhotoSubmission.id == DetectedObject.photo_submission_id)
        .where(*photos)
    )
    replacements = db.session.scalar(
        select(func.count(ObjectReplacement.id)).where(*in_replacements)
    )
    return {
        "window": {"start": start.isoformat() + "Z", "end": end.isoformat() + "Z"},
        "totals": {
            "photos": uploads + samples,
            "uploads": uploads,
            "samples": samples,
            "detected_objects": detected_objects,
            "replacements": replacements,
        },
        "top_detected": _top_by(DetectedObject.label, photos, joined_to_submission=True),
        "top_replaced": _top_by(ObjectReplacement.label, in_replacements),
        "top_products": _top_by(ObjectReplacement.product_name, in_replacements),
        "timeline": _timeline(start, end, bucket_minutes, photos, in_replacements),
    }
