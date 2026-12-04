import logging
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from nagi.apps.google_oauth.exceptions.core import GoogleOAuthError, StateValidationError
from nagi.apps.google_oauth.schemas.core import (
    GoogleCallbackRequest,
    GoogleOAuthMode,
    GoogleUserInfo,
)
from nagi.apps.google_oauth.services.auth import (
    create_auth_user_via_gotrue,
    find_auth_user_by_email,
    generate_session_tokens,
    generate_session_via_magiclink,
    issue_google_registration_token,
)
from nagi.apps.google_oauth.services.oauth import (
    decode_oauth_state,
    exchange_code_for_tokens,
    fetch_user_info,
)
from nagi.apps.workspace.utils import issue_registration_token, verify_registration_token
from nagi.extensions.database import managed_transaction

logger = logging.getLogger(__name__)

google_oauth_callback_ns = APIRouter(
    prefix="/api/v1/google",
    tags=["google-oauth"],
)


def _build_error_redirect(base_url: str, error: str) -> str:
    separator = "&" if "?" in base_url else "?"
    return f"{base_url}{separator}error={error}"


def _build_success_redirect(base_url: str, tokens: dict, rid: str | None = None) -> str:
    hash_params = {
        "access_token": tokens["access_token"],
        "refresh_token": tokens["refresh_token"],
        "token_type": tokens["token_type"],
        "expires_in": str(tokens["expires_in"]),
    }
    hash_fragment = urlencode(hash_params)

    # Add registration ID to query params if provided (for signup flow)
    if rid:
        separator = "&" if "?" in base_url else "?"
        return f"{base_url}{separator}rid={rid}#{hash_fragment}"

    return f"{base_url}#{hash_fragment}"


@google_oauth_callback_ns.get("/callback")
@managed_transaction
async def handle_google_callback(request: Request) -> RedirectResponse:
    callback = GoogleCallbackRequest(
        code=request.query_params.get("code"),
        state=request.query_params.get("state"),
        error=request.query_params.get("error"),
        error_description=request.query_params.get("error_description"),
    )

    if callback.error:
        logger.warning(f"Google OAuth error: {callback.error} - {callback.error_description}")
        raise HTTPException(status_code=400, detail="Google OAuth authorization denied")

    if not callback.state:
        logger.error("Missing OAuth state in callback")
        raise HTTPException(status_code=400, detail="Invalid OAuth callback: missing state")

    try:
        state_payload = decode_oauth_state(callback.state)
    except StateValidationError as e:
        logger.warning(f"Invalid OAuth state: {e}")
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state")

    app_redirect_uri = state_payload.app_redirect_uri
    api_redirect_uri = state_payload.api_redirect_uri
    mode = state_payload.mode

    parsed = urlparse(app_redirect_uri)
    base_site_url = f"{parsed.scheme}://{parsed.netloc}"
    login_url = f"{base_site_url}/login"
    signup_url = f"{base_site_url}/signup"
    google_signup_url = f"{base_site_url}/signup/google"

    if not callback.code:
        logger.warning("Missing authorization code in callback")
        error_url = login_url if mode == GoogleOAuthMode.LOGIN else signup_url
        return RedirectResponse(
            url=_build_error_redirect(error_url, "missing_code"),
            status_code=302,
        )

    try:
        token_response = exchange_code_for_tokens(callback.code, api_redirect_uri)
        access_token = token_response.get("access_token")
        if not access_token:
            raise GoogleOAuthError("No access token in response")

        user_info = fetch_user_info(access_token)
        logger.info(f"Google OAuth user info received for: {user_info.email}")

    except GoogleOAuthError as e:
        logger.error(f"Google OAuth error: {e}")
        error_url = login_url if mode == GoogleOAuthMode.LOGIN else signup_url
        return RedirectResponse(
            url=_build_error_redirect(error_url, "oauth_failed"),
            status_code=302,
        )

    if mode == GoogleOAuthMode.LOGIN:
        return _handle_login_callback(user_info, login_url, app_redirect_uri)
    elif mode == GoogleOAuthMode.ORGANIZATION_SIGNUP:
        organization_signup_url = f"{base_site_url}/organization-signup/google"
        return _handle_organization_signup_callback(
            user_info=user_info,
            signup_url=signup_url,
            organization_signup_url=organization_signup_url,
        )
    elif mode == GoogleOAuthMode.INVITE:
        return _handle_invite_callback(
            user_info=user_info,
            registration_id=state_payload.registration_id,
            invite_url=app_redirect_uri,
            signup_url=signup_url,
        )
    elif mode == GoogleOAuthMode.ORGANIZATION_LINK:
        return _handle_organization_link_callback(
            user_info=user_info,
            registration_id=state_payload.registration_id,
            org_link_url=app_redirect_uri,
            signup_url=signup_url,
        )
    else:
        return _handle_signup_callback(user_info, signup_url, google_signup_url)


