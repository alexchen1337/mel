import logging

import sentry_sdk
from ddtrace import tracer as dd_tracer
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from nagi.extensions.request_context import (
    set_user_context_in_request,
    set_workspace_id_in_request_context,
)

logger = logging.getLogger(__name__)

# Headers that are safe to capture in traces (no sensitive data)
ALLOWLIST_TRACE_HEADERS = [
    "x-logrocket-url",
]


class ObservabilityMiddleware(BaseHTTPMiddleware):
    """
    Sets observability context from authenticated request data.

    Reads request.state (populated by AuthMiddleware) and sets:
    - Sentry tags for error tracking
    - Datadog span tags for APM
    - ContextVars for application code access (logging, etc.)
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        user = getattr(request.state, "user", None)
        workspace_id = getattr(request.state, "workspace_id", None)

        if user:
            user_id_str = str(user.id)
            workspace_id_str = str(user.workspace_id)

            sentry_sdk.set_tag("user.id", user_id_str)
            sentry_sdk.set_tag("workspace.id", workspace_id_str)

            span = dd_tracer.current_span()
            if span:
                span.set_tag("user.id", user_id_str)
                span.set_tag("user.email", user.email)
                span.set_tag("workspace.id", workspace_id_str)

            set_user_context_in_request(user_id=user.id, email=user.email)
            set_workspace_id_in_request_context(user.workspace_id)

        elif workspace_id:
            workspace_id_str = str(workspace_id)

            sentry_sdk.set_tag("workspace.id", workspace_id_str)

            span = dd_tracer.current_span()
            if span:
                span.set_tag("workspace.id", workspace_id_str)

            set_workspace_id_in_request_context(workspace_id)

        # Capture allowlisted headers in Datadog traces
        span = dd_tracer.current_span()
        if span:
            for header in ALLOWLIST_TRACE_HEADERS:
                value = request.headers.get(header)
                if value:
                    span.set_tag(f"http.request.headers.{header}", value)

        response = await call_next(request)
        return response
