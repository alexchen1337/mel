from uuid import UUID

from nagi.apps.organization.daos.core import (
    get_organization_settings,
    get_workspaces_by_organization_id,
)
from nagi.apps.profile.models import User
from nagi.apps.workspace.daos.core import get_workspace_by_id


def get_intelligence_board_in_workspace_ids(*, user: User) -> list[UUID]:
    workspace = get_workspace_by_id(workspace_id=user.workspace_id)
    if workspace is None or workspace.organization_id is None:
        return [user.workspace_id]

    organization_settings = get_organization_settings(organization_id=workspace.organization_id)

    if (
        organization_settings is not None
        and not organization_settings.share_intelligence_boards_with_all_workspaces
    ):
        return [user.workspace_id]

    organization_workspaces = get_workspaces_by_organization_id(
        organization_id=workspace.organization_id
    )
    if not organization_workspaces:
        return [user.workspace_id]

    return [organization_workspace.id for organization_workspace in organization_workspaces]
