import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import type { RunRecord } from "./types";
import type { Page } from "./useWorkspaceData";

export function useRuns(projectId: string) {
  const root = "/projects/" + projectId + "/runs";
  const key = "factory-run:" + projectId;
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [selected, setSelected] = useState(
    () => sessionStorage.getItem(key) ?? "",
  );
  const [error, setError] = useState("");
  const [cursor, setCursor] = useState<string | null>(null);
  const [loadingMore, setMore] = useState(false);
  const version = useRef(0);
  const paged = useRef(false);
  useEffect(() => {
    sessionStorage.setItem(key, selected);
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
    void refresh();
    const timer = setInterval(
      () => {
        if (!document.hidden) void refresh();
      },
      4100 + Math.random() * 400,
    );
    return () => {
      clearInterval(timer);
      version.current++;
    };
  }, [refresh]);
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
      setError(String(err));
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
