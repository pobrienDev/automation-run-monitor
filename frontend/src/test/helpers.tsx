import { act, render } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import { vi } from "vitest";

import type { JobSummary, RunDetail, RunSummary } from "../api";
import { App } from "../App";

export const AS_OF = "2026-01-15T10:06:00.123456Z";

export function job(changes: Partial<JobSummary> = {}): JobSummary {
  return {
    job_key: "synthetic-import",
    name: "Synthetic import",
    description: "Demo CSV import",
    anchor_at: "2026-01-15T09:00:00Z",
    interval_seconds: 3600,
    grace_seconds: 300,
    state: "healthy",
    evaluated_slot: "2026-01-15T10:00:00Z",
    deadline_at: "2026-01-15T10:05:00Z",
    next_scheduled_for: "2026-01-15T11:00:00Z",
    evaluated_run_id: null,
    last_success_at: null,
    ...changes,
  };
}

export function run(changes: Partial<RunSummary> = {}): RunSummary {
  return {
    run_id: "run-1",
    job_key: "synthetic-import",
    scheduled_for: "2026-01-15T10:00:00Z",
    started_at: "2026-01-15T10:00:01Z",
    finished_at: "2026-01-15T10:00:04Z",
    received_at: "2026-01-15T10:00:05Z",
    status: "success",
    summary: "Accepted 2 rows",
    records_processed: 2,
    duration_ms: 3000,
    reported_late: false,
    ...changes,
  };
}

export function detail(changes: Partial<RunDetail> = {}): RunDetail {
  return { ...run(), error_message: null, log_excerpt: null, ...changes };
}

export interface Request {
  path: string;
  signal: AbortSignal;
  reply: (body: unknown, status?: number) => Promise<void>;
  fail: () => Promise<void>;
}

/** Records each request and leaves it open until the test answers it. */
export function holdRequests(): Request[] {
  const requests: Request[] = [];
  vi.stubGlobal("fetch", (path: string, { signal }: { signal: AbortSignal }) => {
    return new Promise<Response>((resolve, reject) => {
      requests.push({
        path,
        signal,
        reply: (body, status = 200) =>
          act(async () => resolve(new Response(JSON.stringify(body), { status }))),
        fail: () => act(async () => reject(new TypeError("Failed to fetch"))),
      });
    });
  });
  return requests;
}

type Answer = object | number | ((path: string) => object | number);

/** Answers each path from a table. A number is an error status. */
export function serve(answers: Record<string, Answer>): string[] {
  const paths: string[] = [];
  vi.stubGlobal("fetch", async (path: string) => {
    paths.push(path);
    const known = answers[path] ?? 404;
    const answer = typeof known === "function" ? known(path) : known;
    return typeof answer === "number"
      ? new Response("{}", { status: answer })
      : new Response(JSON.stringify(answer));
  });
  return paths;
}

let address = "";
function Address() {
  const { pathname, search, hash } = useLocation();
  address = pathname + search + hash;
  return null;
}
export const currentAddress = () => address;

export function open(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
      <Address />
    </MemoryRouter>,
  );
}
