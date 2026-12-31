from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db
from app.models.mixins import UuidMixin

SOURCE_UPLOAD = "upload"
SOURCE_SAMPLE = "sample"


class Visit(UuidMixin, db.Model):
    """One anonymous use of the try-on. It ties together everything done in it."""

    __tablename__ = "visits"
    __table_args__ = (Index("ix_visits_store_id_created_at", "store_id", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[DateTime] = mapped_column(
        DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    store_id: Mapped[int] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE", name="fk_visits_store_id"), nullable=False
    )


class ProductSearch(db.Model):
    """A search of products for an object. Zero results means demand the store does not cover."""

    __tablename__ = "product_searches"
    __table_args__ = (
        Index("ix_product_searches_store_id_created_at", "store_id", "created_at"),
        Index("ix_product_searches_visit_id", "visit_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[DateTime] = mapped_column(
        DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    store_id: Mapped[int] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE", name="fk_product_searches_store_id"),
        nullable=False,
    )
    visit_id: Mapped[int | None] = mapped_column(
        ForeignKey("visits.id", ondelete="SET NULL", name="fk_product_searches_visit_id")
    )
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    results: Mapped[int] = mapped_column(Integer, nullable=False)


class PhotoSubmission(db.Model):
    """One photo sent to detection, either uploaded by the visitor or chosen from the samples."""

    __tablename__ = "photo_submissions"
    __table_args__ = (
        Index("ix_photo_submissions_store_id_created_at", "store_id", "created_at"),
        Index("ix_photo_submissions_visit_id", "visit_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[DateTime] = mapped_column(
        DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    store_id: Mapped[int] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE", name="fk_photo_submissions_store_id"),
        nullable=False,
    )
    visit_id: Mapped[int | None] = mapped_column(
        ForeignKey("visits.id", ondelete="SET NULL", name="fk_photo_submissions_visit_id")
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    # Only set when source is "sample"; says which pre-made photo was chosen.
    sample_id: Mapped[str | None] = mapped_column(String(64))


class DetectedObject(db.Model):
    """An object found by the detector in an uploaded photo (never in a sample photo)."""

    __tablename__ = "detected_objects"
    __table_args__ = (Index("ix_detected_objects_label", "label"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    photo_submission_id: Mapped[int] = mapped_column(
        ForeignKey(
            "photo_submissions.id",
            ondelete="CASCADE",
            name="fk_detected_objects_photo_submission_id",
        ),
        nullable=False,
    )
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)


class ObjectReplacement(db.Model):
    """A successful replacement of a detected object by a catalog product."""

    __tablename__ = "object_replacements"
    __table_args__ = (
        Index("ix_object_replacements_label", "label"),
        Index("ix_object_replacements_product_id", "product_id"),
        Index("ix_object_replacements_store_id_created_at", "store_id", "created_at"),
        Index("ix_object_replacements_visit_id", "visit_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[DateTime] = mapped_column(
        DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    store_id: Mapped[int] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE", name="fk_object_replacements_store_id"),
        nullable=False,
    )
    visit_id: Mapped[int | None] = mapped_column(
        ForeignKey("visits.id", ondelete="SET NULL", name="fk_object_replacements_visit_id")
    )
    # Type of the replaced object, for example "mesa".
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    # The product id may go away if the catalog is re-imported, so the name is copied too.
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "products.id", ondelete="SET NULL", name="fk_object_replacements_product_id"
        )
    )
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(255))
    # What the image model reported, to know the cost. Empty in rows older than these columns.
    image_model: Mapped[str | None] = mapped_column(String(64))
    text_input_tokens: Mapped[int | None] = mapped_column(Integer)
    image_input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
