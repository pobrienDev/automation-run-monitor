"""Conversions between ISO 8601 text and integer UTC epoch microseconds."""

import re
from datetime import UTC, datetime, timedelta

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MICROSECOND = timedelta(microseconds=1)
MICROS_PER_SECOND = 1_000_000
MAX_US = (datetime.max.replace(tzinfo=UTC) - EPOCH) // MICROSECOND

# datetime.fromisoformat alone would accept any separator and silently drop
# digits beyond microseconds. It also accepts offset minutes above 59.
_ISO_8601 = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?"
    r"(Z|[+-]([01]\d|2[0-3]):[0-5]\d)",
    re.ASCII,
)


def now_us() -> int:
    return (datetime.now(UTC) - EPOCH) // MICROSECOND


def parse_timestamp(value: object) -> int:
    if not isinstance(value, str) or not _ISO_8601.fullmatch(value):
        raise ValueError(
            "must be an ISO 8601 timestamp with an explicit offset, "
            "such as 2026-01-15T10:00:00Z"
        )
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("is not a valid date and time") from None
    # Integer division of timedeltas is exact, unlike datetime.timestamp().
    us = (parsed - EPOCH) // MICROSECOND
    if not 0 <= us <= MAX_US:
        raise ValueError("must fall between 1970 and 9999 in UTC")
    return us


def format_timestamp(us: int) -> str:
    text = (EPOCH + timedelta(microseconds=us)).isoformat()
    return text.removesuffix("+00:00") + "Z"
