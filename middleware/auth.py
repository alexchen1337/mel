import logging
from uuid import UUID

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from nagi.apps.profile.daos.core import get_user_by_auth_user_id
from nagi.extensions.auth import parse_jwt_to_current_user

logger = logging.getLogger(__name__)


class AuthMiddleware(BaseHTTPMiddleware):
    """
    Parse JWT and optionally fetch User object from database.

    Sets request.state:
    - auth_user: CurrentAuthUserData (parsed from JWT token)
    - workspace_id: UUID (from X-Workspace-Id header, if present)
    - user: User (SQLAlchemy model from profile.user table, if X-Workspace-Id present and user exists)

    Fails silently - route dependencies handle authentication enforcement.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if auth_header := request.headers.get("Authorization"):
            if auth_header.startswith("Bearer "):
                token = auth_header.split(" ", 1)[1]
                try:
                    auth_user = parse_jwt_to_current_user(token)
                    request.state.auth_user = auth_user

                    if workspace_id_header := request.headers.get("X-Workspace-Id"):
                        workspace_id = UUID(workspace_id_header)
                        request.state.workspace_id = workspace_id
                        user = get_user_by_auth_user_id(
                            auth_user_id=UUID(auth_user.user_id),
                            workspace_id=workspace_id,
                        )
                        if user:
                            request.state.user = user
                except Exception as e:
                    logger.warning(
                        f"Failed to parse JWT or fetch user: {e}",
                        extra={"auth_header": auth_header},
                    )

        response = await call_next(request)
        return response
