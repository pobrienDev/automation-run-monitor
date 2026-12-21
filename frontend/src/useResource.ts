import { useCallback, useEffect, useState } from "react";

export const REFRESH_MS = 30_000;
export const TIMEOUT_MS = 20_000;

export interface Resource<T> {
  /** The last successful response, kept while refreshing and after a failure. */
  data?: T;
  /** Why the latest request failed. Cleared by the next success. */
  error?: Error;
  loading: boolean;
  refresh: () => void;
}

interface Result<T> {
  load: Load<T>;
  data?: T;
  error?: Error;
}

type Load<T> = (signal: AbortSignal) => Promise<T>;

/**
 * Loads data now, on refresh, and every refreshMs after the last answer.
 *
 * The load function identifies the data, so callers must memoize it. Passing a
 * different one abandons the old request and never shows the old data.
 */
export function useResource<T>(load: Load<T>, refreshMs?: number): Resource<T> {
  const [result, setResult] = useState<Result<T>>({ load });
  const [loading, setLoading] = useState(true);
  const [request, setRequest] = useState(0);
  const refresh = useCallback(() => setRequest((count) => count + 1), []);

  useEffect(() => {
    // Once this effect is replaced, whatever its request returns is stale.
    let current = true;
    let nextRefresh: ReturnType<typeof setTimeout> | undefined;
    const controller = new AbortController();

    const settle = (next: (previous: Result<T>) => Result<T>) => {
      if (!current) return;
      current = false;
      clearTimeout(timeout);
      setResult(next);
      setLoading(false);
      if (refreshMs !== undefined) nextRefresh = setTimeout(refresh, refreshMs);
    };
    const fail = (error: Error) =>
      settle((previous) => ({
        load,
        data: previous.load === load ? previous.data : undefined,
        error,
      }));
    const timeout = setTimeout(() => {
      fail(new Error("The monitor took too long to answer."));
      controller.abort();
    }, TIMEOUT_MS);

    setLoading(true);
    load(controller.signal).then((data) => settle(() => ({ load, data })), fail);

    return () => {
      current = false;
      clearTimeout(timeout);
      clearTimeout(nextRefresh);
      controller.abort();
    };
  }, [load, request, refresh, refreshMs]);

  const { data, error } = result.load === load ? result : {};
  return { data, error, loading, refresh };
}
