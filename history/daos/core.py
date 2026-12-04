from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from nagi.apps.history.enums import BaseHistoryEventType, HistoryEntity
from nagi.apps.history.models import Event, History
from nagi.extensions.database import db


def create_history_for_entity(
    workspace_id: UUID,
    entity_type: HistoryEntity,
    entity_id: UUID,
) -> History:
    history = History(
        workspace_id=workspace_id,
        entity_type=entity_type,
        entity_id=entity_id,
    )
    db.session.add(history)
    return history


def create_event_for_history(
    history: History,
    event_type: BaseHistoryEventType,
    secondary_text: str | None,
    acting_user_id: UUID | None,
    changes: list[dict] | None = None,
) -> Event:
    event = Event(
        workspace_id=history.workspace_id,
        history_id=history.id,
        event_type=event_type,
        secondary_text=secondary_text,
        acting_user_id=acting_user_id,
        changes=changes or [],
    )

    db.session.add(event)
    return event


def get_history_for_id(workspace_id: UUID, history_id: UUID) -> History | None:
    return db.session.execute(
        select(History)
        .where(History.workspace_id == workspace_id, History.id == history_id)
        .options(selectinload(History.events))
    ).scalar_one_or_none()
