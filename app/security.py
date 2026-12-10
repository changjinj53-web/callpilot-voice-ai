"""Twilio request-signature validation.

Twilio signs every webhook with HMAC-SHA1 over the full URL plus the POST
parameters sorted by name. Verifying it means nobody else can drive the agent
(i.e. spend TTS/LLM money) by posting to the number's webhook.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from typing import Mapping


def compute_signature(auth_token: str, url: str, params: Mapping[str, str]) -> str:
    payload = url + "".join(f"{key}{params[key]}" for key in sorted(params))
    digest = hmac.new(auth_token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def valid_signature(auth_token: str, url: str, params: Mapping[str, str], signature: str | None) -> bool:
    if not auth_token:
        # Nothing to check against: fail closed for real deployments, allow local dev.
        return False
    if not signature:
        return False
    expected = compute_signature(auth_token, url, params)
    return hmac.compare_digest(expected, signature)
