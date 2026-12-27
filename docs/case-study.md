# Case study: noticing the job that never ran

## Why I built this

I wanted something new to work on, and this project starts with a hard question: how do you notice
something that didn't happen? A failed job leaves an error behind. A job that never started leaves nothing,
so the monitor has to know what to expect and when.

## My role

I directed the build from a written plan. After the first commit, every change went through a pull request,
and I decided when to run a review, which problems to fix, and when to merge. All of them passed their tests
before merging, and partway through I had GitHub enforce that.

## Problem

Scheduled jobs go wrong in two ways. Some fail loudly, with an error someone can read. Others just go
silent: the scheduler is off, the machine was asleep, or the process died before it could log anything. The
second kind is worse, because nothing announces it.

An operator needs three answers quickly: which job needs attention, which scheduled time is affected, and
what happened.

## Approach

Each job is registered with its first scheduled time, its interval, and a grace period. After each run
it sends one report. The monitor compares the reports with the schedule:

- A report arrived: the job is **Healthy** or **Failed**.
- The grace period ended with no report: the job is **Overdue**.
- The first run is not due yet, or its grace period is still open: the job is **Pending**.

When a new slot begins, the job keeps its previous state until that slot reports or its grace period ends.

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
- [Reporting through problems](../backend/tests/test_reporter.py): a dropped connection is retried, an
  error inside the job is reported as a failure, and losing local output does not stop the report.

## Tradeoff

The monitor accepts at most one final report per job and scheduled slot, and a report never changes.

**What that buys.** History is predictable: one slot, one outcome. Retrying is safe, because the monitor
can tell the same report sent twice from two runs competing for one slot. A database constraint settles
that race, so only one is stored even when both arrive together.

**What it costs.** If a failed job is rerun for the same slot, the new report is refused. The failure
stays in the history, and the job shows Failed until the next slot reports or is missed. A job in progress
is invisible.

Tracking several attempts per slot, live progress, or irregular calendars would each need more rules:
which attempt counts, when a silent job is presumed dead, and what "on time" means when intervals vary.

## A bug worth explaining

After one merge, a dashboard test failed even though the same files had just passed. The merge only added a
license, so the change was not the cause.

Opening a run through **View logs** should move keyboard focus to the log. The page did that a moment after
the text appeared, and the test sometimes checked in between. In 1,500 simulated page loads, focus was late
once, and it always arrived in the end.

A failure that rare can hide through many reruns, so passing again would prove little. With that step
slowed down on purpose, the old code failed ten times out of ten and the new code passed every time. The
[fix](https://github.com/pobrienDev/automation-run-monitor/pull/8) moves focus in the same step that shows
the run.

## Next steps

Alerts came first, because without them someone had to check the dashboard. A checker run every minute
now sends a Slack message when it first sees a job overdue or failed for a slot. An alert is recorded only
after Slack accepts it, so a failed send is tried again. The cost is that a message can sometimes arrive
twice. Slots missed while the checker itself is stopped are not announced later.

Next: several attempts per slot, and sign-in, which the dashboard needs before it can be hosted.
