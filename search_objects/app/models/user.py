from sqlalchemy import DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import db
from app.models.mixins import TimestampMixin, UuidMixin


class User(UuidMixin, TimestampMixin, db.Model):
    """A person who can log in.

    With a store, it is a client: sees only that store, and manages its API keys.
    Without a store, it is a Livit admin: sees every store, and sets their limits.
    """

    __tablename__ = "users"
    __table_args__ = (Index("ix_users_store_id", "store_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int | None] = mapped_column(
        ForeignKey("stores.id", ondelete="CASCADE", name="fk_users_store_id")
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    # Empty until the person opens the link they were given and chooses a password.
    password_hash: Mapped[str | None] = mapped_column(String(255))
    failed_logins: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[DateTime | None] = mapped_column(DateTime)

    store = relationship("Store", back_populates="users")

    @property
    def is_livit_admin(self) -> bool:
        return self.store_id is None
