"""Sensitive data redaction helpers for logs and audit views."""

from __future__ import annotations

import re
from typing import Any

REDACTED_VALUE = "[REDACTED]"

_SENSITIVE_KEY_TOKENS = (
    "password",
    "passwd",
    "secret",
    "token",
    "authorization",
    "cookie",
    "jwt",
    "api_key",
    "apikey",
    "credential",
    "private_key",
    "approval_proof",
    "x-internal-mcp-token",
    "x-actor-assertion",
    "image_base64",
    "photo_base64",
    "base64",
    "data_url",
    "csrf",
)

_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_DATA_URI_RE = re.compile(r"(?i)data:image/[a-z0-9.+-]+;base64,[A-Za-z0-9+/=\s]+")
_TG_BOT_TOKEN_RE = re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b")
_API_KEY_RE = re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}\b")
_URL_CREDS_RE = re.compile(r"(://)([^:/@\s]+):([^/@\s]+)@")
_URL_TOKEN_PARAM_RE = re.compile(r"(?i)([?&](?:token|activation_token)=)[^&\s]+")
_LONG_B64_RE = re.compile(r"\b[A-Za-z0-9+/]{120,}={0,2}\b")


def is_sensitive_key(key: str) -> bool:
    """Return True if a dictionary key name indicates sensitive data."""
    lowered = key.strip().lower()
    return any(token in lowered for token in _SENSITIVE_KEY_TOKENS)


def redact_text(value: str) -> str:
    """Redact tokens, passwords, JWTs, API keys, and base64 image payloads from text."""
    if not value:
        return value
    masked = _DATA_URI_RE.sub("[REDACTED_BASE64_IMAGE]", value)
    masked = _BEARER_RE.sub("Bearer [REDACTED]", masked)
    masked = _JWT_RE.sub("[REDACTED_JWT]", masked)
    masked = _TG_BOT_TOKEN_RE.sub("[REDACTED_BOT_TOKEN]", masked)
    masked = _API_KEY_RE.sub("[REDACTED_API_KEY]", masked)
    masked = _URL_CREDS_RE.sub(r"\1[REDACTED]:[REDACTED]@", masked)
    masked = _URL_TOKEN_PARAM_RE.sub(r"\1[REDACTED]", masked)
    masked = _LONG_B64_RE.sub("[REDACTED_BASE64]", masked)
    return masked


def redact_data(value: Any) -> Any:
    """Recursively redact sensitive keys and string patterns in dicts/lists/strings."""
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if is_sensitive_key(key_str):
                sanitized[key_str] = REDACTED_VALUE
            else:
                sanitized[key_str] = redact_data(v)
        return sanitized
    if isinstance(value, list):
        return [redact_data(item) for item in value]
    if isinstance(value, tuple):
        return [redact_data(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value