def _handle_login_callback(
    user_info: GoogleUserInfo,
    login_url: str,
    success_redirect_url: str,
) -> RedirectResponse:
    auth_user = find_auth_user_by_email(user_info.email)

    if not auth_user:
        logger.info(f"Login attempt for non-existent user: {user_info.email}")
        return RedirectResponse(
            url=_build_error_redirect(login_url, "account_not_found"),
            status_code=302,
        )

    try:
        tokens = generate_session_via_magiclink(auth_user.email)
    except Exception as e:
        logger.error(f"Failed to generate session: {e}")
        return RedirectResponse(
            url=_build_error_redirect(login_url, "session_failed"),
            status_code=302,
        )

    return RedirectResponse(
        url=_build_success_redirect(success_redirect_url, tokens),
        status_code=302,
    )


def _handle_signup_callback(
    user_info: GoogleUserInfo,
    signup_url: str,
    google_signup_url: str,
) -> RedirectResponse:
    auth_user = find_auth_user_by_email(user_info.email)

    if auth_user:
        logger.info(f"Signup attempt for existing user: {user_info.email}")
        return RedirectResponse(
            url=_build_error_redirect(signup_url, "account_exists"),
            status_code=302,
        )

    try:
        gotrue_user = create_auth_user_via_gotrue(user_info)
        gotrue_user_id = gotrue_user.get("id")
        if not gotrue_user_id:
            raise Exception("No user ID in GoTrue response")
        logger.info(f"Created GoTrue user: {gotrue_user_id}")
    except Exception as e:
        logger.error(f"Failed to create GoTrue user: {e}")
        return RedirectResponse(
            url=_build_error_redirect(signup_url, "signup_failed"),
            status_code=302,
        )

    registration_token = issue_google_registration_token(user_info)

    try:
        tokens = generate_session_tokens(user_info.email)
    except Exception as e:
        logger.error(f"Failed to generate session: {e}")
        return RedirectResponse(
            url=_build_error_redirect(signup_url, "session_failed"),
            status_code=302,
        )

    return RedirectResponse(
        url=_build_success_redirect(google_signup_url, tokens, rid=registration_token),
        status_code=302,
    )


def _handle_organization_signup_callback(
    user_info: GoogleUserInfo,
    signup_url: str,
    organization_signup_url: str,
) -> RedirectResponse:
    """Handle Google OAuth callback for organization signup flow."""
    auth_user = find_auth_user_by_email(user_info.email)

    if auth_user:
        logger.info(f"Organization signup attempt for existing user: {user_info.email}")
        return RedirectResponse(
            url=_build_error_redirect(signup_url, "account_exists"),
            status_code=302,
        )

    try:
        gotrue_user = create_auth_user_via_gotrue(user_info)
        gotrue_user_id = gotrue_user.get("id")
        if not gotrue_user_id:
            raise Exception("No user ID in GoTrue response")
        logger.info(f"Created GoTrue user for organization signup: {gotrue_user_id}")
    except Exception as e:
        logger.error(f"Failed to create GoTrue user: {e}")
        return RedirectResponse(
            url=_build_error_redirect(signup_url, "signup_failed"),
            status_code=302,
        )

    registration_token = issue_google_registration_token(
        user_info=user_info,
        is_organization=True,
    )

    try:
        tokens = generate_session_tokens(user_info.email)
    except Exception as e:
        logger.error(f"Failed to generate session: {e}")
        return RedirectResponse(
            url=_build_error_redirect(signup_url, "session_failed"),
            status_code=302,
        )

    return RedirectResponse(
        url=_build_success_redirect(organization_signup_url, tokens, rid=registration_token),
        status_code=302,
    )


