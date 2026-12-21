/** 2026-01-15T10:00:04.123456Z becomes "2026-01-15 10:00:04 UTC". */
export function formatTime(iso: string): string {
  return `${iso.slice(0, 10)} ${iso.slice(11, 19)} UTC`;
}

const UNITS = [
  { size: 86_400, name: "day", short: "d" },
  { size: 3_600, name: "hour", short: "h" },
  { size: 60, name: "minute", short: "min" },
  { size: 1, name: "second", short: "s" },
];

/** Splits seconds into units, leaving out those that are zero. */
function split(seconds: number) {
  let rest = seconds;
  return UNITS.map(({ size, name, short }) => {
    const count = Math.floor(rest / size);
    rest -= count * size;
    return { count, name, short };
  }).filter(({ count }) => count > 0);
}

/** 5400 becomes "1 hour 30 minutes". */
export function formatSeconds(seconds: number): string {
  const parts = split(seconds).map(
    ({ count, name }) => `${count} ${name}${count === 1 ? "" : "s"}`,
  );
  return parts.join(" ") || "None";
}

/** 168000 becomes "2 min 48 s". */
export function formatDuration(ms: number): string {
  if (ms < 1_000) return `${ms} ms`;
  if (ms < 60_000) return `${Math.floor(ms / 100) / 10} s`;
  return split(Math.floor(ms / 1_000))
    .map(({ count, short }) => `${count} ${short}`)
    .join(" ");
}
