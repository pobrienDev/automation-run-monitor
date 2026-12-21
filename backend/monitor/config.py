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
        # Looking up a malformed host name fails here instead of after the job.
        url.raw_host.decode("ascii").encode("idna")
    except (httpx.InvalidURL, UnicodeError):
        url = httpx.URL("")
    # httpx would send a user name in place of the write token, and would add
    # request paths after a query.
    if (
        url.scheme not in ("http", "https")
        or not url.host
        or url.userinfo
        or url.query
        or url.fragment
        or (url.port is not None and not 0 < url.port < 65536)
    ):
        raise ConfigError(
            f"MONITOR_API_URL must be a URL such as {DEFAULT_API_URL}, "
            "without a user name, query, or fragment"
        )
    return url
