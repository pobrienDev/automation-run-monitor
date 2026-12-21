import { expect, test } from "vitest";

import { formatDuration, formatSeconds, formatTime } from "./format";

test("times show the date and UTC, without a fraction", () => {
  expect(formatTime("2026-01-15T10:00:04Z")).toBe("2026-01-15 10:00:04 UTC");
  expect(formatTime("2026-01-15T10:00:04.123456Z")).toBe("2026-01-15 10:00:04 UTC");
});

test.each([
  [0, "None"],
  [1, "1 second"],
  [90, "1 minute 30 seconds"],
  [3600, "1 hour"],
  [86400, "1 day"],
  [604800, "7 days"],
  [93784, "1 day 2 hours 3 minutes 4 seconds"],
])("%i seconds is %s", (seconds, text) => {
  expect(formatSeconds(seconds)).toBe(text);
});

test.each([
  [0, "0 ms"],
  [999, "999 ms"],
  [1000, "1 s"],
  [3999, "3.9 s"],
  [59999, "59.9 s"],
  [168000, "2 min 48 s"],
  [3600000, "1 h"],
])("%i ms is %s", (ms, text) => {
  expect(formatDuration(ms)).toBe(text);
});
