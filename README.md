# Automation Run Monitor

A dashboard that shows when scheduled Python jobs succeed, fail, or miss their reporting deadline.

![Demo: the dashboard shows an overdue job, the job is run late from a terminal, and it turns healthy with a late report label](docs/images/demo.gif)

A job that fails can say so. A job that never starts, is killed partway, or loses its connection says
nothing. This monitor knows when each job should have reported, so silence shows up as **Overdue**.

Built with Python, FastAPI, SQLite, and React with TypeScript. It runs locally, except for optional Slack
alerts, and all demo data is synthetic. The [case study](docs/case-study.md) covers the problem and the
main tradeoff.

## How it works

```mermaid
flowchart LR
  scheduler["Scheduler, such as cron"] -->|starts| job["Python job + reporter"]
  job -->|"one report per run"| api["FastAPI"]
  api <--> db[("SQLite")]
  dashboard["React dashboard"] -->|"reads every 30 seconds"| api
  scheduler -->|"every minute"| alerts["Alert checker"]
  alerts <--> db
  alerts -->|"overdue or failed"| slack["Slack"]
```

| Part | Responsibility |
| --- | --- |
| Scheduler | Starts jobs and the alert checker. The monitor never starts jobs. |
| Reporter | Determines the slot, runs the job once, and delivers one report, retrying safely. |
| API | Checks and stores reports, and works out each job's state from the clock whenever it is asked. |
| SQLite | Holds job definitions, reports, and a record of sent alerts. Alembic migrations create the tables and their constraints. |
| Dashboard | Shows states, history, and logs. It only reads. |
| Alert checker | Sends a Slack message when it first sees a job overdue or failed for a slot. |

## Backend setup

Requires Python 3.12. The commands here are for Bash or zsh, on macOS or Linux. Start with a checkout:

```bash
git clone https://github.com/pobrienDev/automation-run-monitor.git
cd automation-run-monitor
```

Run every other backend command from `backend/`:

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
cp ../.env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Paste the generated token after `MONITOR_WRITE_TOKEN=` in `backend/.env`, then load the environment,
create the database, add the demo data, and start the API:

```bash
set -a
source .env
set +a
alembic upgrade head
python -m monitor.demo seed
uvicorn monitor.api:create_app --factory --host 127.0.0.1 --port 8000
```

Check it at <http://127.0.0.1:8000/api/v1/health>. The API does not migrate on startup.

The API keeps that terminal busy. To run a backend command in a new one, go to `backend/` and load the
environment again first:

```bash
source .venv/bin/activate
set -a
source .env
set +a
```

| Variable | Usage |
| --- | --- |
| `MONITOR_DB_PATH` | SQLite file used by the API, the migrations, and the `monitor.jobs`, `monitor.demo`, and `monitor.alerts` commands. Defaults to `./monitor.db`. |
| `MONITOR_WRITE_TOKEN` | Required by the API and the reporter, which must share the same value. |
| `MONITOR_API_URL` | Where the reporter finds the API. Defaults to `http://127.0.0.1:8000`. |
| `MONITOR_SLACK_WEBHOOK_URL` | Where alerts go. Needed only by the alert checker. Keep it secret. |

## Dashboard setup

Requires Node.js 24.15 or later in the 24 line. With the API running, in a second terminal from the
repository root:

```bash
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

Open <http://127.0.0.1:5173>. The development server passes `/api` requests to
`http://127.0.0.1:8000`, so the API must be on that port.

| Page | Shows |
| --- | --- |
| `/` | A count and filter for each state, and every job with overdue and failed ones first. |
| `/jobs/{job_key}` | Why the job is in its state, its schedule, and its run history. |
| `/runs/{run_id}` | One run's outcome, times, error message, and log excerpt. |

The jobs and job pages refresh every 30 seconds. A run page does not, because a stored run never changes.
If a refresh fails, the last data stays on screen with a message saying so. The **Updated** time is for
the job or job list, so run history that failed to refresh can be older than it. The filter and history
page are kept in the address, so they survive a reload.

## Demo walkthrough

The seed adds four daily jobs, one in each state:

