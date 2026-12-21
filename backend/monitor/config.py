"""Environment settings shared by the API and the reporter."""

import os

import httpx

DEFAULT_API_URL = "http://127.0.0.1:8000"


class ConfigError(RuntimeError):
    """A missing or invalid setting. Messages never repeat the value."""


def write_token(value: str | None = None) -> str:
    # HTTP drops whitespace around header values, so it can never match there.
    token = (value or os.environ.get("MONITOR_WRITE_TOKEN", "")).strip()
    if not token:
        raise ConfigError(
            "MONITOR_WRITE_TOKEN is not set. Generate one with: "
            'python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )
    if not (token.isascii() and token.isprintable()):
        raise ConfigError("MONITOR_WRITE_TOKEN must contain only printable ASCII")
    return token


def api_url() -> httpx.URL:
    try:
        url = httpx.URL(os.environ.get("MONITOR_API_URL", "").strip() or DEFAULT_API_URL)
    except httpx.InvalidURL:
        url = httpx.URL("")
    if url.scheme not in ("http", "https") or not url.host:
        raise ConfigError(f"MONITOR_API_URL must be a URL such as {DEFAULT_API_URL}")
    return url
