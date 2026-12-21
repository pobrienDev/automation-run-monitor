import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";

import type { JobSummary, RunSummary } from "../api";
import {
  AS_OF,
  currentAddress,
  detail,
  holdRequests,
  job,
  open,
  run,
  serve,
  type Request,
} from "../test/helpers";
import { REFRESH_MS } from "../useResource";

const JOB = "/api/v1/jobs/synthetic-import";
const runsPath = (offset = 0) => `${JOB}/runs?limit=20&offset=${offset}`;
const jobRead = (changes: Partial<JobSummary> = {}) => ({
  as_of: AS_OF,
  job: job(changes),
});
const page = (items: RunSummary[], offset = 0, total = items.length) => ({
  items,
  limit: 20,
  offset,
  total,
});
const runs = (count: number, from = 0) =>
  Array.from({ length: count }, (_, index) =>
    run({ run_id: `run-${from + index}`, summary: `Summary ${from + index}` }),
  );
const pager = () => screen.getByRole("navigation", { name: "Run history pages" });
const latest = (requests: Request[], path: string) =>
  requests.filter((request) => request.path === path).at(-1)!;

test("shows the schedule and the result of the evaluated run", async () => {
  serve({
    [JOB]: jobRead({
      state: "failed",
      evaluated_run_id: "run-1",
      last_success_at: "2026-01-15T09:00:04Z",
    }),
    [runsPath()]: page([]),
    "/api/v1/runs/run-1": detail({ status: "failure", summary: "Import failed: Duplicate" }),
  });
  open("/jobs/synthetic-import");
  expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent(
    "Synthetic import",
  );
  expect(await screen.findByText(/Import failed: Duplicate/)).toBeVisible();
  expect(screen.getByText("Failed")).toBeVisible();
  expect(screen.getByRole("link", { name: "View this run" })).toHaveAttribute(
    "href",
    "/runs/run-1",
  );
  const facts = screen.getAllByRole("term").map((term) => [
    term.textContent,
    term.nextElementSibling?.textContent,
  ]);
  expect(facts).toEqual([
    ["Job key", "synthetic-import"],
    ["Evaluated slot", "2026-01-15 10:00:00 UTC"],
    ["Deadline", "2026-01-15 10:05:00 UTC"],
    ["Last success", "2026-01-15 09:00:04 UTC"],
    ["Next scheduled", "2026-01-15 11:00:00 UTC"],
    ["Interval", "Every 1 hour"],
    ["Grace period", "5 minutes"],
  ]);
  expect(document.title).toBe("Synthetic import · Automation Run Monitor");
});

test.each([
  ["overdue", "No report received by 2026-01-15 10:05:00 UTC."],
  ["pending", "Waiting for a report by 2026-01-15 10:05:00 UTC."],
] as const)("explains %s", async (state, text) => {
  serve({ [JOB]: jobRead({ state }), [runsPath()]: page([]) });
  open("/jobs/synthetic-import");
  const label = await screen.findByText(state === "overdue" ? "Overdue" : "Pending");
  expect(label.parentElement).toHaveTextContent(text);
  expect(screen.queryByRole("link", { name: "View this run" })).toBeNull();
});

test("lists runs with their result, late label, and links", async () => {
  serve({
    [JOB]: jobRead(),
    [runsPath()]: page([
      run({ run_id: "late", reported_late: true, duration_ms: 168_000 }),
      run({ run_id: "bad", status: "failure", summary: "Import failed" }),
    ]),
  });
  open("/jobs/synthetic-import");
  const table = await screen.findByRole("table", { name: "Run history" });
  const [first, second] = within(table).getAllByRole("row").slice(1);
  expect(within(first!).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
    "2026-01-15 10:00:00 UTC",
    "SuccessLate report",
    "2 min 48 s",
    "Accepted 2 rows",
    "View logs",
  ]);
  expect(second).toHaveTextContent("Failure");
  expect(second).not.toHaveTextContent("Late report");
  expect(
    within(second!).getAllByRole("link").map((link) => link.getAttribute("href")),
  ).toEqual(["/runs/bad", "/runs/bad#logs"]);
});

