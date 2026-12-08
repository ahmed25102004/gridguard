from datetime import datetime
import json
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base

if TYPE_CHECKING:
    from .asset import Asset
    from .chat_session import ChatSession
    from .user import User


class QALog(Base):
    """
    Audit log table storing all AI Maintenance Assistant queries, responses,
    verified equipment manual citations, and timestamps for regulatory compliance.
    """

    __tablename__ = "qa_logs"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    session_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("chat_sessions.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    asset_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("assets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    query: Mapped[str] = mapped_column(Text, nullable=False)
    ai_response: Mapped[str] = mapped_column(Text, nullable=False)
    citations_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    is_grounded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    verification_status: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="Verified Manual Answer",
    )
    status_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    max_similarity: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    latency_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    user: Mapped["User"] = relationship("User")
    asset: Mapped[Optional["Asset"]] = relationship("Asset")
    session: Mapped[Optional["ChatSession"]] = relationship(
        "ChatSession",
        back_populates="messages",
    )

    def parsed_citations(self) -> List[Dict[str, Any]]:
        """Deserialize stored JSON citations safely."""
        if not self.citations_json:
            return []
        try:
            data = json.loads(self.citations_json)
            return data if isinstance(data, list) else []
        except (TypeError, ValueError):
            return []

    def __repr__(self) -> str:
        return (
            f"<QALog(id={self.id}, user_id={self.user_id}, asset_id={self.asset_id}, "
            f"is_grounded={self.is_grounded})>"
        )
