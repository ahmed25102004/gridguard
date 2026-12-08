from datetime import datetime
from typing import TYPE_CHECKING, List, Optional
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base

if TYPE_CHECKING:
    from .role import Role
    from .substation import Substation


class User(Base):
    """Represents an authenticated user within the GridGuard platform."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    email: Mapped[str] = mapped_column(
        String(255), unique=True, index=True, nullable=False
    )
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Foreign key referencing the assigned role with RESTRICT cascade rule
    role_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("roles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    # Optional tenant/substation isolation boundary (NULL = global/cross-substation)
    substation_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey(
            "substations.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_users_substation_id",
        ),
        nullable=True,
        index=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Relationships
    role: Mapped["Role"] = relationship(
        "Role",
        back_populates="users",
        lazy="selectin",
    )

    assigned_substation: Mapped[Optional["Substation"]] = relationship(
        "Substation",
        foreign_keys=[substation_id],
        lazy="selectin",
    )

    substations: Mapped[List["Substation"]] = relationship(
        "Substation",
        foreign_keys="Substation.created_by_id",
        back_populates="created_by",
    )

    def __repr__(self) -> str:
        """Safe string representation strictly omitting credentials."""
        return f"<User(id={self.id}, email='{self.email}', role_id={self.role_id}, is_active={self.is_active})>"