| Job | State | Why |
| --- | --- | --- |
| `synthetic-import` | Healthy | Its latest run succeeded. |
| `synthetic-validation` | Failed | Its latest run found a duplicate ID. |
| `synthetic-reconcile` | Overdue | Yesterday's run succeeded, but today's never reported. |
| `synthetic-upcoming` | Pending | Its first run is tomorrow. |

1. Open the dashboard. Overdue and failed jobs are listed first.
2. Open **Synthetic validation**, then **View logs**, to see why it failed.
3. Open **Synthetic reconcile**. It shows its last success and that no report arrived by the deadline.
4. Run that job late. In another terminal, from `backend/` with the
   [environment loaded](#backend-setup):

```bash
python -m monitor.synthetic_import --job-key synthetic-reconcile \
  --scheduled-for current \
  --csv ../fixtures/enrollment-good.csv
```

Choose **Refresh**. The job is now Healthy, and its newest run is labeled **Late report**.

Do the walkthrough within 23 hours of seeding, before the next daily slot begins. To start over, stop the
API, set `MONITOR_DB_PATH` in `.env` to a new file, load `.env` again, run the migration and seed, and
start the API. The seed refuses a database that already has jobs.

## Register a job

From `backend/` with the [environment loaded](#backend-setup):

```bash
python -m monitor.jobs register --job-key hourly-import \
  --name "Hourly import" --description "Validate a synthetic CSV" \
  --anchor-at 2026-01-15T00:00:00Z \
  --interval-seconds 3600 --grace-seconds 300
```

The schedule is a sequence of fixed UTC intervals starting at the anchor. A definition cannot be
changed after registration, so use a new key for a different schedule.

## Run and report a job

`monitor.synthetic_import` is a small example of a real job. It checks a CSV of made-up enrollments,
accepts all of it or none of it, and reports the outcome:

```bash
python -m monitor.synthetic_import --job-key hourly-import \
  --scheduled-for current \
  --csv ../fixtures/enrollment-good.csv
```

`--scheduled-for` names the slot the run is for. `current` means the latest slot that has begun, by the
API's clock. For a delayed run that belongs to an earlier slot, pass that slot's time instead, such as
`2026-01-15T10:00:00Z`. Either way the slot is fixed before the work starts.

| Exit code | Meaning |
| --- | --- |
| 0 | The job succeeded and the monitor has the report. |
| 1 | The job failed and the monitor has the report. |
| 2 | The job did not run, or it ran but the monitor did not confirm the report. The error says which. |

A job does not run if an option or setting is invalid, if its slot has not begun, or if `current` cannot
be resolved, for example because the API is unreachable or the job is not registered. Only the API knows
each job's schedule, so a slot you pass yourself can still be refused after the job has run.

If the connection drops or the API is busy, the reporter sends the same report up to three times. That
is safe because the API stores an identical report only once.

To report another job, pass a function to `run_job` in
[reporter.py](backend/monitor/reporter.py). `synthetic_import.py` shows how.

### Schedule it

The monitor does not start jobs. For the hourly example, have a scheduler run the import at minute 0 of
every UTC hour, from `backend/`, with the virtual environment's Python and the settings from `.env`.
With cron:

```cron
0 * * * * cd /path/to/automation-run-monitor/backend && set -a && . ./.env && set +a && .venv/bin/python -m monitor.synthetic_import --job-key hourly-import --scheduled-for current --csv ../fixtures/enrollment-good.csv
```

Cron uses the machine's time zone. If yours is offset from UTC by a part of an hour, adjust the minute.
Before relying on the schedule, run the same command by hand with the API running and check that it
exits with 0. If this hour's slot already has a report, the API refuses another and the command exits
with 2, so wait for the next hour or register a separate job to test with.

### One report per slot

Running a job again after its slot has a report creates a new run, which the API refuses with a 409, even
if the first run failed. The job itself does run again; only its report is refused. The recorded failure
stays, and the next slot can succeed. Sending a report that is already stored is different: that is a
retry, and the API returns the original instead of refusing it.

## Alerts

`python -m monitor.alerts check` sends a Slack message for each Overdue or Failed job it has not announced
yet, then exits. Run it every minute from the same scheduler as the jobs. It works out each job's state
the way the dashboard does.

Alerts are recorded per job, slot, and state, so each is normally sent once. An overdue job that then
reports a failure gets a second alert, if that slot still represents the job. A late success sends nothing.

An alert is recorded only after Slack accepts it, so the next check retries a failed send. A message can
therefore arrive twice, if Slack's answer or the record is lost. If a check is still running when the next
one starts, the new one does nothing.

Each alert sends the job's name and key, its slot, and either the deadline or the failed run's summary to
Slack.

| Exit code | Meaning |
| --- | --- |
| 0 | Every new alert was sent, there were none, or another check was still running. |
| 1 | At least one alert could not be sent or recorded. If the job is still in that state, the next check sends it again. |
| 2 | Nothing was checked: the webhook URL or the database is not usable. The error says which. |

A database created before alerts existed needs `alembic upgrade head` first.

### Try it on this machine

`python -m monitor.alerts listen` stands in for Slack and prints each message. In a terminal with the
[environment loaded](#backend-setup), start it:

```bash
python -m monitor.alerts listen
```

In another, also with the environment loaded, point the checker at it and check. With freshly seeded demo
data, it announces the overdue and failed jobs, and a second check sends nothing:

```bash
export MONITOR_SLACK_WEBHOOK_URL=http://127.0.0.1:8199/
python -m monitor.alerts check
```

### Send them to Slack

At <https://api.slack.com/apps>, create an app for your workspace, turn on **Incoming Webhooks**, and add a
webhook for the channel that should get alerts. Put its URL after `MONITOR_SLACK_WEBHOOK_URL=` in
`backend/.env`. Anyone with the URL can post to that channel, so keep it out of version control.

With cron, add this line next to the job's:

```cron
* * * * * cd /path/to/automation-run-monitor/backend && set -a && . ./.env && set +a && .venv/bin/python -m monitor.alerts check
```

## Submit a report directly

This uses the `hourly-import` job registered above, in a terminal with the
[environment loaded](#backend-setup):

```bash
curl -i http://127.0.0.1:8000/api/v1/runs \
  -H "Authorization: Bearer $MONITOR_WRITE_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "run_id": "85fa8156-af15-4517-b4f0-1a384453a24a",
    "job_key": "hourly-import",
    "scheduled_for": "2026-01-15T10:00:00Z",
    "started_at": "2026-01-15T10:00:01Z",
    "finished_at": "2026-01-15T10:00:04Z",
    "status": "success",
    "summary": "Accepted 12 synthetic enrollment rows",
    "records_processed": 12
  }'
curl http://127.0.0.1:8000/api/v1/runs/85fa8156-af15-4517-b4f0-1a384453a24a
```

One final report is accepted per job and schedule slot. Sending the identical report again returns the
original with a 200, so a client can safely retry when a response is lost. A valid report that reuses a run
ID with different contents, or reports a taken slot under another run ID, gets a 409.

## API

| Route | What it does |
| --- | --- |
| `POST /api/v1/runs` | Stores one report and returns it. The only route that needs the write token. |
| `GET /api/v1/runs/{run_id}` | Returns one run, with its error message and log excerpt. |
| `GET /api/v1/jobs` | Returns every job with its current state. |
| `GET /api/v1/jobs/{job_key}` | Returns one job with its current state. |
| `GET /api/v1/jobs/{job_key}/runs` | Returns a job's runs, newest slot first. Takes `limit` (1-100, default 20) and `offset`. |
| `GET /api/v1/health` | Returns 200 when the database is ready, otherwise 503. |

Interactive documentation is at <http://127.0.0.1:8000/docs> while the API is running. That page
loads its scripts from the internet.

## State rules

A job's state comes from one slot, its *evaluated slot*:

- **Healthy** or **Failed**: the slot has a report with that outcome.
- **Overdue**: the slot reached its deadline (its start plus the grace period) without a report.
- **Pending**: the first slot has not begun, or its grace period is still open.

The evaluated slot is the current one as soon as it reports or reaches its deadline. Until then, the
previous slot still represents the job, so a missed run stays visible through the next grace period.

For an hourly job anchored at 09:00 with five minutes of grace and no reports:

| Time | Evaluated slot | State |
| --- | --- | --- |
| 09:04 | 09:00 | Pending |
| 09:05 | 09:00 | Overdue |
| 10:02 | 09:00 | Overdue, or the 10:00 result if it has already reported |
| 10:05 | 10:00 | Overdue |

A late report still counts: a success for the 10:00 slot received at 10:06 makes the job Healthy, and
the run is marked `reported_late`. Overdue only means that no report arrived. The scheduler may have
missed the run, the job may have been killed, or the report may have been lost.

The tests for these rules are in [test_status.py](backend/tests/test_status.py), with the late label in
[test_api.py](backend/tests/test_api.py). Those for safe retries are in
[test_replay.py](backend/tests/test_replay.py).

## Tests

From `backend/` with the virtual environment active:

```bash
python -m pytest
```

From `frontend/`, run the tests, then check the types and build:

```bash
npm test
npm run build
```

## Design decisions

- **Times are integer microseconds.** Timestamps are stored as UTC epoch microseconds and converted
  with integer arithmetic, so no value is rounded through a float. Timestamps with   more than six
  fractional digits are rejected instead of silently truncated.
- **Validation errors omit the rejected values.** The API keeps FastAPI's `detail` list but returns
  only `type`, `loc`, and `msg`, without the `input` field that would repeat report contents.
- **State is calculated, not stored.** Each read of a job's state samples the clock once and applies the
  rules in   `backend/monitor/status.py`, so a job becomes overdue on time without a background process.
- **Each read uses one database snapshot.** A report that arrives partway through a read cannot make
  the response contradict itself.
- **Retries skip the clock checks.** An existing run ID is resolved before any check against the
  current time, so a retry gets the same answer however late it arrives.
- **A missing input file is a failed job.** The importer reports it, so it shows as Failed with a
  reason. Only a problem with the command, settings, or slot stops a run before it starts.
- **The example's reports leave out sensitive detail.** The importer's messages can name a CSV line, but
  not its contents or the file's path. The traceback of an unexpected error is printed locally and not
  sent. A job you write must keep its own messages safe, because they are sent as written.
- **The reporter ignores proxy settings.** The API is local, and a proxy would see the write token.
- **An old answer never replaces a newer one.** Changing pages or refreshing abandons the request before
  it, and a response for one page of history cannot appear on another.
- **Opening a dashboard page acts like a page load.** It starts at the top with keyboard focus on the new
  content, although the browser never reloads. **View logs** goes to the log instead.
- **Color is never the only signal.** Every state has its name and its own icon.
- **Constraints live in the migrations.** The database enforces unique run IDs, one report per   slot,
  number ranges, and allowed statuses even if a writer bypasses the API.
- **Alerts come from a separate command.** Run every minute, it finds new problems, so the
  API stays free of background work, and a stopped checker does not affect reports.
- **Direct dependencies are pinned.** `backend/pyproject.toml` and `frontend/package.json` record the
  exact versions tested.

### Why these dependencies

| Choice | Reason |
| --- | --- |
| SQLite | One local file, no server to install, and constraints that settle races between reports. |
| FastAPI and Pydantic | One set of typed rules validates requests, job definitions, and seeded data. |
| SQLAlchemy and Alembic | Versioned migrations create the tables, and each upgrade runs in one transaction. |
| HTTPX | Clear timeouts and error types, which the retry rules depend on. |
| React Router | Every job and run has an address that survives a reload. |
| No data-fetching library | The refresh rules fit in one small hook, `frontend/src/useResource.ts`. |

## Limits

- **Local only.** Reads are not authenticated, so keep the API and dashboard on loopback addresses.
  Hosting them elsewhere would need viewer sign-in and encrypted connections.
- **One report per slot.** A second report for the same slot is refused, so a failure stays in the history.
- **Fixed UTC intervals.** There are no cron expressions, calendars, or local time zones.
- **Finished runs only.** A job in progress looks the same as one that has not started.
- **Slack only, problems only.** Alerts go to one Slack webhook, and nothing is sent when a job
  recovers. Nothing reports a stopped alert checker, and slots missed while it was stopped are not
  announced later.

## License

[MIT](LICENSE)
