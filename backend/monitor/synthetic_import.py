"""Validates a synthetic enrollment CSV and reports the outcome.

python -m monitor.synthetic_import --job-key KEY --scheduled-for current --csv FILE
"""

import argparse
import csv
import sys
from collections.abc import Iterator
from typing import Literal

from pydantic import TypeAdapter, ValidationError

from monitor.reporter import JobFailure, JobLog, JobResult, run_job
from monitor.schemas import JobKey
from monitor.timestamps import parse_timestamp

HEADER = ["learner_id", "program_code", "active"]


def import_enrollments(path: str, log: JobLog) -> JobResult:
    """Accept every row or fail the whole import. Nothing is written."""
    try:
        # utf-8-sig also accepts the byte order mark that Excel adds.
        with open(path, encoding="utf-8-sig", newline="") as source:
            count = _count_valid_rows(_records(source), log)
    except UnicodeDecodeError:
        raise JobFailure("CSV is not valid UTF-8") from None
    except OSError as error:
        raise JobFailure(f"CSV could not be read ({type(error).__name__})") from None
    rows = "row" if count == 1 else "rows"
    log.write(f"Accepted {count} {rows}")
    return JobResult(
        summary=f"Accepted {count} synthetic enrollment {rows}",
        records_processed=count,
    )


def _records(source: Iterator[str]) -> Iterator[tuple[int, list[str]]]:
    """Yield each record with the line it starts on."""
    reader = csv.reader(source, strict=True)
    while True:
        line = reader.line_num + 1
        try:
            yield line, next(reader)
        except StopIteration:
            return
        except csv.Error:
            raise JobFailure(f"Malformed CSV on line {line}") from None


def _count_valid_rows(records: Iterator[tuple[int, list[str]]], log: JobLog) -> int:
    _, header = next(records, (1, None))
    if header is None:
        raise JobFailure("CSV is empty")
    if header != HEADER:
        raise JobFailure(f"CSV header must be exactly {','.join(HEADER)}")
    log.write("Loaded CSV source")

    seen = set()
    for line, row in records:
        if len(row) != len(HEADER):
            raise JobFailure(f"Expected {len(HEADER)} columns on CSV line {line}")
        learner_id, program_code, active = (value.strip() for value in row)
        if not learner_id:
            raise JobFailure(f"Blank learner_id on CSV line {line}")
        if learner_id in seen:
            raise JobFailure(f"Duplicate learner_id on CSV line {line}")
        if not program_code:
            raise JobFailure(f"Blank program_code on CSV line {line}")
        if active.lower() not in ("true", "false"):
            raise JobFailure(f"active must be true or false on CSV line {line}")
        seen.add(learner_id)
    if not seen:
        raise JobFailure("CSV has no data rows")
    return len(seen)


def _job_key(value: str) -> str:
    try:
        return TypeAdapter(JobKey).validate_python(value)
    except ValidationError:
        raise argparse.ArgumentTypeError(
            "must start with a lowercase letter and contain only lowercase letters, "
            "digits, and hyphens, up to 64 characters"
        ) from None


def _slot(value: str) -> int | Literal["current"]:
    if value == "current":
        return "current"
    try:
        return parse_timestamp(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"must be 'current', or {error}") from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m monitor.synthetic_import")
    parser.add_argument("--job-key", required=True, type=_job_key)
    parser.add_argument(
        "--scheduled-for",
        required=True,
        type=_slot,
        help="'current', or the slot as ISO 8601 with an offset",
    )
    parser.add_argument("--csv", required=True, help="path to the enrollment CSV")
    options = parser.parse_args(argv)
    return run_job(
        job_key=options.job_key,
        scheduled_for=options.scheduled_for,
        label="Import",
        work=lambda log: import_enrollments(options.csv, log),
    )


if __name__ == "__main__":
    sys.exit(main())
