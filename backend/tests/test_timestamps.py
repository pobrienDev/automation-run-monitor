import pytest

from monitor.timestamps import MAX_US, format_timestamp, parse_timestamp


@pytest.mark.parametrize(
    ("text", "normalized"),
    [
        ("2026-01-15T10:00:00Z", "2026-01-15T10:00:00Z"),
        ("2026-01-15T05:00:00-05:00", "2026-01-15T10:00:00Z"),
        ("2026-01-15T10:00:00+23:59", "2026-01-14T10:01:00Z"),
        ("2026-01-15T10:00Z", "2026-01-15T10:00:00Z"),
        ("2026-01-15T10:00:00.1Z", "2026-01-15T10:00:00.100000Z"),
        ("9999-12-31T23:59:59.999999Z", "9999-12-31T23:59:59.999999Z"),
    ],
)
def test_normalizes_to_utc_without_losing_microseconds(text, normalized):
    assert format_timestamp(parse_timestamp(text)) == normalized


def test_largest_supported_instant():
    assert parse_timestamp("9999-12-31T23:59:59.999999Z") == MAX_US


@pytest.mark.parametrize(
    "value",
    [
        "2026-01-15T10:00:00",
        "2026-01-15",
        "2026-01-15 10:00:00Z",
        "2026-01-15T10:00:00.1234567Z",
        "2026-01-15T10:00:00+05:99",
        "2026-01-15T10:00:00-05:60",
        "2026-01-15T10:00:00+24:00",
        "2026-02-30T10:00:00Z",
        "1969-12-31T23:59:59Z",
        "9999-12-31T23:59:59-14:00",
        "0001-01-01T00:00:00+14:00",
        1768471200,
        None,
    ],
)
def test_rejects_ambiguous_or_unrepresentable_values(value):
    with pytest.raises(ValueError):
        parse_timestamp(value)