test("says when a job has no reported runs", async () => {
  serve({ [JOB]: jobRead(), [runsPath()]: page([]) });
  open("/jobs/synthetic-import");
  expect(await screen.findByText("This job has no reported runs yet.")).toBeVisible();
  expect(screen.queryByRole("navigation", { name: "Run history pages" })).toBeNull();
});

test("offers Previous and Next only when there are such pages", async () => {
  serve({
    [JOB]: jobRead(),
    [runsPath(0)]: page(runs(20), 0, 45),
    [runsPath(20)]: page(runs(20, 20), 20, 45),
    [runsPath(40)]: page(runs(5, 40), 40, 45),
  });
  open("/jobs/synthetic-import");
  await screen.findByText("Summary 0");
  expect(pager()).toHaveTextContent(/^1–20 of 45Next$/);

  fireEvent.click(screen.getByRole("link", { name: "Next" }));
  await screen.findByText("Summary 20");
  expect(currentAddress()).toBe("/jobs/synthetic-import?offset=20");
  expect(pager()).toHaveTextContent(/^Previous21–40 of 45Next$/);
  expect(screen.getByRole("heading", { name: "Run history" })).toHaveFocus();

  fireEvent.click(screen.getByRole("link", { name: "Next" }));
  await screen.findByText("Summary 44");
  expect(pager()).toHaveTextContent(/^Previous41–45 of 45$/);

  fireEvent.click(screen.getByRole("link", { name: "Previous" }));
  await screen.findByText("Summary 20");
  fireEvent.click(screen.getByRole("link", { name: "Previous" }));
  await screen.findByText("Summary 0");
  expect(currentAddress()).toBe("/jobs/synthetic-import");
});

test("a page past the end leads back to real runs", async () => {
  serve({ [JOB]: jobRead(), [runsPath(500)]: page([], 500, 45) });
  open("/jobs/synthetic-import?offset=500");
  expect(await screen.findByText("There are no runs this far back.")).toBeVisible();
  expect(screen.getByRole("link", { name: "Previous" })).toHaveAttribute(
    "href",
    "/jobs/synthetic-import?offset=25",
  );
  expect(screen.queryByRole("link", { name: "Next" })).toBeNull();
});

test.each(["-20", "1.5", "abc", "1e99", ""])("ignores offset=%s", async (offset) => {
  const paths = serve({ [JOB]: jobRead(), [runsPath()]: page(runs(1)) });
  open(`/jobs/synthetic-import?offset=${offset}`);
  await screen.findByText("Summary 0");
  expect(paths).toContain(runsPath());
});

test("refreshes the job and the page of history being viewed", async () => {
  vi.useFakeTimers();
  const requests = holdRequests();
  open("/jobs/synthetic-import?offset=20");
  const answer = async (summary: string) => {
    await latest(requests, JOB).reply(jobRead());
    await latest(requests, runsPath(20)).reply(page([run({ summary })], 20, 21));
  };
  await answer("First answer");
  expect(requests).toHaveLength(2);

  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  expect(requests.slice(2).map(({ path }) => path).sort()).toEqual([JOB, runsPath(20)]);
  expect(screen.getByText("First answer")).toBeVisible();
  await answer("Second answer");
  expect(screen.getByText("Second answer")).toBeVisible();

  act(() => vi.advanceTimersByTime(REFRESH_MS));
  expect(requests.slice(4).map(({ path }) => path).sort()).toEqual([JOB, runsPath(20)]);
  expect(currentAddress()).toBe("/jobs/synthetic-import?offset=20");
});

test("a slow answer for one page never appears on another", async () => {
  const requests = holdRequests();
  open("/jobs/synthetic-import");
  await latest(requests, JOB).reply(jobRead());
  await latest(requests, runsPath(0)).reply(page(runs(20), 0, 45));
  fireEvent.click(screen.getByRole("link", { name: "Next" }));
  // The old rows are not shown as if they were the new page.
  expect(screen.queryByText("Summary 0")).toBeNull();
  expect(screen.getByRole("status")).toHaveTextContent("Loading the run history");

  const slow = latest(requests, runsPath(20));
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  expect(slow.signal.aborted).toBe(true);
  await latest(requests, runsPath(20)).reply(page(runs(20, 20), 20, 45));
  await slow.reply(page([run({ summary: "Stale" })], 20, 45));
  expect(screen.getByText("Summary 20")).toBeVisible();
  expect(screen.queryByText("Stale")).toBeNull();
});

