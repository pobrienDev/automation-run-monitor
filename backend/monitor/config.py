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


def _parse_url(value: str) -> httpx.URL:
    """The URL, or an empty one if its host or port could never be used."""
    try:
        url = httpx.URL(value.strip())
        # A malformed host name fails here instead of on the first request.
        # Decoding it and encoding it catch different mistakes.
        usable = bool(url.host) and bool(url.raw_host.decode("ascii").encode("idna"))
    except (httpx.InvalidURL, UnicodeError):
        return httpx.URL("")
    # httpx would use the default port in place of port 0.
    if url.port is not None and not 0 < url.port < 65536:
        return httpx.URL("")
    return url if usable else httpx.URL("")


def slack_webhook_url() -> httpx.URL:
    """Where alerts go. The URL is a secret, so messages never repeat it."""
    url = _parse_url(os.environ.get("MONITOR_SLACK_WEBHOOK_URL", ""))
    # Plain HTTP is only for this machine, such as the local test receiver.
    local = url.host in ("localhost", "127.0.0.1", "::1")
    if (
        not url.host
        or url.userinfo
        or not (url.scheme == "https" or (url.scheme == "http" and local))
    ):
        raise ConfigError(
            "MONITOR_SLACK_WEBHOOK_URL must be a Slack incoming webhook URL, which "
            "starts with https://hooks.slack.com/services/"
        )
    return url


def api_url() -> httpx.URL:
    url = _parse_url(os.environ.get("MONITOR_API_URL", "").strip() or DEFAULT_API_URL)
    # httpx would send a user name in place of the write token, and would add
    # request paths after a query.
    if (
        url.scheme not in ("http", "https")
        or not url.host
        or url.userinfo
        or url.query
        or url.fragment
    ):
        raise ConfigError(
            f"MONITOR_API_URL must be a URL such as {DEFAULT_API_URL}, "
            "without a user name, query, or fragment"
        )
    return url
