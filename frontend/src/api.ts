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

async function get<T>(path: string, signal: AbortSignal): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, { signal });
  } catch (error) {
    if (signal.aborted) throw error;
    throw new Error("The monitor could not be reached.");
  }
  if (response.status === 404 || response.status === 422) throw new NotFoundError();
  if (!response.ok) {
    throw new Error(`The monitor returned an error (HTTP ${response.status}).`);
  }
  try {
    return (await response.json()) as T;
  } catch (error) {
    if (signal.aborted) throw error;
    throw new Error("The monitor sent a response that could not be read.");
  }
}

const jobPath = (jobKey: string) => `/jobs/${encodeURIComponent(jobKey)}`;

export const getJobs = (signal: AbortSignal) => get<JobList>("/jobs", signal);

export const getJob = (jobKey: string, signal: AbortSignal) =>
  get<JobRead>(jobPath(jobKey), signal);

export const getRuns = (
  jobKey: string,
  limit: number,
  offset: number,
  signal: AbortSignal,
) => get<RunPage>(`${jobPath(jobKey)}/runs?limit=${limit}&offset=${offset}`, signal);

export const getRun = (runId: string, signal: AbortSignal) =>
  get<RunDetail>(`/runs/${encodeURIComponent(runId)}`, signal);
