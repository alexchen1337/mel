from __future__ import annotations

import base64
import hmac
import json
from datetime import datetime, timezone
from hashlib import sha256
from typing import Any


class TokenVerificationError(Exception):
    pass


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def hs256_sign(message: str | bytes, secret: str) -> str:
    if isinstance(message, str):
        message_bytes = message.encode()
    else:
        message_bytes = message
    sig = hmac.new(secret.encode(), message_bytes, sha256).digest()
    return b64url_encode(sig)


def verify_hs256_jwt(
    token: str,
    secret: str,
    *,
    expected_alg: str = "HS256",
    check_exp: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        header_b64, payload_b64, sig_b64 = token.split(".")
    except ValueError:
        raise TokenVerificationError("invalid_token_format")

    try:
        header = json.loads(b64url_decode(header_b64))
        payload = json.loads(b64url_decode(payload_b64))
    except Exception:
        raise TokenVerificationError("invalid_token_payload")

    if header.get("alg") != expected_alg:
        raise TokenVerificationError("unsupported_jwt_algorithm")

    signing_input = f"{header_b64}.{payload_b64}"
    expected_b64 = hs256_sign(signing_input, secret)
    if not hmac.compare_digest(expected_b64, sig_b64):
        raise TokenVerificationError("invalid_token_signature")

    if check_exp:
        exp = payload.get("exp")
        if exp is not None:
            now = int(datetime.now(timezone.utc).timestamp())
            if now >= int(exp):
                raise TokenVerificationError("token_expired")

    return header, payload
