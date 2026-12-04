from uuid import UUID

from fastapi import APIRouter, Depends

from nagi.apps.history.daos.core import get_history_for_id
from nagi.apps.history.exceptions import HistoryNotFound
from nagi.apps.history.models import History
from nagi.apps.history.schemas import HistorySchema
from nagi.apps.profile.models import User
from nagi.extensions.auth import get_current_user

auth_history_ns = APIRouter(
    prefix="/history", tags=["history"], dependencies=[Depends(get_current_user)]
)


@auth_history_ns.get("/{history_id}", response_model=HistorySchema)
async def get_history(
    history_id: UUID,
    user: User = Depends(get_current_user),
) -> HistorySchema:
    """
    First validate that the object exists and belongs to the user's workspace.
    Then retrieve its history.
    """
    history: History | None = get_history_for_id(user.workspace_id, history_id)
    if history is None:
        raise HistoryNotFound()

    return HistorySchema.model_validate(history)
