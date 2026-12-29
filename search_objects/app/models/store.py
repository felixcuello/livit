from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import db
from app.models.mixins import TimestampMixin, UuidMixin

STORE_ACTIVE = "active"
STORE_SUSPENDED = "suspended"

KEY_PUBLIC = "public"
KEY_SECRET = "secret"

# Starting limits of a new store; the Livit admin can change them for each one.
DEFAULT_REQUESTS_PER_MINUTE = 120
DEFAULT_REQUESTS_PER_MONTH = 10_000
DEFAULT_REPLACEMENTS_PER_MONTH = 500


class Store(UuidMixin, TimestampMixin, db.Model):
    """A business that uses Livit. Products, keys, limits and usage belong to one store."""

    __tablename__ = "stores"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Also the first segment of the store's photo keys in the bucket.
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=STORE_ACTIVE)
    # Sites that may use the public keys, for example ["https://www.example.com"].
    allowed_origins: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    requests_per_minute: Mapped[int] = mapped_column(
        Integer, nullable=False, default=DEFAULT_REQUESTS_PER_MINUTE
    )
    requests_per_month: Mapped[int] = mapped_column(
        Integer, nullable=False, default=DEFAULT_REQUESTS_PER_MONTH
    )
    replacements_per_month: Mapped[int] = mapped_column(
        Integer, nullable=False, default=DEFAULT_REPLACEMENTS_PER_MONTH
    )

    api_keys = relationship("ApiKey", back_populates="store", order_by="ApiKey.id")

    @property
    def is_active(self) -> bool:
        return self.status == STORE_ACTIVE


class ApiKey(UuidMixin, TimestampMixin, db.Model):
    """A key of a store. Only its hash is stored, so the key itself is shown once."""

    __tablename__ = "api_keys"
    __table_args__ = (Index("ix_api_keys_store_id", "store_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE", name="fk_api_keys_store_id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    # "public" keys go in the store's web page; "secret" keys only in the store's servers.
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    # First characters of the key, so people can tell keys apart.
    hint: Mapped[str] = mapped_column(String(24), nullable=False)
    last_used_at: Mapped[DateTime | None] = mapped_column(DateTime)
    revoked_at: Mapped[DateTime | None] = mapped_column(DateTime)

    store = relationship("Store", back_populates="api_keys")


class UsageCounter(db.Model):
    """How many times a store used something in one minute, day or month (UTC)."""

    __tablename__ = "usage_counters"

    store_id: Mapped[int] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE", name="fk_usage_counters_store_id"),
        primary_key=True,
    )
    metric: Mapped[str] = mapped_column(String(16), primary_key=True)
    period: Mapped[str] = mapped_column(String(8), primary_key=True)
    period_start: Mapped[DateTime] = mapped_column(DateTime, primary_key=True)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
