import logging
import secrets
from urllib.parse import parse_qs, urlparse

import requests
from sqlalchemy import func, select

from nagi.apps.google_oauth.exceptions.core import GoTrueAdminError
from nagi.apps.google_oauth.schemas.core import GoogleUserInfo
from nagi.apps.profile.models import AuthUser
from nagi.apps.workspace.utils import issue_registration_token, mint_service_role_jwt
from nagi.extensions.database import db
from nagi.extensions.environment import ENV_SETTINGS

logger = logging.getLogger(__name__)

_temp_passwords: dict[str, str] = {}


def find_auth_user_by_email(email: str) -> AuthUser | None:
    query = select(AuthUser).where(func.lower(AuthUser.email) == email.lower())
    return db.session.execute(query).scalar_one_or_none()


def create_auth_user_via_gotrue(user_info: GoogleUserInfo) -> dict:
    base = ENV_SETTINGS.SUPABASE_URL
    jwt_secret = ENV_SETTINGS.SUPABASE_JWT_SECRET
    if not base or not jwt_secret:
        logger.error("Missing SUPABASE_URL or SUPABASE_JWT_SECRET for GoTrue admin API")
        raise GoTrueAdminError()

    token = mint_service_role_jwt(jwt_secret)
    temp_password = secrets.token_urlsafe(32)

    try:
        resp = requests.post(
            f"{base}/admin/users",
            json={
                "email": user_info.email,
                "password": temp_password,
                "email_confirm": True,
                "user_metadata": {
                    "given_name": user_info.given_name,
                    "family_name": user_info.family_name,
                    "picture": user_info.picture,
                    "provider": "google",
                    "google_sub": user_info.sub,
                },
                "app_metadata": {
                    "provider": "google",
                    "providers": ["google"],
                },
            },
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            timeout=10,
        )
        resp.raise_for_status()
        result = resp.json()
        _temp_passwords[user_info.email.lower()] = temp_password
        return result
    except requests.exceptions.HTTPError as e:
        error_body = e.response.text if e.response is not None else "No response body"
        logger.error(f"GoTrue admin user creation failed: {e.response.status_code} - {error_body}")
        raise GoTrueAdminError()
    except Exception as e:
        logger.error(f"GoTrue admin user creation failed: {e}")
        raise GoTrueAdminError()


def generate_session_via_magiclink(email: str) -> dict:
    base = ENV_SETTINGS.SUPABASE_URL
    jwt_secret = ENV_SETTINGS.SUPABASE_JWT_SECRET
    if not base or not jwt_secret:
        raise GoTrueAdminError()

    token = mint_service_role_jwt(jwt_secret)

    try:
        generate_resp = requests.post(
            f"{base}/admin/generate_link",
            json={
                "type": "magiclink",
                "email": email,
            },
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            timeout=10,
        )
        generate_resp.raise_for_status()
        link_data = generate_resp.json()
    except requests.RequestException as e:
        logger.error(f"Failed to generate magic link for {email}: {e}")
        raise GoTrueAdminError()

    action_link = link_data.get("action_link")
    if not action_link:
        logger.error(f"No action_link in generate_link response: {link_data}")
        raise GoTrueAdminError()

    parsed_url = urlparse(action_link)
    query_params = parse_qs(parsed_url.query)
    token_list = query_params.get("token")
    if not token_list:
        logger.error(f"No token in action_link URL: {action_link}")
        raise GoTrueAdminError()
    raw_token = token_list[0]

    try:
        verify_resp = requests.get(
            f"{base}/verify",
            params={
                "type": "magiclink",
                "token": raw_token,
                "redirect_to": base,
            },
            allow_redirects=False,
            timeout=10,
        )
        if verify_resp.status_code not in (302, 303):
            logger.error(f"Unexpected verify response status: {verify_resp.status_code}")
            raise GoTrueAdminError()

        location = verify_resp.headers.get("Location", "")
        if "#" not in location:
            logger.error(f"No fragment in verify redirect: {location}")
            raise GoTrueAdminError()

        fragment = location.split("#", 1)[1]
        fragment_params = parse_qs(fragment)

    except requests.RequestException as e:
        logger.error(f"Failed to verify magic link for {email}: {e}")
        raise GoTrueAdminError()

    access_token_list = fragment_params.get("access_token")
    refresh_token_list = fragment_params.get("refresh_token")
    expires_in_list = fragment_params.get("expires_in")

    access_token = access_token_list[0] if access_token_list else None
    refresh_token = refresh_token_list[0] if refresh_token_list else None
    expires_in = int(expires_in_list[0]) if expires_in_list else 3600

    if not access_token:
        logger.error(f"No access_token in verify redirect fragment: {fragment_params}")
        raise GoTrueAdminError()

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": expires_in,
    }


def generate_session_tokens(email: str) -> dict:
    base = ENV_SETTINGS.SUPABASE_URL
    if not base:
        raise GoTrueAdminError()

    temp_password = _temp_passwords.pop(email.lower(), None)
    if not temp_password:
        raise GoTrueAdminError()

    try:
        resp = requests.post(
            f"{base}/token?grant_type=password",
            json={
                "email": email,
                "password": temp_password,
            },
            headers={"Content-Type": "application/json"},
            timeout=10,
        )
        resp.raise_for_status()
        session_data = resp.json()
    except requests.RequestException as e:
        logger.error(f"Failed to generate session via password grant: {e}")
        raise GoTrueAdminError()

    access_token = session_data.get("access_token")
    refresh_token = session_data.get("refresh_token")
    expires_in = session_data.get("expires_in", 3600)

    if not access_token:
        logger.error(f"No access_token in token response: {session_data}")
        raise GoTrueAdminError()

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": expires_in,
    }


def issue_google_registration_token(
    user_info: GoogleUserInfo,
    is_organization: bool = False,
) -> str:
    payload: dict = {
        "email": user_info.email,
        "first_name": user_info.given_name or "",
        "last_name": user_info.family_name or "",
        "provider": "google",
        "google_sub": user_info.sub,
    }
    if is_organization:
        payload["is_organization"] = True
    return issue_registration_token(payload, ttl_minutes=60)
