"""Schedule rules for an hourly job anchored at 09:00 with five minutes of grace."""

from dataclasses import dataclass

import pytest

from monitor.status import Evaluation, Schedule, evaluate, slot_at_or_before
from monitor.timestamps import parse_timestamp

SECOND = 1_000_000
HOUR = 3600 * SECOND


def at(time: str) -> int:
    return parse_timestamp(f"2026-01-15T{time}Z")


HOURLY = Schedule(at("09:00"), HOUR, 300 * SECOND)
NO_GRACE = Schedule(at("09:00"), HOUR, 0)


@dataclass
class FakeReport:
    status: str
    run_id: str


def check(now: str, reports: dict[str, str] | None = None, schedule=HOURLY) -> Evaluation:
    """Evaluate at now, given {slot: status}. A report's run ID is its slot."""
    by_slot = {
        at(slot): FakeReport(status, slot) for slot, status in (reports or {}).items()
    }
    return evaluate(schedule, at(now), by_slot.get)


@pytest.mark.parametrize(
    ("t", "slot"),
    [
        ("08:59:59.999999", None),
        ("09:00", "09:00"),
        ("09:59:59.999999", "09:00"),
        ("10:00", "10:00"),
        ("23:30", "23:00"),
    ],
)
def test_slot_at_or_before(t, slot):
    expected = at(slot) if slot else None
    assert slot_at_or_before(HOURLY.first_us, HOUR, at(t)) == expected


@pytest.mark.parametrize(
    ("now", "state", "slot", "next_slot"),
    [
        # A future anchor is its own next slot.
        ("08:00", "pending", "09:00", "09:00"),
        ("08:59:59.999999", "pending", "09:00", "09:00"),
        # The first grace window is open.
        ("09:00", "pending", "09:00", "10:00"),
        ("09:04:59.999999", "pending", "09:00", "10:00"),
        # An absent report is overdue at the exact deadline.
        ("09:05", "overdue", "09:00", "10:00"),
        ("09:59:59.999999", "overdue", "09:00", "10:00"),
        # The previous slot stays visible through the next grace window.
        ("10:00", "overdue", "09:00", "11:00"),
        ("10:04:59.999999", "overdue", "09:00", "11:00"),
        ("10:05", "overdue", "10:00", "11:00"),
    ],
)
def test_without_reports(now, state, slot, next_slot):
    grace = HOURLY.grace_us
    assert check(now) == Evaluation(
        state, at(slot), at(slot) + grace, at(next_slot), None
    )


@pytest.mark.parametrize(
    ("now", "state", "slot"),
    [
        ("08:59:59.999999", "pending", "09:00"),
        ("09:00", "overdue", "09:00"),
        ("10:00", "overdue", "10:00"),
    ],
)
def test_grace_zero_is_overdue_as_soon_as_the_slot_begins(now, state, slot):
    result = check(now, schedule=NO_GRACE)
    assert (result.state, result.slot_us) == (state, at(slot))


@pytest.mark.parametrize(("status", "state"), [("success", "healthy"), ("failure", "failed")])
@pytest.mark.parametrize("previous", [{}, {"09:00": "success"}, {"09:00": "failure"}])
def test_current_report_replaces_the_previous_state(status, state, previous):
    result = check("10:02", previous | {"10:00": status})
    assert (result.state, result.slot_us, result.run_id) == (state, at("10:00"), "10:00")


@pytest.mark.parametrize(("status", "state"), [("success", "healthy"), ("failure", "failed")])
def test_previous_state_holds_until_the_next_deadline(status, state):
    reports = {"09:00": status}
    during_grace = check("10:04:59.999999", reports)
    assert (during_grace.state, during_grace.run_id) == (state, "09:00")
    at_deadline = check("10:05", reports)
    assert (at_deadline.state, at_deadline.slot_us, at_deadline.run_id) == (
        "overdue",
        at("10:00"),
        None,
    )


def test_late_success_clears_overdue():
    assert check("10:06").state == "overdue"
    result = check("10:06", {"10:00": "success"})
    assert (result.state, result.slot_us) == ("healthy", at("10:00"))


def test_older_report_cannot_replace_a_newer_slot():
    assert check("10:30", {"09:00": "success"}).state == "overdue"
    reports = {"09:00": "success", "10:00": "failure"}
    assert check("10:30", reports).state == "failed"


def test_missed_slots_do_not_accumulate():
    result = check("15:30", {"09:00": "success"})
    assert (result.state, result.slot_us) == ("overdue", at("15:00"))
