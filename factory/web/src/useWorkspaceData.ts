import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import type { AgentSettings } from "./agents";
import type {
  Data,
  Task,
  Progress,
  GitData,
  Usage,
  Budget,
  Capacity,
  ConflictSummary,
} from "./types";

export type Page<T> = { items: T[]; next_cursor: string | null };
export type UsageFilter = { minutes: number; attempt: string };
const defaultUsage: UsageFilter = { minutes: 0, attempt: "" };
type Snapshot = {
  context: string;
  scope: string;
  data: Data;
  at: number;
  next: string | null;
};
const blank: Data = {
  tasks: [],
  attempts: [],
  conflicts: null,
  git: null,
  usage: null,
  budget: null,
  capacity: null,
  progress: null,
};

async function load(
  project: string,
  run: string | undefined,
  tab: string,
  cursor: string,
  filter: string,
  search: string,
  usage: UsageFilter,
) {
  const root = "/projects/" + project + "/";
  const data = { ...blank };
  let next: string | null = null;
  const params = new URLSearchParams({ limit: "50" });
  if (cursor) params.set("cursor", cursor);
  const scoped = run ? "?run_id=" + run : "";
  switch (tab) {
    case "tasks": {
      params.set("with_delivery", "true");
      params.set("deliverables_only", "true");
      params.set("with_agent", "true");
      if (run) params.set("agent_run_id", run);
      if (filter !== "all") params.set("status", filter);
      if (search) params.set("search", search);
      const [page, progress, plans] = await Promise.all([
        api<Page<Task>>(root + "tasks/page?" + params),
        api<Progress>(root + "progress"),
        api<NonNullable<Data["plans"]>>(root + "plans" + scoped),
      ]);
      data.plans = plans;
      // Match the Progress view for historical rows missing acceptance evidence.
      data.tasks = page.items.map((task) =>
        task.status === "done" && !task.accepted_attempt_id
          ? { ...task, status: "unverified" }
          : task,
      );
      data.progress = progress;
      next = page.next_cursor;
      break;
    }
    case "agents":
      data.agents = await api<AgentSettings>(root + "agents");
      break;
    case "progress":
      data.progress = await api<Progress>(root + "progress" + scoped);
      break;
    case "sessions":
      data.capacity = await api<Capacity>(root + "capacity" + scoped);
      break;
    case "git":
      data.git = await api<GitData>(root + "git");
      break;
    case "conflicts":
      data.conflicts = await api<ConflictSummary>(root + "conflicts/summary");
      break;
    case "usage": {
      const query = new URLSearchParams({
        window_minutes: String(usage.minutes),
        include_efficiency: "true",
      });
      if (run) query.set("run_id", run);
      if (usage.attempt) query.set("attempt_id", usage.attempt);
      [data.usage, data.budget] = await Promise.all([
        api<Usage>(root + "usage?" + query),
        api<Budget>(root + "budget" + scoped),
      ]);
      break;
    }
  }
  return { data, next };
}

export function useWorkspaceData(
  project: string,
  run: string | undefined,
  tab: string,
) {
  const [selection, setSelection] = useState({
    tab,
    filter: "all",
    search: "",
    trail: [] as string[],
  });
  const { trail, filter, search } =
    selection.tab === tab
      ? selection
      : { filter: "all", search: "", trail: [] as string[] };
  const cursor = trail.at(-1) ?? "";
  const [usageFilter, setUsageFilter] = useState(defaultUsage);
  const usage = tab === "usage" ? usageFilter : defaultUsage;
  const context = JSON.stringify([project, run, tab]);
  const scope = JSON.stringify([context, cursor, filter, search, usage]);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [failure, setFailure] = useState({ scope: "", message: "" });
  const request = useRef(async () => {});
  const [pending, setPending] = useState(false);
  const current = snapshot?.scope === scope ? snapshot : null;
  useEffect(() => {
    let active = true,
      busy = false,
      again = false;
    async function refresh(poll = false) {
      if (!active || (poll && document.hidden)) return;
      if (busy) {
        if (!poll) again = true;
        return;
      }
      busy = true;
      setPending(true);
      try {
        const result = await load(
          project,
          run,
          tab,
          cursor,
          filter,
          search,
          usage,
        );
        if (active) {
          setSnapshot({ ...result, context, scope, at: Date.now() / 1000 });
          setFailure({ scope, message: "" });
        }
      } catch (error) {
        if (active) setFailure({ scope, message: String(error) });
      } finally {
        busy = false;
        if (active) setPending(false);
        if (active && again) {
          again = false;
          await refresh();
        }
      }
    }
    request.current = refresh;
    void refresh();
    const timer = setInterval(
      () => void refresh(true),
      3900 + Math.random() * 400,
    );
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [project, run, tab, cursor, filter, search, context, scope, usage]);
  const refresh = useCallback(() => request.current(), []);
  const next = current?.next;
  // Keep the project overview in place while loading a different task page.
  const taskOverview =
    tab === "tasks" && snapshot?.context === context
      ? { plans: snapshot.data.plans, progress: snapshot.data.progress }
      : {};
  return {
    data: current?.data ?? { ...blank, ...taskOverview },
    at: current?.at,
    loaded: !!current,
    error: failure.scope === scope ? failure.message : "",
    refresh,
    filter,
    search,
    usageFilter,
    setUsageFilter,
    locate: useCallback(
      (id: string) =>
        setSelection({ tab: "tasks", filter: "all", search: id, trail: [] }),
      [],
    ),
    filterBy: (filter: string) =>
      setSelection({ tab, filter, search, trail: [] }),
    searchBy: (search: string) =>
      setSelection({ tab, filter, search, trail: [] }),
    pager: {
      page: trail.length + 1,
      pending,
      next: next
        ? () => setSelection({ tab, filter, search, trail: [...trail, next] })
        : undefined,
      previous: trail.length
        ? () => setSelection({ tab, filter, search, trail: trail.slice(0, -1) })
        : undefined,
      first: () => setSelection({ tab, filter, search, trail: [] }),
    },
  };
}
