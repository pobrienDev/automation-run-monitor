import { useCallback, useLayoutEffect, useRef } from "react";
import { Link, useLocation, useParams } from "react-router";

import { getRun, type RunDetail } from "../api";
import { Field, Loaded, RunResult, Time } from "../components";
import { formatDuration } from "../format";
import { useResource } from "../useResource";

export function RunPage() {
  const { runId = "" } = useParams();
  const run = useResource(
    useCallback((signal: AbortSignal) => getRun(runId, signal), [runId]),
  );
  return (
    <>
      <title>Run · Automation Run Monitor</title>
      <Loaded resource={run} name="this run">
        {(data) => <RunDetails run={data} />}
      </Loaded>
    </>
  );
}

function RunDetails({ run }: { run: RunDetail }) {
  return (
    <>
      <nav aria-label="Breadcrumb">
        <Link to="/">All jobs</Link> <span aria-hidden="true">/</span>{" "}
        <Link to={`/jobs/${encodeURIComponent(run.job_key)}`}>{run.job_key}</Link>
      </nav>
      <h1>
        Run for <Time at={run.scheduled_for} />
      </h1>
      <div className="panel">
        <RunResult run={run} />
        <p>{run.summary}</p>
      </div>
      {run.error_message !== null && (
        <section aria-labelledby="error">
          <h2 id="error">Error</h2>
          <p className="message">{run.error_message}</p>
        </section>
      )}
      <dl>
        <Field label="Scheduled slot">
          <Time at={run.scheduled_for} />
        </Field>
        <Field label="Started">
          <Time at={run.started_at} />
        </Field>
        <Field label="Finished">
          <Time at={run.finished_at} />
        </Field>
        <Field label="Report received">
          <Time at={run.received_at} />
        </Field>
        <Field label="Duration">{formatDuration(run.duration_ms)}</Field>
        <Field label="Records processed">{run.records_processed ?? "Not reported"}</Field>
        <Field label="Run ID">
          <code>{run.run_id}</code>
        </Field>
      </dl>
      <Logs excerpt={run.log_excerpt} />
    </>
  );
}

function Logs({ excerpt }: { excerpt: string | null }) {
  const section = useRef<HTMLElement>(null);
  const { hash, key } = useLocation();
  // The browser looks for #logs before the run has loaded, so go there now,
  // in the same step that shows the run.
  useLayoutEffect(() => {
    if (hash !== "#logs") return;
    section.current?.scrollIntoView();
    section.current?.focus({ preventScroll: true });
  }, [hash, key]);

  return (
    <section id="logs" ref={section} tabIndex={-1} aria-labelledby="logs-heading">
      <h2 id="logs-heading">Log excerpt</h2>
      {excerpt?.trim() ? (
        <pre>{excerpt}</pre>
      ) : (
        <p className="notice">This run did not include a log.</p>
      )}
    </section>
  );
}
