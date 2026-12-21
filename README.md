# Automation Run Monitor

A dashboard that shows when scheduled Python jobs succeed, fail, or miss their reporting deadline.

Built with Python, FastAPI, SQLite, and React with TypeScript. All demo data is synthetic.

## Status

Work in progress. The backend is complete: migration, job registration, API, reporter, a sample CSV
import, and demo data. Still to come: the dashboard.

## Backend setup

Requires Python 3.12. Run every backend command from `backend/`.

Bash:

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

PowerShell:

```powershell
cd backend
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e '.[dev]'
Copy-Item ..\.env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

After pasting the token into `backend\.env`:

```powershell
Get-Content .env | Where-Object { $_ -match '^\w+=' } | ForEach-Object {
  $name, $value = $_ -split '=', 2
  Set-Item "Env:$name" $value
}
alembic upgrade head
python -m monitor.demo seed
uvicorn monitor.api:create_app --factory --host 127.0.0.1 --port 8000
```

Check it at <http://127.0.0.1:8000/api/v1/health>. The API does not migrate on startup.

| Variable | Usage |
| --- | --- |
| `MONITOR_DB_PATH` | SQLite file shared by the API, migrations, and CLIs. Defaults to `./monitor.db`. |
| `MONITOR_WRITE_TOKEN` | Required by the API and the reporter, which must share the same value. |
| `MONITOR_API_URL` | Where the reporter finds the API. Defaults to `http://127.0.0.1:8000`. |

## Demo walkthrough

The seed adds four daily jobs, one in each state:

| Job | State | Why |
| --- | --- | --- |
| `synthetic-import` | Healthy | Its latest run succeeded. |
| `synthetic-validation` | Failed | Its latest run found a duplicate ID. |
| `synthetic-reconcile` | Overdue | Yesterday's run succeeded, but today's never reported. |
| `synthetic-upcoming` | Pending | Its first run is tomorrow. |

In a second terminal, from `backend/` with the virtual environment active and the environment loaded,
look at the overdue job, run it late, and look again:

```bash
curl http://127.0.0.1:8000/api/v1/jobs/synthetic-reconcile
python -m monitor.synthetic_import --job-key synthetic-reconcile \
  --scheduled-for current \
  --csv ../fixtures/enrollment-good.csv
curl http://127.0.0.1:8000/api/v1/jobs/synthetic-reconcile
curl http://127.0.0.1:8000/api/v1/jobs/synthetic-reconcile/runs
```

The job changes to `healthy`, and its newest run is marked `reported_late`.

Do the walkthrough within 23 hours of seeding, before the next daily slot begins. To start over, stop
the API, point `MONITOR_DB_PATH` at a new file, and run the migration and seed again. The seed refuses
a database that already has jobs.

## Register a job

From `backend/` with the virtual environment active and the environment loaded:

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

`--scheduled-for` names the slot the run is for. `current` asks the API for the latest slot that has
begun. For a delayed run that belongs to an earlier slot, pass that slot's time instead, such as
`2026-01-15T10:00:00Z`. Either way the slot is fixed before the work starts.

| Exit code | Meaning |
| --- | --- |
| 0 | The job succeeded and the monitor has the report. |
| 1 | The job failed and the monitor has the report. |
| 2 | The job did not run, or it ran but the monitor did not confirm the report. The error says which. |

A job does not run if its options or settings are invalid, or if `current` cannot be resolved because
the API is unreachable or no slot has begun.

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

Running a job again after its slot has a report creates a new run, which the API refuses with a 409,
even if the first run failed. The recorded failure stays, and the next slot can succeed. Sending the
same report again is different: that is a retry, and it is always accepted.

## Submit a report directly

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

One terminal report is accepted per job and schedule slot. Sending the identical report again returns
the original with a 200, so a client can safely retry when a response is lost. Changing any field, or
reporting the same slot under another run ID, returns a 409.

## API

| Route | Returns |
| --- | --- |
| `POST /api/v1/runs` | Stores one report. The only route that needs the write token. |
| `GET /api/v1/runs/{run_id}` | One run, with its error message and log excerpt. |
| `GET /api/v1/jobs` | Every job with its current state. |
| `GET /api/v1/jobs/{job_key}` | One job with its current state. |
| `GET /api/v1/jobs/{job_key}/runs` | A job's runs, newest slot first. Takes `limit` (1-100, default 20) and `offset`. |
| `GET /api/v1/health` | 200 when the database is ready, otherwise 503. |

Interactive documentation is at <http://127.0.0.1:8000/docs> while the API is running.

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
missed the run, the job may have crashed, or the report may have been lost.

The tests for these rules are in [test_status.py](backend/tests/test_status.py), and those for safe
retries are in [test_replay.py](backend/tests/test_replay.py).

## Tests

From `backend/` with the virtual environment active:

```bash
python -m pytest
```

## Design decisions

- **Times are integer microseconds.** Timestamps are stored as UTC epoch microseconds and converted
  with integer arithmetic, so no value is rounded through a float. More than six fractional digits
  is rejected instead of silently truncated.
- **Validation errors omit the rejected input.** The API keeps FastAPI's `detail` list but returns
  only `type`, `loc`, and `msg`, so report contents are not echoed back.
- **State is calculated, not stored.** Each read samples the clock once and applies the rules in
  `backend/monitor/status.py`, so a job becomes overdue on time without a background process.
- **Each read uses one database snapshot.** A report that arrives partway through a read cannot make
  the response contradict itself.
- **Retries skip the clock checks.** An existing run ID is resolved before any check against the
  current time, so a retry gets the same answer however late it arrives.
- **A missing input file is a failed job.** The importer reports it, so it shows as Failed with a
  reason. A run stops before it starts only when its command, settings, or slot cannot be resolved.
- **Reports leave out sensitive detail.** Messages name a CSV line, never its contents or the file's
  path. The traceback of an unexpected error is printed locally and not sent.
- **The reporter ignores proxy settings.** The API is local, and a proxy would see the write token.
- **Constraints live in the migration.** The database enforces identity, ranges, and enum values
  even if a writer bypasses the API.
- **Direct dependencies are pinned.** `backend/pyproject.toml` records the exact versions tested.

## Limits

This is a local demo. Reads are unauthenticated, so keep the API on a loopback address.
