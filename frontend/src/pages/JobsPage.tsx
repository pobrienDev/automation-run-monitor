import { Link, useSearchParams } from "react-router";

import { getJobs, STATES, type JobSummary, type State } from "../api";
import {
  Cell,
  Loaded,
  RefreshBar,
  STATE_LABELS,
  StateBadge,
  StateIcon,
  Table,
  Time,
} from "../components";
import { REFRESH_MS, useResource } from "../useResource";

const compare = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

/** States that need attention first, then by name and key. */
function byUrgency(a: JobSummary, b: JobSummary): number {
  return (
    STATES.indexOf(a.state) - STATES.indexOf(b.state) ||
    compare(a.name, b.name) ||
    compare(a.job_key, b.job_key)
  );
}

export function JobsPage() {
  const jobs = useResource(getJobs, REFRESH_MS);
  // In the address, so that Back, reload, and a shared link keep the filter.
  const [params, setParams] = useSearchParams();
  const filter = STATES.find((state) => state === params.get("state"));
  const choose = (state?: State) => setParams(state ? { state } : {}, { replace: true });

  return (
    <>
      <title>Jobs · Automation Run Monitor</title>
      <div className="heading">
        <h1>Jobs</h1>
        <RefreshBar
          asOf={jobs.data?.as_of}
          loading={jobs.loading}
          onRefresh={jobs.refresh}
        />
      </div>
      <Loaded resource={jobs} name="jobs">
        {({ items }) => (
          <>
            <div className="filters" role="group" aria-label="Filter jobs by state">
              <Tile label="All" count={items.length} on={!filter} onClick={() => choose()} />
              {STATES.map((state) => (
                <Tile
                  key={state}
                  state={state}
                  label={STATE_LABELS[state]}
                  count={items.filter((job) => job.state === state).length}
                  on={filter === state}
                  onClick={() => choose(state)}
                />
              ))}
            </div>
            <JobsTable
              jobs={items
                .filter((job) => !filter || job.state === filter)
                .sort(byUrgency)}
              empty={
                items.length === 0
                  ? "No jobs are registered yet."
                  : `No jobs are ${filter} right now.`
              }
            />
          </>
        )}
      </Loaded>
    </>
  );
}

function Tile(props: {
  label: string;
  count: number;
  state?: State;
  on: boolean;
  onClick: () => void;
}) {
  return (
    <button type="button" className="tile" aria-pressed={props.on} onClick={props.onClick}>
      <span className="badge">
        {props.state && <StateIcon state={props.state} />}
        {props.label}
      </span>{" "}
      <span className="count">{props.count}</span>
    </button>
  );
}

function JobsTable({ jobs, empty }: { jobs: JobSummary[]; empty: string }) {
  if (jobs.length === 0) return <p className="notice">{empty}</p>;
  return (
    <Table label="Jobs" columns={["Job", "Status", "Slot", "Deadline", "Last success"]}>
      {jobs.map((job) => (
        <tr key={job.job_key} role="row">
          <Cell label="Job">
            <Link to={`/jobs/${encodeURIComponent(job.job_key)}`}>{job.name}</Link>
            <div className="key">{job.job_key}</div>
          </Cell>
          <Cell label="Status">
            <StateBadge state={job.state} />
          </Cell>
          <Cell label="Slot">
            <Time at={job.evaluated_slot} />
          </Cell>
          <Cell label="Deadline">
            <Time at={job.deadline_at} />
          </Cell>
          <Cell label="Last success">
            {job.last_success_at ? <Time at={job.last_success_at} /> : "Never"}
          </Cell>
        </tr>
      ))}
    </Table>
  );
}
