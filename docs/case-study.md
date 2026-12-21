# Case study: noticing the job that never ran

## Why I built this

I wanted something new to work on, and this project starts with a hard question: how do you notice
something that didn't happen? A failed job leaves an error behind. A job that never started leaves nothing,
so the monitor has to know what to expect and when.

## My role

I directed the build from a written plan. Each piece of work went through its own pull request, and I
decided when to run a review, which problems to fix, and when to merge. I also made passing tests a
requirement for every merge to `main`.

## Problem

Scheduled jobs go wrong in two ways. Some fail loudly, with an error someone can read. Others just stop:
the scheduler is off, the machine was asleep, or the process died before it could log anything. The
second kind is worse, because nothing announces it.

An operator needs three answers quickly: which job needs attention, which scheduled time is affected, and
what happened.

## Approach

Each job is registered with its first scheduled time, its interval, and a grace period. After each run
it sends one report. The monitor compares the reports with the schedule:

- A report arrived: the job is **Healthy** or **Failed**.
- The grace period ended with no report: the job is **Overdue**.
- The first grace period is not over yet: the job is **Pending**.

State is worked out from the clock on every read instead of being stored. No background process has to be
running for a job to become overdue on time.

## Evidence

![The dashboard with one overdue, one failed, one pending, and one healthy job](images/dashboard.png)

The seeded demo starts with one job in each state. **Synthetic reconcile** succeeded yesterday but has
not reported today:

![Synthetic reconcile is overdue: no report was received by the deadline](images/overdue.png)

Running it late clears the problem, and the history keeps the fact that it was late:

![Synthetic reconcile is healthy again, and its newest run is labeled Late report](images/recovered.png)

The rules that matter most have direct tests:

- [Grace period boundaries](../backend/tests/test_status.py): a job becomes overdue at the exact
  deadline, and a missed run stays visible through the next grace period.
- [Safe retries](../backend/tests/test_replay.py): an identical report sent twice, even at the same
  moment, is stored once.
- [Every outcome is reported](../backend/tests/test_reporter.py): dropped connections, errors inside
  the job, and lost local output.

## Tradeoff

The monitor accepts exactly one final report per job and scheduled slot, and a report never changes.

**What that buys.** History is predictable: one slot, one outcome. Retrying is safe, because the monitor
can tell the same report sent twice from two runs competing for one slot. A database constraint settles
that race, so it holds even when both arrive together.

**What it costs.** Rerunning a failed job for the same slot is refused, so the failure stays on record
until the next slot succeeds. A job in progress is invisible.

Tracking several attempts per slot, live progress, or irregular calendars would each need more rules:
which attempt counts, when a silent job is presumed dead, and what "on time" means when intervals vary.

## A bug worth explaining

After one merge, a dashboard test failed even though the same files had just passed. The merge only added a
license, so the test itself was unreliable.

Opening a run through **View logs** should move keyboard focus to the log. The page did that a moment after
the text appeared, and the test sometimes checked in between. In 1,500 page loads, focus was late once.

Once in 1,500 is too rare to prove a fix by rerunning the test. With that step slowed down on
purpose, the old code failed ten times out of ten and the new code passed every time. The
[fix](https://github.com/pobrienDev/automation-run-monitor/pull/8) moves focus in the same step that shows
the page.

## Next steps

I would add alerts first, when a job becomes overdue or fails, because today someone has to be looking at
the dashboard. After that: several attempts per slot, and sign-in so the dashboard can be hosted.