test("a page that fails to load does not show the previous one", async () => {
  serve({ [JOB]: jobRead(), [runsPath(0)]: page(runs(20), 0, 45), [runsPath(20)]: 503 });
  open("/jobs/synthetic-import");
  await screen.findByText("Summary 0");
  fireEvent.click(screen.getByRole("link", { name: "Next" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Could not load the run history.",
  );
  expect(screen.queryByText("Summary 0")).toBeNull();
});

test("a history failure leaves the job on screen", async () => {
  serve({ [JOB]: jobRead(), [runsPath()]: 503 });
  open("/jobs/synthetic-import");
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Could not load the run history.",
  );
  // The job is a separate request, so it can arrive after the history fails.
  expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent(
    "Synthetic import",
  );
});

test("a job of the wrong shape is an error, not a blank page", async () => {
  serve({ [JOB]: { as_of: AS_OF, job: null }, [runsPath()]: { items: null } });
  open("/jobs/synthetic-import");
  await waitFor(() => expect(screen.getAllByRole("alert")).toHaveLength(2));
  for (const alert of screen.getAllByRole("alert")) {
    expect(alert).toHaveTextContent("could not be read");
  }
});

test("an unknown job is not found", async () => {
  serve({});
  open("/jobs/unknown");
  expect(await screen.findByRole("heading", { name: "Not found" })).toBeVisible();
  expect(screen.getAllByRole("heading")).toHaveLength(1);
});

const RUN = "/api/v1/runs/run-1";

test("a failed summary says so, and is retried by its button and by Refresh", async () => {
  const requests = holdRequests();
  open("/jobs/synthetic-import");
  const failedJob = (as_of: string) => ({
    as_of,
    job: job({ state: "failed", evaluated_run_id: "run-1" }),
  });
  await latest(requests, JOB).reply(failedJob(AS_OF));
  await latest(requests, runsPath()).reply(page([]));
  await latest(requests, RUN).reply({}, 503);
  expect(screen.getByRole("alert")).toHaveTextContent("Could not load its summary.");
  expect(screen.getByRole("link", { name: "View this run" })).toBeVisible();

  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await latest(requests, RUN).fail();
  expect(requests.filter(({ path }) => path === RUN)).toHaveLength(2);

  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  await latest(requests, JOB).reply(failedJob("2026-01-15T10:07:00Z"));
  expect(requests.filter(({ path }) => path === RUN)).toHaveLength(3);
  await latest(requests, RUN).reply(detail({ summary: "Import failed", reported_late: true }));
  expect(screen.getByText("Import failed")).toBeVisible();
  expect(screen.getByText("Late report")).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();

  // A run never changes, so once loaded it is not requested again.
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  await latest(requests, JOB).reply(failedJob("2026-01-15T10:08:00Z"));
  expect(requests.filter(({ path }) => path === RUN)).toHaveLength(3);
});

test("a refresh moves the time and the summary on to the new run", async () => {
  const requests = holdRequests();
  open("/jobs/synthetic-import");
  await latest(requests, JOB).reply(jobRead({ evaluated_run_id: "run-1" }));
  await latest(requests, RUN).reply(detail({ summary: "Old run" }));
  expect(screen.getByText(/Updated/)).toHaveTextContent("2026-01-15 10:06:00 UTC");

  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  await latest(requests, JOB).reply({
    as_of: "2026-01-15T11:01:00Z",
    job: job({ evaluated_run_id: "run-2" }),
  });
  expect(screen.queryByText("Old run")).toBeNull();
  await latest(requests, "/api/v1/runs/run-2").reply(detail({ summary: "New run" }));
  expect(screen.getByText("New run")).toBeVisible();
  expect(screen.getByText(/Updated/)).toHaveTextContent("2026-01-15 11:01:00 UTC");
});
