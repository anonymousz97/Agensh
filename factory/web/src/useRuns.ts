import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { readSession, writeSession } from "./browserState";
import type { RunRecord } from "./types";
import type { Page } from "./useWorkspaceData";

export function useRuns(projectId: string) {
  const root = "/projects/" + projectId + "/runs";
  const key = "factory-run:" + projectId;
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [selected, setSelected] = useState(() => readSession(key) ?? "");
  const [error, setError] = useState("");
  const [cursor, setCursor] = useState<string | null>(null);
  const [loadingMore, setMore] = useState(false);
  const version = useRef(0);
  const [reset, resnapshot] = useState(0);
  const paged = useRef(false);
  useEffect(() => {
    writeSession(key, selected);
  }, [selected, key]);
  const refresh = useCallback(async () => {
    const request = ++version.current;
    try {
      const page = await api<Page<RunRecord>>(root + "/page");
      let extra: RunRecord | undefined;
      if (selected && !page.items.some((r) => r.id === selected)) {
        try {
          extra = await api<RunRecord>(root + "/" + selected);
        } catch (err) {
          if (err instanceof ApiError && err.status === 409) {
            if (request === version.current) setSelected("");
          } else throw err;
        }
      }
      if (request !== version.current) return;
      const current = extra ? [...page.items, extra] : page.items;
      setRuns((old) => (paged.current ? mergeRuns(current, old) : current));
      if (!paged.current) setCursor(page.next_cursor);
      setError("");
    } catch (err) {
      if (version.current === request) setError(String(err));
    }
  }, [root, selected]);
  useEffect(() => {
    let active = true,
      timer = 0;
    async function poll(initial = false) {
      if (initial || !document.hidden) await refresh();
      if (active)
        timer = window.setTimeout(
          () => void poll(),
          4100 + Math.random() * 400,
        );
    }
    void poll(true);
    return () => {
      active = false;
      clearTimeout(timer);
      version.current++;
    };
  }, [refresh, reset]);
  async function loadMore() {
    if (!cursor || loadingMore) return;
    setMore(true);
    try {
      const page = await api<Page<RunRecord>>(
        root + "/page?cursor=" + encodeURIComponent(cursor),
      );
      paged.current = true;
      setRuns((old) => mergeRuns(old, page.items));
      setCursor(page.next_cursor);
      setError("");
    } catch (err) {
      if (err instanceof ApiError && err.status === 422) {
        // Keep the selected run. Its detail is resolved alongside the first page.
        paged.current = false;
        setCursor(null);
        resnapshot((previous) => previous + 1);
      } else setError(String(err));
    } finally {
      setMore(false);
    }
  }
  return {
    runs,
    selected,
    setSelected,
    refresh,
    error,
    loadMore: cursor ? loadMore : null,
    loadingMore,
  };
}

function mergeRuns(first: RunRecord[], rest: RunRecord[]) {
  const ids = new Set(first.map((row) => row.id));
  return [...first, ...rest.filter((row) => !ids.has(row.id))];
}
