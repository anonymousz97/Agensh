import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import type { Attempt, AttemptPage } from "./types";

type Operation = "refresh" | "more";
type History = {
  items: Attempt[];
  nextCursor: string | null;
  loaded: boolean;
  pending: Operation | null;
  error: { message: string; operation: Operation } | null;
};
const empty: History = {
  items: [],
  nextCursor: null,
  loaded: false,
  pending: null,
  error: null,
};
const compare = (a: Attempt, b: Attempt) =>
  a.created_at - b.created_at || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);

// Owned by Content (not the tab), so navigation retains the loaded horizon.
export function useSessionHistory(
  projectId: string,
  runId: string | undefined,
  visible: boolean,
) {
  const [history, setHistory] = useState<History>(empty);
  const request = useRef<
    (operation: Operation, poll?: boolean) => Promise<void>
  >(async () => {});

  useEffect(() => {
    let alive = true;
    let current = empty;
    let busy = false;
    let refreshQueued = false;
    const publish = (next: History) => {
      current = next;
      if (alive) setHistory(next);
    };
    publish(empty);
    async function load(operation: Operation, poll = false) {
      if (!alive || (poll && current.error)) return;
      if (busy) {
        // Polls may skip a cycle; an explicit refresh must run after load-more.
        if (!poll && operation === "refresh") refreshQueued = true;
        return;
      }
      if (operation === "more" && (!current.loaded || !current.nextCursor))
        return;
      busy = true;
      const previous = current;
      publish({ ...current, pending: operation, error: null });
      try {
        let cursor = operation === "more" ? previous.nextCursor : null;
        const boundary = previous.items[previous.items.length - 1];
        const fresh: Attempt[] = [];
        // Rewalk from the head to the oldest loaded key, rather than refreshing
        // a fixed page count: new inserts must not evict older active attempts.
        do {
          const params = new URLSearchParams({ limit: "50" });
          if (runId) params.set("run_id", runId);
          if (cursor) params.set("cursor", cursor);
          const page = await api<AttemptPage>(
            `/projects/${projectId}/attempts/page?${params}`,
          );
          if (!alive) return;
          fresh.push(...page.items);
          cursor = page.next_cursor;
          if (
            operation === "more" ||
            !boundary ||
            page.items.some((item) => compare(item, boundary) <= 0)
          )
            break;
        } while (cursor);
        const byId = new Map(previous.items.map((item) => [item.id, item]));
        fresh.forEach((item) => byId.set(item.id, item));
        publish({
          items: [...byId.values()].sort((a, b) => compare(b, a)),
          nextCursor: cursor,
          loaded: true,
          pending: null,
          error: null,
        });
      } catch (error) {
        // Commit the whole refresh together; failed later pages retain the
        // previous rows and cursor, so retry cannot leave a gap in history.
        if (alive)
          publish({
            ...previous,
            pending: null,
            error: { message: String(error), operation },
          });
      } finally {
        busy = false;
        if (alive && refreshQueued) {
          refreshQueued = false;
          await load("refresh");
        }
      }
    }
    request.current = load;
    return () => {
      alive = false;
    };
  }, [projectId, runId]);

  useEffect(() => {
    if (!visible) return;
    void request.current("refresh", true);
    const timer = setInterval(
      () => void request.current("refresh", true),
      4000,
    );
    return () => clearInterval(timer);
  }, [projectId, runId, visible]);

  const refresh = useCallback(() => request.current("refresh"), []);
  const loadMore = useCallback(() => request.current("more"), []);
  const retry = () => request.current(history.error?.operation ?? "refresh");
  return { ...history, refresh, loadMore, retry };
}

export type SessionHistory = ReturnType<typeof useSessionHistory>;
