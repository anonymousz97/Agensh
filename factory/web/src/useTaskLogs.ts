import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "./api";
import type { Attempt } from "./types";
import type { Page } from "./useWorkspaceData";

export type LogAttempt = Pick<
  Attempt,
  "id" | "run_id" | "run_name" | "status" | "runtime" | "created_at"
>;
export type LogEvent = {
  id: string;
  at: number;
  kind: string;
  seq?: number;
  turn?: number;
  slot?: number;
  status?: string;
  stop?: string;
  tool?: string;
  reason?: string;
};
export type History = Page<LogAttempt> & { task_id: string };
export type Events = Page<LogEvent> & {
  task_id: string;
  attempt_id: string;
  observed_at: number;
  status: string;
  error: string | null;
  telemetry_error: string | null;
};

function timestamp(row: LogAttempt | LogEvent) {
  return "at" in row ? row.at : row.created_at;
}

export function combinePages<P extends Events | History>(
  previous: P,
  page: P,
  older: boolean,
): P {
  // A complete refresh also reflects data removed since the last read.
  if (!older && !page.next_cursor) return page;
  // A busy worker can emit more than a page between polls. Keep the
  // loaded tail, but resume at the new cursor if there may be a gap.
  const items = new Map<string, LogAttempt | LogEvent>();
  for (const row of previous.items) items.set(row.id, row);
  const overlap = page.items.some((row) => items.has(row.id));
  for (const row of page.items) items.set(row.id, row);
  return {
    ...(older ? previous : page),
    items: Array.from(items.values()).sort(
      (a, b) => timestamp(b) - timestamp(a) || b.id.localeCompare(a.id),
    ),
    next_cursor: older || !overlap ? page.next_cursor : previous.next_cursor,
  };
}

type Options<T> = {
  deny: () => void;
  valid: (value: T) => boolean;
  merge?: (previous: T, page: T, older: boolean) => T;
};

// Each reader is mounted under its own task, attempt or artifact key.
// One outstanding GET per resource. Never expose server error bodies.
export function useLogRead<T>(
  path: string,
  { deny, valid, merge }: Options<T>,
) {
  const [data, save] = useState<T>();
  const [error, fail] = useState("");
  const [pending, setPending] = useState(true);
  const [request, setRequest] = useState({ cursor: "" });
  const load = useCallback((cursor = "") => {
    setPending(true);
    fail("");
    setRequest({ cursor });
  }, []);
  useEffect(() => {
    let active = true;
    async function read() {
      try {
        const suffix = request.cursor
          ? "?cursor=" + encodeURIComponent(request.cursor)
          : "";
        const result = await api<T>(path + suffix);
        if (!active) return;
        if (!valid(result)) throw new Error();
        save((previous) =>
          previous && merge
            ? merge(previous, result, !!request.cursor)
            : result,
        );
      } catch (e) {
        if (!active) return;
        const code = e instanceof ApiError ? e.status : 0;
        if (code === 401 || code === 403) {
          deny();
          return;
        }
        if (code === 410 || code === 404) save(undefined);
        fail(
          code === 410
            ? "Dữ liệu đã hết hạn hoặc không còn khả dụng."
            : code === 404
              ? "Không tìm thấy dữ liệu."
              : "Không tải được dữ liệu. Nội dung cũ có thể đã thay đổi.",
        );
      } finally {
        if (active) setPending(false);
      }
    }
    const timer = window.setTimeout(read, 0);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [path, request]);
  return { data, error, pending, load, retry: () => load(request.cursor) };
}

export function useFollow(
  running: boolean,
  pending: boolean,
  load: () => void,
) {
  const [paused, pause] = useState(false);
  useEffect(() => {
    if (!running || paused || pending) return;
    let timer: number;
    function schedule() {
      window.clearTimeout(timer);
      if (!document.hidden)
        timer = window.setTimeout(() => {
          if (!document.hidden) load();
        }, 4000);
    }
    schedule();
    document.addEventListener("visibilitychange", schedule);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", schedule);
    };
  }, [running, paused, pending, load]);
  return { paused, toggle: () => pause((value) => !value) };
}
