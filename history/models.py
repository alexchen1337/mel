from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from nagi.apps.history.enums import BaseHistoryEventType, HistoryEntity
from nagi.extensions.base_model import BaseModel
from nagi.extensions.db_fields import TextEnum

if TYPE_CHECKING:
    from nagi.apps.profile.models import User


class History(BaseModel):
    __tablename__ = "history"
    __table_args__ = (
        UniqueConstraint("workspace_id", "entity_type", "entity_id", name="uq_history_entity"),
        {"schema": "history"},
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("workspace.workspace.id"), nullable=False, index=True
    )

    entity_type: Mapped[HistoryEntity] = mapped_column(TextEnum(HistoryEntity), nullable=False)
    entity_id: Mapped[UUID] = mapped_column(PG_UUID, nullable=False)

    events: Mapped[list["Event"]] = relationship(
        "Event",
        back_populates="history",
        cascade="all, delete-orphan",
        order_by="Event.created_at.desc()",
    )


class Event(BaseModel):
    __tablename__ = "event"
    __table_args__ = (
        Index("ix_event_created_at", "created_at"),
        {"schema": "history"},
    )

    workspace_id: Mapped[UUID] = mapped_column(
        PG_UUID, ForeignKey("workspace.workspace.id"), nullable=False, index=True
    )

    history_id: Mapped[UUID] = mapped_column(
        PG_UUID,
        ForeignKey("history.history.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    history: Mapped["History"] = relationship("History", back_populates="events")

    event_type: Mapped[BaseHistoryEventType] = mapped_column(
        TextEnum(BaseHistoryEventType), nullable=False
    )
    secondary_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    changes: Mapped[list[dict]] = mapped_column(
        JSONB, nullable=False, server_default="[]", default=list
    )

    acting_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID,
        ForeignKey("profile.user.id"),
        nullable=True,
        index=True,
    )

    acting_user: Mapped["User | None"] = relationship("User")
