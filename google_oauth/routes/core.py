from urllib.parse import urlencode

from fastapi import APIRouter
from fastapi.responses import RedirectResponse

from nagi.apps.google_oauth.constants import GOOGLE_AUTHORIZATION_URL, GOOGLE_OAUTH_SCOPES
from nagi.apps.google_oauth.schemas.core import (
    GoogleOAuthMode,
    GoogleRedirectResponse,
    GoogleStatePayload,
)
from nagi.apps.google_oauth.services.oauth import encode_oauth_state
from nagi.extensions.environment import ENV_SETTINGS

google_oauth_ns = APIRouter(
    prefix="/api/v1/google",
    tags=["google-oauth"],
)


@google_oauth_ns.get(
    "/redirect",
    response_model=GoogleRedirectResponse,
)
def initiate_google_oauth(
    mode: GoogleOAuthMode,
    app_redirect_uri: str,
    api_redirect_uri: str,
    registration_id: str | None = None,
) -> RedirectResponse:
    state_payload = GoogleStatePayload(
        mode=mode,
        app_redirect_uri=app_redirect_uri,
        api_redirect_uri=api_redirect_uri,
        registration_id=registration_id,
    )
    state = encode_oauth_state(state_payload)

    params = {
        "client_id": ENV_SETTINGS.GOOGLE_OAUTH_CLIENT_ID,
        "redirect_uri": api_redirect_uri,
        "response_type": "code",
        "scope": " ".join(GOOGLE_OAUTH_SCOPES),
        "state": state,
        "access_type": "offline",
        "prompt": "consent",
    }

    redirect_url = f"{GOOGLE_AUTHORIZATION_URL}?{urlencode(params)}"
    return RedirectResponse(url=redirect_url, status_code=302)
