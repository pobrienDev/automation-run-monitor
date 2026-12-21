import { act, fireEvent, screen } from "@testing-library/react";
import { expect, test, vi } from "vitest";

import { AS_OF, detail, holdRequests, job, open, run, serve } from "../test/helpers";
import { REFRESH_MS } from "../useResource";

const RUN = "/api/v1/runs/run-1";
const facts = () =>
  Object.fromEntries(
    screen
      .getAllByRole("term")
      .map((term) => [term.textContent, term.nextElementSibling?.textContent]),
  );

test("shows everything about a failed, late run", async () => {
  serve({
    [RUN]: detail({
      status: "failure",
      summary: "Import failed",
      error_message: "Duplicate learner_id on CSV line 3",
      log_excerpt: "Loaded CSV source\nImport failed",
      records_processed: null,
      reported_late: true,
    }),
  });
  open("/runs/run-1");
  expect(await screen.findByText("Failure")).toBeVisible();
  expect(screen.getByText("Late report")).toBeVisible();
  expect(screen.getByText("Import failed")).toBeVisible();
  expect(screen.getByText("Duplicate learner_id on CSV line 3")).toBeVisible();
  expect(screen.getByRole("link", { name: "synthetic-import" })).toHaveAttribute(
    "href",
    "/jobs/synthetic-import",
  );
  expect(facts()).toEqual({
    "Scheduled slot": "2026-01-15 10:00:00 UTC",
    Started: "2026-01-15 10:00:01 UTC",
    Finished: "2026-01-15 10:00:04 UTC",
    "Report received": "2026-01-15 10:00:05 UTC",
    Duration: "3 s",
    "Records processed": "Not reported",
    "Run ID": "run-1",
  });
  expect(document.querySelector("#logs pre")).toHaveTextContent("Loaded CSV source");
});

test("a successful run has no error section, and zero records is a count", async () => {
  serve({ [RUN]: detail({ records_processed: 0 }) });
  open("/runs/run-1");
  expect(await screen.findByText("Success")).toBeVisible();
  expect(screen.queryByRole("heading", { name: "Error" })).toBeNull();
  expect(screen.queryByText("Late report")).toBeNull();
  expect(facts()["Records processed"]).toBe("0");
});

test("shows logs as text, exactly as captured", async () => {
  const log = "<img src=x onerror=alert(1)>\n  indented & <b>bold</b>";
  serve({ [RUN]: detail({ log_excerpt: log }) });
  open("/runs/run-1");
  await screen.findByText("Success");
  const block = document.querySelector("#logs pre")!;
  expect(block.textContent).toBe(log);
  expect(block.children).toHaveLength(0);
});

test.each([null, "", " \n"])("explains a missing log (%j)", async (log_excerpt) => {
  serve({ [RUN]: detail({ log_excerpt }) });
  open("/runs/run-1");
  expect(await screen.findByText("This run did not include a log.")).toBeVisible();
});

test("a link to the logs goes there once the run has loaded", async () => {
  serve({ [RUN]: detail({ log_excerpt: "Line" }) });
  open("/runs/run-1#logs");
  await screen.findByText("Success");
  expect(screen.getByRole("region", { name: "Log excerpt" })).toHaveFocus();
  expect(Element.prototype.scrollIntoView).toHaveBeenCalled();
});

test("without #logs the page stays at the top", async () => {
  serve({ [RUN]: detail() });
  open("/runs/run-1");
  await screen.findByText("Success");
  expect(document.body).toHaveFocus();
  expect(Element.prototype.scrollIntoView).not.toHaveBeenCalled();
});

test("following a link to the logs does not jump to the top", async () => {
  serve({
    "/api/v1/jobs/synthetic-import": { as_of: AS_OF, job: job() },
    "/api/v1/jobs/synthetic-import/runs?limit=20&offset=0": {
      items: [run()],
      limit: 20,
      offset: 0,
      total: 1,
    },
    [RUN]: detail(),
  });
  open("/jobs/synthetic-import");
  fireEvent.click(await screen.findByRole("link", { name: /View logs/ }));
  await screen.findByText("Report received");
  expect(screen.getByRole("region", { name: "Log excerpt" })).toHaveFocus();
  expect(window.scrollTo).not.toHaveBeenCalled();
});

test("a link to the logs keeps keyboard focus when the run fails to load", async () => {
  serve({
    "/api/v1/jobs/synthetic-import": { as_of: AS_OF, job: job() },
    "/api/v1/jobs/synthetic-import/runs?limit=20&offset=0": {
      items: [run()],
      limit: 20,
      offset: 0,
      total: 1,
    },
    [RUN]: 503,
  });
  open("/jobs/synthetic-import");
  fireEvent.click(await screen.findByRole("link", { name: /View logs/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load this run.");
  expect(screen.getByRole("main")).toHaveFocus();
});

test("a loaded run is not requested again, and a failed load can be retried", async () => {
  vi.useFakeTimers();
  const requests = holdRequests();
  open("/runs/run-1");
  await requests[0]!.reply({}, 500);
  expect(screen.getByRole("alert")).toHaveTextContent("Could not load this run.");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await requests[1]!.reply(detail());
  expect(screen.getByText("Success")).toBeVisible();
  act(() => vi.advanceTimersByTime(REFRESH_MS * 3));
  expect(requests).toHaveLength(2);
});

test.each([
  ["an unknown run", "/runs/run-1", 404],
  ["a malformed run ID", "/runs/run-1", 422],
  ["an unknown page", "/nowhere", 200],
])("%s is not found", async (_, path, status) => {
  serve({ [RUN]: status });
  open(path);
  expect(await screen.findByRole("heading", { name: "Not found" })).toBeVisible();
  expect(document.title).toBe("Not found · Automation Run Monitor");
  fireEvent.click(screen.getByRole("link", { name: "See all jobs" }));
  expect(await screen.findByRole("heading", { name: "Jobs" })).toBeVisible();
});

test("an unreadable answer is an error, not a blank page", async () => {
  vi.stubGlobal("fetch", async () => new Response("<html>"));
  open("/runs/run-1");
  expect(await screen.findByRole("alert")).toHaveTextContent("could not be read");
});
