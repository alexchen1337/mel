from enum import StrEnum

from pydantic import BaseModel


class GoogleOAuthMode(StrEnum):
    LOGIN = "LOGIN"
    SIGNUP = "SIGNUP"
    ORGANIZATION_SIGNUP = "ORGANIZATION_SIGNUP"
    INVITE = "INVITE"
    ORGANIZATION_LINK = "ORGANIZATION_LINK"


class GoogleRedirectResponse(BaseModel):
    redirect_url: str


class GoogleCallbackRequest(BaseModel):
    code: str | None = None
    state: str | None = None
    error: str | None = None
    error_description: str | None = None


class GoogleStatePayload(BaseModel):
    mode: GoogleOAuthMode
    app_redirect_uri: str
    api_redirect_uri: str
    registration_id: str | None = None


class GoogleUserInfo(BaseModel):
    email: str
    email_verified: bool = False
    given_name: str | None = None
    family_name: str | None = None
    picture: str | None = None
    sub: str  # Google's unique user ID
