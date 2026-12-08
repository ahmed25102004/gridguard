from datetime import datetime
import json
from typing import TYPE_CHECKING, Any, Dict, Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, event, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base

if TYPE_CHECKING:
    from .user import User


class AuditLog(Base):
    """
    Append-only security and operations audit log recording authenticated
    platform mutations across Auth, Assets, and Work Orders.
    """

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    action_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    asset_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("assets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    substation_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("substations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    work_order_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("work_orders.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    ip_address: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    before_values_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    after_values_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    details: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    user: Mapped[Optional["User"]] = relationship("User", lazy="selectin")

    def parsed_before(self) -> Optional[Dict[str, Any]]:
        if not self.before_values_json:
            return None
        try:
            data = json.loads(self.before_values_json)
            return data if isinstance(data, dict) else None
        except (TypeError, ValueError):
            return None

    def parsed_after(self) -> Optional[Dict[str, Any]]:
        if not self.after_values_json:
            return None
        try:
            data = json.loads(self.after_values_json)
            return data if isinstance(data, dict) else None
        except (TypeError, ValueError):
            return None

    def __repr__(self) -> str:
        return (
            f"<AuditLog(id={self.id}, action_type={self.action_type!r}, "
            f"user_id={self.user_id}, asset_id={self.asset_id})>"
        )


@event.listens_for(AuditLog, "before_update")
def _prevent_audit_log_update(mapper, connection, target):
    raise ValueError("Audit logs are immutable and cannot be modified.")


@event.listens_for(AuditLog, "before_delete")
def _prevent_audit_log_delete(mapper, connection, target):
    raise ValueError("Audit logs are append-only and cannot be deleted.")
