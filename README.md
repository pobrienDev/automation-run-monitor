# Automation Run Monitor

A dashboard that shows when scheduled Python jobs succeed, fail, or miss their reporting deadline.

Built with Python, FastAPI, SQLite, and React with TypeScript. All demo data is synthetic.

## Status

Work in progress. Working today: the database migration, the job registration CLI, and the full API.
It accepts run reports, works out each job's status, and serves run history.

Still to come: the CSV importer and reporter, the demo seed, and the dashboard.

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
create the database, and start the API:

```bash
set -a
source .env
set +a
alembic upgrade head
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
uvicorn monitor.api:create_app --factory --host 127.0.0.1 --port 8000
```

Check it at <http://127.0.0.1:8000/api/v1/health>. The API does not migrate on startup.

| Variable | Usage |
| --- | --- |
| `MONITOR_DB_PATH` | SQLite file shared by the API, migrations, and CLIs. Defaults to `./monitor.db`. |
| `MONITOR_WRITE_TOKEN` | Required. The bearer token for submitting reports. |
| `MONITOR_API_URL` | Base URL for the reporter, which is not built yet. |

## Register a job

In a second terminal, from `backend/` with the environment loaded:

```bash
python -m monitor.jobs register --job-key hourly-import \
  --name "Hourly import" --description "Validate a synthetic CSV" \
  --anchor-at 2026-01-15T00:00:00Z \
  --interval-seconds 3600 --grace-seconds 300
```

The schedule is a sequence of fixed UTC intervals starting at the anchor. A definition cannot be
changed after registration, so use a new key for a different schedule.

## Submit and read a report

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
- **Constraints live in the migration.** The database enforces identity, ranges, and enum values
  even if a writer bypasses the API.
- **Direct dependencies are pinned.** `backend/pyproject.toml` records the exact versions tested.

## Limits

This is a local demo. Reads are unauthenticated, so keep the API on a loopback address.
