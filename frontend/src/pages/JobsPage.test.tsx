import { act, fireEvent, screen, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";

import { AS_OF, currentAddress, holdRequests, job, open, serve } from "../test/helpers";
import { REFRESH_MS, TIMEOUT_MS } from "../useResource";

const JOBS = "/api/v1/jobs";
const list = (...items: object[]) => ({ as_of: AS_OF, items });
const ALL = list(
  job({ job_key: "z", name: "Same name", state: "healthy" }),
  job({ job_key: "p", name: "Upcoming", state: "pending" }),
  job({ job_key: "a", name: "Same name", state: "healthy" }),
  job({ job_key: "f", name: "Validation", state: "failed" }),
  job({
    job_key: "o",
    name: "Reconcile",
    state: "overdue",
    last_success_at: "2026-01-15T09:00:04.5Z",
  }),
);

const rows = () => screen.getAllByRole("row").slice(1);
const jobLinks = () =>
  rows().map((row) => within(row).getByRole("link").getAttribute("href"));
const tile = (name: RegExp) => screen.getByRole("button", { name });
const refresh = () => fireEvent.click(screen.getByRole("button", { name: "Refresh" }));

test("shows every state, most urgent first, then by name and key", async () => {
  serve({ [JOBS]: ALL });
  open("/");
  await screen.findByRole("table", { name: "Jobs" });
  expect(jobLinks()).toEqual(["/jobs/o", "/jobs/f", "/jobs/p", "/jobs/a", "/jobs/z"]);
  expect(
    rows().map((row) => within(row).getAllByRole("cell")[1]?.textContent),
  ).toEqual(["Overdue", "Failed", "Pending", "Healthy", "Healthy"]);
  expect(document.title).toBe("Jobs · Automation Run Monitor");
});

test("shows times in UTC and keeps the exact value", async () => {
  serve({ [JOBS]: ALL });
  open("/");
  await screen.findByRole("table");
  const cells = within(rows()[0]!).getAllByRole("cell");
  expect(cells.map((cell) => cell.textContent)).toEqual([
    "Reconcile",
    "Overdue",
    "2026-01-15 10:00:00 UTC",
    "2026-01-15 10:05:00 UTC",
    "2026-01-15 09:00:04 UTC",
  ]);
  expect(cells[4]!.querySelector("time")).toHaveAttribute(
    "datetime",
    "2026-01-15T09:00:04.5Z",
  );
  expect(within(rows()[1]!).getAllByRole("cell")[4]).toHaveTextContent("Never");
});

test("counts and filters by state, and keeps the filter in the address", async () => {
  serve({ [JOBS]: ALL });
  open("/");
  await screen.findByRole("table");
  const tiles = within(screen.getByRole("group")).getAllByRole("button");
  expect(tiles.map((button) => button.textContent)).toEqual([
    "All 5",
    "Overdue 1",
    "Failed 1",
    "Pending 1",
    "Healthy 2",
  ]);
  expect(tile(/All/)).toHaveAttribute("aria-pressed", "true");

  fireEvent.click(tile(/Healthy/));
  expect(jobLinks()).toEqual(["/jobs/a", "/jobs/z"]);
  expect(tile(/Healthy/)).toHaveAttribute("aria-pressed", "true");
  expect(tile(/All/)).toHaveAttribute("aria-pressed", "false");
  expect(tile(/All/)).toHaveTextContent("5");
  expect(currentAddress()).toBe("/?state=healthy");

  fireEvent.click(tile(/All/));
  expect(rows()).toHaveLength(5);
  expect(currentAddress()).toBe("/");
});

test("opens with the filter from the address and ignores an unknown one", async () => {
  serve({ [JOBS]: ALL });
  const page = open("/?state=failed");
  await screen.findByRole("table");
  expect(jobLinks()).toEqual(["/jobs/f"]);
  page.unmount();

  open("/?state=nonsense");
  await screen.findByRole("table");
  expect(rows()).toHaveLength(5);
});

test("tells an empty monitor apart from an empty filter", async () => {
  serve({ [JOBS]: list() });
  const page = open("/");
  expect(await screen.findByText("No jobs are registered yet.")).toBeVisible();
  page.unmount();

  serve({ [JOBS]: list(job()) });
  open("/?state=overdue");
  expect(await screen.findByText("No jobs are overdue right now.")).toBeVisible();
});

test("shows loading, then an error that can be retried", async () => {
  const requests = holdRequests();
  open("/");
  expect(screen.getByRole("status")).toHaveTextContent("Loading jobs");
  await requests[0]!.fail();
  expect(screen.getByRole("alert")).toHaveTextContent(
    "Could not load jobs. The monitor could not be reached.",
  );
  expect(screen.queryByRole("status")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await requests[1]!.reply(ALL);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(rows()).toHaveLength(5);
});

test("keeps data on screen while refreshing and when a refresh fails", async () => {
  const requests = holdRequests();
  open("/");
  await requests[0]!.reply(list(job({ state: "overdue" })));
  expect(screen.getByText(/Updated/)).toHaveTextContent("2026-01-15 10:06:00 UTC");

  refresh();
  expect(rows()).toHaveLength(1);
  expect(screen.queryByRole("status")).toBeNull();
  await requests[1]!.reply({}, 503);
  expect(screen.getByRole("alert")).toHaveTextContent(
    "Could not refresh jobs. The monitor returned an error (HTTP 503). Showing the last data received.",
  );
  expect(rows()).toHaveLength(1);
  // The label still names the data that is shown.
  expect(screen.getByText(/Updated/)).toHaveTextContent("2026-01-15 10:06:00 UTC");

  refresh();
  await requests[2]!.reply({ as_of: "2026-01-15T10:07:00Z", items: [job()] });
  expect(screen.queryByRole("alert")).toBeNull();
  expect(rows()[0]).toHaveTextContent("Healthy");
  expect(screen.getByText(/Updated/)).toHaveTextContent("2026-01-15 10:07:00 UTC");
});

test("refreshes 30 seconds after each answer, including a failed one", async () => {
  vi.useFakeTimers();
  const requests = holdRequests();
  open("/");
  await requests[0]!.reply(ALL);
  act(() => vi.advanceTimersByTime(REFRESH_MS - 1));
  expect(requests).toHaveLength(1);
  act(() => vi.advanceTimersByTime(1));
  expect(requests).toHaveLength(2);
  await requests[1]!.fail();
  act(() => vi.advanceTimersByTime(REFRESH_MS));
  expect(requests).toHaveLength(3);
  expect(REFRESH_MS).toBe(30_000);
});

test("a manual refresh restarts the wait instead of adding a second one", async () => {
  vi.useFakeTimers();
  const requests = holdRequests();
  open("/");
  await requests[0]!.reply(ALL);
  act(() => vi.advanceTimersByTime(REFRESH_MS - 1000));
  refresh();
  await requests[1]!.reply(ALL);
  act(() => vi.advanceTimersByTime(REFRESH_MS - 1));
  expect(requests).toHaveLength(2);
  act(() => vi.advanceTimersByTime(1));
  expect(requests).toHaveLength(3);
});

test("an older answer cannot replace a newer one", async () => {
  const requests = holdRequests();
  open("/");
  await requests[0]!.reply(ALL);
  refresh();
  refresh();
  expect(requests[1]!.signal.aborted).toBe(true);
  await requests[2]!.reply(list(job({ name: "Newest" })));
  await requests[1]!.reply(list(job({ name: "Stale" })));
  expect(screen.getByText("Newest")).toBeVisible();
  expect(screen.queryByText("Stale")).toBeNull();
});

test("gives up on a request that is never answered, then tries again", async () => {
  vi.useFakeTimers();
  const requests = holdRequests();
  open("/");
  act(() => vi.advanceTimersByTime(TIMEOUT_MS));
  expect(screen.getByRole("alert")).toHaveTextContent("took too long to answer");
  expect(requests[0]!.signal.aborted).toBe(true);
  act(() => vi.advanceTimersByTime(REFRESH_MS));
  await requests[1]!.reply(ALL);
  expect(rows()).toHaveLength(5);
});

test("stops refreshing after leaving the page", async () => {
  vi.useFakeTimers();
  const requests = holdRequests();
  const page = open("/");
  await requests[0]!.reply(ALL);
  page.unmount();
  act(() => vi.advanceTimersByTime(REFRESH_MS * 2));
  expect(requests).toHaveLength(1);
});
