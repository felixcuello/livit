from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import db
from app.models.mixins import TimestampMixin, UuidMixin


class Product(UuidMixin, TimestampMixin, db.Model):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("store_id", "external_sku", name="uq_products_store_external_sku"),
        Index("ix_products_provider_id", "provider_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(
        ForeignKey("stores.id", ondelete="RESTRICT", name="fk_products_store_id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    add_prompt: Mapped[str | None] = mapped_column(Text)
    replace_prompt: Mapped[str | None] = mapped_column(Text)
    # SKU in the store's own catalog; with store_id it identifies the product when importing.
    external_sku: Mapped[str | None] = mapped_column(String(64))
    # Page of the product in the store's site.
    url: Mapped[str | None] = mapped_column(String(2048))
    provider_id: Mapped[int | None] = mapped_column(
        ForeignKey("providers.id", ondelete="RESTRICT", name="fk_products_provider_id")
    )

    store = relationship("Store")
    # Who makes or supplies the product. It is not the store that sells it.
    provider = relationship("Provider", back_populates="products")

    images = relationship(
        "Image", back_populates="product", cascade="all, delete-orphan", passive_deletes=True
    )
