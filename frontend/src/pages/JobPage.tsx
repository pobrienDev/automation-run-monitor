import { useCallback, useEffect, useRef } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import {
  getJob,
  getRun,
  getRuns,
  NotFoundError,
  type JobSummary,
  type RunPage as RunHistory,
} from "../api";
import {
  Cell,
  Field,
  LateLabel,
  Loaded,
  RefreshBar,
  RetryButton,
  RunResult,
  StateBadge,
  Table,
  Time,
} from "../components";
import { formatDuration, formatSeconds } from "../format";
import { REFRESH_MS, useResource } from "../useResource";

const PAGE_SIZE = 20;

export function JobPage() {
  const { jobKey = "" } = useParams();
  const [params] = useSearchParams();
  const offset = parseOffset(params.get("offset"));

  const job = useResource(
    useCallback((signal: AbortSignal) => getJob(jobKey, signal), [jobKey]),
    REFRESH_MS,
  );
  const runs = useResource(
    useCallback(
      (signal: AbortSignal) => getRuns(jobKey, PAGE_SIZE, offset, signal),
      [jobKey, offset],
    ),
    REFRESH_MS,
  );
  // The page link that was just used is gone, so keyboard focus needs a home.
  const heading = useRef<HTMLHeadingElement>(null);
  const shownOffset = useRef(offset);
  useEffect(() => {
    if (shownOffset.current !== offset) heading.current?.focus();
    shownOffset.current = offset;
  }, [offset]);

  const refresh = () => {
    job.refresh();
    runs.refresh();
  };

  return (
    <>
      <title>{`${job.data?.job.name ?? "Job"} · Automation Run Monitor`}</title>
      <nav aria-label="Breadcrumb">
        <Link to="/">All jobs</Link>
      </nav>
      <Loaded resource={job} name="this job">
        {(data) => (
          <>
            <div className="heading">
              <h1>{data.job.name}</h1>
              <RefreshBar
                asOf={data.as_of}
                loading={job.loading || runs.loading}
                onRefresh={refresh}
              />
            </div>
            <JobDetails job={data.job} asOf={data.as_of} />
          </>
        )}
      </Loaded>
      {!(job.error instanceof NotFoundError) && (
        <section aria-labelledby="history">
          <h2 id="history" ref={heading} tabIndex={-1}>
            Run history
          </h2>
          <Loaded resource={runs} name="the run history">
            {(history) => <History history={history} />}
          </Loaded>
        </section>
      )}
    </>
  );
}

function parseOffset(value: string | null): number {
  const offset = Number(value);
  return Number.isSafeInteger(offset) && offset > 0 ? offset : 0;
}

function JobDetails({ job, asOf }: { job: JobSummary; asOf: string }) {
  return (
    <>
      <p>{job.description}</p>
      <div className="panel">
        <StateBadge state={job.state} />
        <StateReason job={job} asOf={asOf} />
      </div>
      <dl>
        <Field label="Job key">{job.job_key}</Field>
        <Field label="Evaluated slot">
          <Time at={job.evaluated_slot} />
        </Field>
        <Field label="Deadline">
          <Time at={job.deadline_at} />
        </Field>
        <Field label="Last success">
          {job.last_success_at ? <Time at={job.last_success_at} /> : "Never"}
        </Field>
        <Field label="Next scheduled">
          <Time at={job.next_scheduled_for} />
        </Field>
        <Field label="Interval">Every {formatSeconds(job.interval_seconds)}</Field>
        <Field label="Grace period">{formatSeconds(job.grace_seconds)}</Field>
      </dl>
    </>
  );
}

function StateReason({ job, asOf }: { job: JobSummary; asOf: string }) {
  if (job.evaluated_run_id) {
    return <EvaluatedRun runId={job.evaluated_run_id} asOf={asOf} />;
  }
  return (
    <p>
      {job.state === "overdue" ? "No report received by " : "Waiting for a report by "}
      <Time at={job.deadline_at} />.
    </p>
  );
}

function EvaluatedRun({ runId, asOf }: { runId: string; asOf: string }) {
  const run = useResource(
    useCallback((signal: AbortSignal) => getRun(runId, signal), [runId]),
  );
  // Runs never change, so this one is only requested again if it failed to
  // load, each time the job itself is refreshed.
  const { refresh } = run;
  const failed = useRef(false);
  failed.current = run.error !== undefined;
  useEffect(() => {
    if (failed.current) refresh();
  }, [asOf, refresh]);

  return (
    <>
      {run.data?.reported_late && <LateLabel />}
      <p>
        {run.data && <span>{run.data.summary}</span>}{" "}
        <Link to={`/runs/${runId}`}>View this run</Link>
      </p>
      {run.error && (
        <>
          <p role="alert">Could not load its summary.</p>
          <RetryButton resource={run} />
        </>
      )}
    </>
  );
}

function History({ history }: { history: RunHistory }) {
  const { items, offset, total } = history;
  if (total === 0) return <p className="notice">This job has no reported runs yet.</p>;
  const end = offset + items.length;
  return (
    <>
      {items.length === 0 ? (
        <p className="notice">There are no runs this far back.</p>
      ) : (
        <Table label="Run history" columns={["Slot", "Result", "Duration", "Summary", "Logs"]}>
          {items.map((run) => (
            <tr key={run.run_id} role="row">
              <Cell label="Slot">
                <Link to={`/runs/${run.run_id}`}>
                  <Time at={run.scheduled_for} />
                </Link>
              </Cell>
              <Cell label="Result">
                <RunResult run={run} />
              </Cell>
              <Cell label="Duration">{formatDuration(run.duration_ms)}</Cell>
              <Cell label="Summary">{run.summary}</Cell>
              <Cell label="Logs">
                <Link
                  className="logs"
                  to={`/runs/${run.run_id}#logs`}
                  aria-label={`View logs for ${run.scheduled_for}`}
                >
                  View logs
                </Link>
              </Cell>
            </tr>
          ))}
        </Table>
      )}
      <nav className="pages" aria-label="Run history pages">
        {offset > 0 && (
          <Link to={pageLink(Math.min(offset, total) - PAGE_SIZE)}>Previous</Link>
        )}
        {items.length > 0 && (
          <span>
            {offset + 1}–{end} of {total}
          </span>
        )}
        {items.length > 0 && end < total && <Link to={pageLink(end)}>Next</Link>}
      </nav>
    </>
  );
}

const pageLink = (offset: number) => (offset > 0 ? `?offset=${offset}` : "?");
