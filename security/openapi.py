from secrets import compare_digest

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from nagi.extensions.environment import ENV_SETTINGS, is_app_env

docs_security = HTTPBearer(auto_error=False)


def require_docs_bearer_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(docs_security),
) -> None:
    """
    Restrict documentation endpoints using a shared bearer token.
    """
    if is_app_env({"dev"}):
        return

    token = ENV_SETTINGS.OPENAPI_DOCS_BEARER_TOKEN

    if not token:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="OPENAPI_DOCS_BEARER_TOKEN is not configured",
        )

    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
        )

    if not compare_digest(credentials.credentials, token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token")
