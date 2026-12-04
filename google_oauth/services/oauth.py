import json
import logging
from datetime import datetime, timedelta, timezone

import requests

from nagi.apps.google_oauth.constants import GOOGLE_TOKEN_URL, GOOGLE_USERINFO_URL
from nagi.apps.google_oauth.exceptions.core import (
    StateValidationError,
    TokenExchangeError,
    UserInfoError,
)
from nagi.apps.google_oauth.schemas.core import GoogleOAuthMode, GoogleStatePayload, GoogleUserInfo
from nagi.extensions.environment import ENV_SETTINGS
from nagi.security.util import b64url_encode, hs256_sign, verify_hs256_jwt

logger = logging.getLogger(__name__)


def encode_oauth_state(payload: GoogleStatePayload, ttl_minutes: int = 10) -> str:
    secret = ENV_SETTINGS.APP_SIGNING_SECRET
    if not secret:
        raise RuntimeError("APP_SIGNING_SECRET not configured")

    header = {"alg": "HS256", "typ": "JWT"}
    now = int(datetime.now(timezone.utc).timestamp())
    exp = int((datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes)).timestamp())

    body: dict = {
        "mode": payload.mode.value,
        "app_redirect_uri": payload.app_redirect_uri,
        "api_redirect_uri": payload.api_redirect_uri,
        "iat": now,
        "exp": exp,
    }
    if payload.registration_id:
        body["registration_id"] = payload.registration_id

    header_b64 = b64url_encode(json.dumps(header, separators=(",", ":")).encode())
    body_b64 = b64url_encode(json.dumps(body, separators=(",", ":")).encode())
    signing_input = f"{header_b64}.{body_b64}"
    sig_b64 = hs256_sign(signing_input, secret)
    return f"{signing_input}.{sig_b64}"


def decode_oauth_state(state: str) -> GoogleStatePayload:
    secret = ENV_SETTINGS.APP_SIGNING_SECRET
    if not secret:
        raise RuntimeError("APP_SIGNING_SECRET not configured")

    try:
        _, claims = verify_hs256_jwt(state, secret, expected_alg="HS256", check_exp=True)
    except Exception as e:
        logger.warning(f"Failed to verify OAuth state: {e}")
        raise StateValidationError()

    return GoogleStatePayload(
        mode=GoogleOAuthMode(claims["mode"]),
        app_redirect_uri=claims["app_redirect_uri"],
        api_redirect_uri=claims["api_redirect_uri"],
        registration_id=claims.get("registration_id"),
    )


def exchange_code_for_tokens(code: str, redirect_uri: str) -> dict:
    try:
        response = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": ENV_SETTINGS.GOOGLE_OAUTH_CLIENT_ID,
                "client_secret": ENV_SETTINGS.GOOGLE_OAUTH_CLIENT_SECRET,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=10,
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException as e:
        logger.error(f"Failed to exchange code for tokens: {e}")
        raise TokenExchangeError()


def fetch_user_info(access_token: str) -> GoogleUserInfo:
    try:
        response = requests.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        )
        response.raise_for_status()
        data = response.json()
        return GoogleUserInfo(
            email=data["email"],
            email_verified=data.get("email_verified", False),
            given_name=data.get("given_name"),
            family_name=data.get("family_name"),
            picture=data.get("picture"),
            sub=data["sub"],
        )
    except requests.RequestException as e:
        logger.error(f"Failed to fetch user info: {e}")
        raise UserInfoError()
    except KeyError as e:
        logger.error(f"Missing required field in Google response: {e}")
        raise UserInfoError()
