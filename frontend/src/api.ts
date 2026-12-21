/** The monitor's read API. Field names match its JSON. */

export const STATES = ["overdue", "failed", "pending", "healthy"] as const;
export type State = (typeof STATES)[number];

export interface JobSummary {
  job_key: string;
  name: string;
  description: string;
  anchor_at: string;
  interval_seconds: number;
  grace_seconds: number;
  state: State;
  evaluated_slot: string;
  deadline_at: string;
  next_scheduled_for: string;
  evaluated_run_id: string | null;
  last_success_at: string | null;
}

export interface JobList {
  as_of: string;
  items: JobSummary[];
}

export interface JobRead {
  as_of: string;
  job: JobSummary;
}

export interface RunSummary {
  run_id: string;
  job_key: string;
  scheduled_for: string;
  started_at: string;
  finished_at: string;
  received_at: string;
  status: "success" | "failure";
  summary: string;
  records_processed: number | null;
  duration_ms: number;
  reported_late: boolean;
}

export interface RunDetail extends RunSummary {
  error_message: string | null;
  log_excerpt: string | null;
}

export interface RunPage {
  items: RunSummary[];
  limit: number;
  offset: number;
  total: number;
}

/** The job or run does not exist, or its address could not name one. */
export class NotFoundError extends Error {}

const unreachable = () => new Error("The monitor could not be reached.");

/** A page cannot render without its main field, so isUsable checks that one. */
async function get<T>(
  path: string,
  isUsable: (body: Partial<T>) => boolean,
  signal: AbortSignal,
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, { signal });
  } catch (error) {
    if (signal.aborted) throw error;
    throw unreachable();
  }
  if (response.status === 404 || response.status === 422) throw new NotFoundError();
  // The API never sends these. A proxy, such as the development server, sends
  // them when nothing answers behind it.
  if (response.status === 502 || response.status === 504) throw unreachable();
  if (!response.ok) {
    throw new Error(`The monitor returned an error (HTTP ${response.status}).`);
  }
  const body = (await response.json().catch(() => null)) as T | null;
  if (body === null || !isUsable(body)) {
    throw new Error("The monitor sent a response that could not be read.");
  }
  return body;
}

const hasItems = ({ items }: { items?: unknown }) => Array.isArray(items);

const jobPath = (jobKey: string) => `/jobs/${encodeURIComponent(jobKey)}`;

export const getJobs = (signal: AbortSignal) =>
  get<JobList>("/jobs", hasItems, signal).catch((error: unknown) => {
    // The list always exists, so something else is answering in its place.
    if (error instanceof NotFoundError) {
      throw new Error("The monitor returned an error (HTTP 404).");
    }
    throw error;
  });

export const getJob = (jobKey: string, signal: AbortSignal) =>
  get<JobRead>(jobPath(jobKey), ({ job }) => typeof job === "object" && job !== null, signal);

export const getRuns = (
  jobKey: string,
  limit: number,
  offset: number,
  signal: AbortSignal,
) =>
  get<RunPage>(
    `${jobPath(jobKey)}/runs?limit=${limit}&offset=${offset}`,
    hasItems,
    signal,
  );

export const getRun = (runId: string, signal: AbortSignal) =>
  get<RunDetail>(
    `/runs/${encodeURIComponent(runId)}`,
    ({ run_id }) => typeof run_id === "string",
    signal,
  );