def _handle_invite_callback(
    user_info: GoogleUserInfo,
    registration_id: str | None,
    invite_url: str,
    signup_url: str,
) -> RedirectResponse:
    if not registration_id:
        logger.error("Missing registration_id in invite callback state")
        return RedirectResponse(
            url=_build_error_redirect(signup_url, "invalid_invite"),
            status_code=302,
        )

    auth_user = find_auth_user_by_email(user_info.email)

    if not auth_user:
        try:
            gotrue_user = create_auth_user_via_gotrue(user_info)
            gotrue_user_id = gotrue_user.get("id")
            if not gotrue_user_id:
                raise Exception("No user ID in GoTrue response")
            logger.info(f"Created GoTrue user for invite: {gotrue_user_id}")
        except Exception as e:
            logger.error(f"Failed to create GoTrue user for invite: {e}")
            return RedirectResponse(
                url=_build_error_redirect(signup_url, "signup_failed"),
                status_code=302,
            )

    enriched_rid = _enrich_invite_token_with_google_names(
        registration_id=registration_id,
        user_info=user_info,
    )

    try:
        tokens = generate_session_via_magiclink(user_info.email)
        logger.info(f"Generated session tokens for invite user: {user_info.email}")
    except Exception as e:
        logger.error(f"Failed to generate session for invite: {e}")
        return RedirectResponse(
            url=_build_error_redirect(signup_url, "session_failed"),
            status_code=302,
        )

    final_invite_url = _replace_rid_in_url(url=invite_url, new_rid=enriched_rid)
    redirect_url = _build_success_redirect(final_invite_url, tokens)
    logger.info(f"Invite callback redirecting to: {redirect_url[:200]}")

    return RedirectResponse(
        url=redirect_url,
        status_code=302,
    )


def _enrich_invite_token_with_google_names(
    *,
    registration_id: str,
    user_info: GoogleUserInfo,
) -> str:
    """Re-issue the invite registration token with Google-provided names."""
    try:
        original_data = verify_registration_token(registration_id)
        original_data.pop("iat", None)
        original_data.pop("exp", None)
        original_data.pop("typ", None)
        original_data["google_first_name"] = user_info.given_name or ""
        original_data["google_last_name"] = user_info.family_name or ""
        return issue_registration_token(payload=original_data, ttl_minutes=7 * 24 * 60)
    except Exception:
        logger.warning("Failed to enrich invite token with Google names, using original")
        return registration_id


def _replace_rid_in_url(*, url: str, new_rid: str) -> str:
    """Replace the rid query parameter in a URL with a new value."""
    parsed = urlparse(url)
    params = parse_qs(parsed.query, keep_blank_values=True)
    params["rid"] = [new_rid]
    new_query = urlencode(params, doseq=True)
    return urlunparse(parsed._replace(query=new_query))


def _replace_token_in_url(*, url: str, new_token: str) -> str:
    """Replace the token query parameter in a URL with a new value."""
    parsed = urlparse(url)
    params = parse_qs(parsed.query, keep_blank_values=True)
    params["token"] = [new_token]
    new_query = urlencode(params, doseq=True)
    return urlunparse(parsed._replace(query=new_query))


def _handle_organization_link_callback(
    user_info: GoogleUserInfo,
    registration_id: str | None,
    org_link_url: str,
    signup_url: str,
) -> RedirectResponse:
    if not registration_id:
        logger.error("Missing registration_id in org link callback state")
        return RedirectResponse(
            url=_build_error_redirect(signup_url, "invalid_invite"),
            status_code=302,
        )

    auth_user = find_auth_user_by_email(user_info.email)

    if not auth_user:
        try:
            gotrue_user = create_auth_user_via_gotrue(user_info)
            gotrue_user_id = gotrue_user.get("id")
            if not gotrue_user_id:
                raise Exception("No user ID in GoTrue response")
            logger.info(f"Created GoTrue user for org link: {gotrue_user_id}")
        except Exception as e:
            logger.error(f"Failed to create GoTrue user for org link: {e}")
            return RedirectResponse(
                url=_build_error_redirect(signup_url, "signup_failed"),
                status_code=302,
            )

    enriched_token = _enrich_invite_token_with_google_names(
        registration_id=registration_id,
        user_info=user_info,
    )

    try:
        tokens = generate_session_via_magiclink(user_info.email)
        logger.info(f"Generated session tokens for org link user: {user_info.email}")
    except Exception as e:
        logger.error(f"Failed to generate session for org link: {e}")
        return RedirectResponse(
            url=_build_error_redirect(signup_url, "session_failed"),
            status_code=302,
        )

    final_url = _replace_token_in_url(url=org_link_url, new_token=enriched_token)
    redirect_url = _build_success_redirect(final_url, tokens)
    logger.info(f"Org link callback redirecting to: {redirect_url[:200]}")

    return RedirectResponse(url=redirect_url, status_code=302)
