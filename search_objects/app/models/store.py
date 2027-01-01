from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import db
from app.models.mixins import TimestampMixin, UuidMixin

STORE_ACTIVE = "active"
STORE_SUSPENDED = "suspended"

KEY_PUBLIC = "public"
KEY_SECRET = "secret"
KEY_KINDS = (KEY_PUBLIC, KEY_SECRET)

# Both slots work at the same time, so a store can move to one before replacing the other.
SLOT_PRIMARY = "primary"
SLOT_SECONDARY = "secondary"
KEY_SLOTS = (SLOT_PRIMARY, SLOT_SECONDARY)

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
    # Paid service: lets the users of the store see their own analytics.
    analytics_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Look of the embedded try-on: "#rrggbb", and the bucket key of the logo.
    brand_color: Mapped[str | None] = mapped_column(String(7))
    brand_logo: Mapped[str | None] = mapped_column(String(255))

    api_keys = relationship("ApiKey", back_populates="store", order_by="ApiKey.id")
    users = relationship("User", back_populates="store", order_by="User.email")

    @property
    def is_active(self) -> bool:
        return self.status == STORE_ACTIVE

    def api_key(self, kind: str, slot: str) -> "ApiKey | None":
        """Return the working key of a slot, or None when it has none."""
        for key in self.api_keys:
            if key.kind == kind and key.slot == slot and key.revoked_at is None:
                return key
        return None


class ApiKey(UuidMixin, TimestampMixin, db.Model):
    """A key slot of a store: primary or secondary, public or secret.

    Replacing a key overwrites its row, so the old one stops working at once. Only the hash is
    stored, so the key itself is shown once.
    """

    __tablename__ = "api_keys"
    __table_args__ = (
        UniqueConstraint("store_id", "kind", "slot", name="uq_api_keys_store_kind_slot"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE", name="fk_api_keys_store_id"), nullable=False
    )
    # "public" keys go in the store's web page; "secret" keys only in the store's servers.
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    slot: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    # First characters of the key, so people can tell keys apart.
    hint: Mapped[str] = mapped_column(String(24), nullable=False)
    issued_at: Mapped[DateTime] = mapped_column(DateTime, nullable=False)
    # Email of who created the key.
    issued_by: Mapped[str | None] = mapped_column(String(255))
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
