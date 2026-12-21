"""Pure schedule arithmetic and status rules.

Every instant and duration here is an integer number of microseconds.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

State = Literal["pending", "healthy", "failed", "overdue"]


class Report(Protocol):
    run_id: str
    status: str


@dataclass(frozen=True)
class Schedule:
    first_us: int
    interval_us: int
    grace_us: int


@dataclass(frozen=True)
class Evaluation:
    state: State
    slot_us: int
    deadline_us: int
    next_slot_us: int
    run_id: str | None


def slot_at_or_before(first_us: int, interval_us: int, t_us: int) -> int | None:
    """The latest slot that has begun by t, or None before the first slot."""
    if t_us < first_us:
        return None
    return first_us + (t_us - first_us) // interval_us * interval_us


def evaluate(
    schedule: Schedule, now_us: int, find_report: Callable[[int], Report | None]
) -> Evaluation:
    """Choose the slot that represents a job at now, and its state.

    find_report returns the report for a slot, counting only reports received
    by now.
    """
    first, interval, grace = schedule.first_us, schedule.interval_us, schedule.grace_us
    current = slot_at_or_before(first, interval, now_us)
    if current is None:
        return Evaluation("pending", first, first + grace, first, None)

    slot, report = current, find_report(current)
    if report is None:
        # Until the current slot reports or reaches its deadline, the latest
        # slot whose deadline has passed still represents the job.
        due = slot_at_or_before(first, interval, now_us - grace)
        if due is not None and due != current:
            slot, report = due, find_report(due)

    state: State
    if report is not None:
        state = "healthy" if report.status == "success" else "failed"
    elif now_us >= slot + grace:
        state = "overdue"
    else:
        state = "pending"
    return Evaluation(
        state=state,
        slot_us=slot,
        deadline_us=slot + grace,
        next_slot_us=current + interval,
        run_id=report.run_id if report is not None else None,
    )
