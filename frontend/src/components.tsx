import { useLayoutEffect, useRef, type ReactNode } from "react";
import { Link } from "react-router";

import { NotFoundError, type RunSummary, type State } from "./api";
import { formatTime } from "./format";
import type { Resource } from "./useResource";

export const STATE_LABELS: Record<State, string> = {
  overdue: "Overdue",
  failed: "Failed",
  pending: "Pending",
  healthy: "Healthy",
};

const ICONS: Record<State, ReactNode> = {
  overdue: <path d="M8 4.5V8l2.5 1.5" />,
  failed: <path d="m5.5 5.5 5 5m0-5-5 5" />,
  pending: <path d="M5 8h.01M8 8h.01M11 8h.01" />,
  healthy: <path d="m5 8.2 2.1 2.1L11 6" />,
};

export function StateIcon({ state }: { state: State }) {
  return (
    <svg className={`icon ${state}`} viewBox="0 0 16 16" aria-hidden="true">
      <circle cx="8" cy="8" r="7" />
      {ICONS[state]}
    </svg>
  );
}

function Badge({ state, children }: { state: State; children: ReactNode }) {
  return (
    <span className="badge">
      <StateIcon state={state} />
      {children}
    </span>
  );
}

export function StateBadge({ state }: { state: State }) {
  return <Badge state={state}>{STATE_LABELS[state]}</Badge>;
}

export function RunResult({ run }: { run: RunSummary }) {
  const succeeded = run.status === "success";
  return (
    <span className="result">
      <Badge state={succeeded ? "healthy" : "failed"}>
        {succeeded ? "Success" : "Failure"}
      </Badge>
      {run.reported_late && <LateLabel />}
    </span>
  );
}

export function LateLabel() {
  return <span className="late">Late report</span>;
}

export function Time({ at }: { at: string }) {
  return <time dateTime={at}>{formatTime(at)}</time>;
}

/** One label and value. On narrow screens, table cells use the same layout. */
export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

export function Cell({ label, children }: { label: string; children: ReactNode }) {
  return (
    <td role="cell" data-label={label}>
      <div>{children}</div>
    </td>
  );
}

/**
 * Narrow screens lay rows out as cards. Browsers drop a table's meaning when
 * its display changes, so the roles are spelled out here.
 */
export function Table(props: {
  label: string;
  columns: string[];
  children: ReactNode;
}) {
  return (
    <table role="table" aria-label={props.label}>
      <thead role="rowgroup">
        <tr role="row">
          {props.columns.map((column) => (
            <th key={column} role="columnheader" scope="col">
              {column}
            </th>
          ))}
        </tr>
      </thead>
      <tbody role="rowgroup">{props.children}</tbody>
    </table>
  );
}

export function RefreshBar(props: {
  asOf?: string;
  loading: boolean;
  onRefresh: () => void;
}) {
  return (
    <div className="refresh">
      {props.asOf && (
        <span>
          Updated <Time at={props.asOf} />
        </span>
      )}
      <button type="button" onClick={props.onRefresh} aria-busy={props.loading}>
        Refresh
      </button>
    </div>
  );
}

export function RetryButton({ resource }: { resource: Resource<unknown> }) {
  const { loading, refresh } = resource;
  const button = useRef<HTMLButtonElement>(null);
  // Success removes this button. Keep a keyboard user's place on the page.
  useLayoutEffect(() => {
    const element = button.current;
    return () => {
      if (document.activeElement === element) {
        document.querySelector("main")?.focus({ preventScroll: true });
      }
    };
  }, []);
  return (
    <button ref={button} type="button" onClick={refresh} aria-busy={loading}>
      {loading ? "Retrying…" : "Retry"}
    </button>
  );
}

/**
 * Shows a resource in whichever condition it is in. Data stays on screen while
 * it refreshes and when a refresh fails.
 */
export function Loaded<T>(props: {
  resource: Resource<T>;
  /** Completes "Loading …" and "Could not load …". */
  name: string;
  children: (data: T) => ReactNode;
}) {
  const { data, error } = props.resource;
  if (error instanceof NotFoundError) return <NotFound />;
  if (error === undefined && data === undefined) {
    return (
      <p className="notice" role="status">
        Loading {props.name}…
      </p>
    );
  }
  return (
    <>
      {error !== undefined && (
        <div className="notice error" role="alert">
          <p>
            <strong>
              Could not {data === undefined ? "load" : "refresh"} {props.name}.
            </strong>{" "}
            {error.message}
            {data !== undefined && " Showing the last data received."}
          </p>
          <RetryButton resource={props.resource} />
        </div>
      )}
      {data !== undefined && props.children(data)}
    </>
  );
}

export function NotFound() {
  return (
    <>
      <title>Not found · Automation Run Monitor</title>
      <h1>Not found</h1>
      <p>
        There is no page, job, or run at this address. <Link to="/">See all jobs</Link>
      </p>
    </>
  );
}
