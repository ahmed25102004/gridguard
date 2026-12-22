from datetime import datetime
from typing import TYPE_CHECKING, Optional
from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base

if TYPE_CHECKING:
    from .substation import Substation
    from .user import User
    from .work_order import WorkOrder


class MediaAttachment(Base):
    """
    Stores metadata and cryptographic integrity records for substation inspection
    media (photos, PDF reports) stored in MinIO / S3-compatible object storage
    and linked to a maintenance WorkOrder.
    """

    __tablename__ = "media_attachments"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    file_id: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    work_order_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("work_orders.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    substation_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("substations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    uploaded_by_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    thumbnail_path: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)

    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256_checksum: Mapped[str] = mapped_column(
        String(64), nullable=False, index=True
    )
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # Relationships
    work_order: Mapped["WorkOrder"] = relationship(
        "WorkOrder",
        back_populates="attachments",
        lazy="selectin",
    )
    uploaded_by: Mapped[Optional["User"]] = relationship(
        "User",
        foreign_keys=[uploaded_by_id],
        lazy="selectin",
    )
    substation: Mapped[Optional["Substation"]] = relationship(
        "Substation",
        foreign_keys=[substation_id],
        lazy="selectin",
    )

    def __repr__(self) -> str:
        return (
            f"<MediaAttachment(id={self.id}, file_id='{self.file_id}', "
            f"work_order_id={self.work_order_id}, content_type='{self.content_type}', "
            f"file_size={self.file_size})>"
        )
