import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { date } from "./components";
import { TaskForm } from "./forms";
import { RunBar } from "./RunBar";
import { ConflictsView, GitView } from "./GitViews";
import { SessionsView } from "./SessionsView";
import { useSessionHistory } from "./useSessionHistory";
import type { Attempt, Data, Project, System, Task, RunRecord } from "./types";
import {
  AttemptDetail,
  ProgressView,
  TasksView,
  UsageView,
  type ViewProps,
} from "./Views";
const blank: Data = {
  tasks: [],
  attempts: [],
  events: [],
  conflicts: [],
  git: null,
  usage: null,
  progress: null,
};

function Content({
  project,
  tab,
  system,
  run,
}: {
  project: Project;
  tab: string;
  system: System | null;
  run: RunRecord | null;
}) {
  const [data, setData] = useState<Data>(blank);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [at, setAt] = useState<number | null>(null);
  const mounted = useRef(true);
  const [form, setForm] = useState<Task | true | null>(null);
  const [detail, setDetail] = useState<Attempt | null>(null);
  const history = useSessionHistory(project.id, run?.id, tab === "sessions");
  const loading = useRef(false);
  const refresh = useCallback(async () => {
    if (loading.current) return;
    loading.current = true;
    const endpoints = [
      "tasks",
      "attempts",
      "events",
      "conflicts",
      "git",
      "usage",
      "progress",
    ] as const;
    try {
      const results = await Promise.allSettled(
        endpoints.map((endpoint) =>
          api(
            `/projects/${project.id}/${endpoint}${run && ["attempts", "events", "usage", "progress"].includes(endpoint) ? `?run_id=${run.id}` : ""}`,
          ),
        ),
      );
      if (!mounted.current) return;
      const failures: string[] = [];
      const values: Partial<Data> = {};
      results.forEach((r, i) => {
        if (r.status === "fulfilled")
          Object.assign(values, { [endpoints[i]]: r.value });
        else failures.push(`${endpoints[i]}: ${String(r.reason)}`);
      });
      setData((old) => ({ ...old, ...values }));
      setError(failures.join(" · "));
      setLoaded(true);
      setAt(Date.now() / 1000);
    } finally {
      loading.current = false;
    }
  }, [project.id, run?.id]);
  useEffect(() => {
    mounted.current = true;
    refresh();
    const id = setInterval(refresh, 4000);
    return () => {
      mounted.current = false;
      clearInterval(id);
    };
  }, [refresh]);
  async function action(work: () => Promise<unknown>) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await work();
      await refresh();
      if (tab === "sessions") await history.refresh();
    } catch (error) {
      setError(String(error));
    } finally {
      setBusy(false);
    }
  }
  const props: ViewProps = {
    project,
    run,
    data,
    system,
    action,
    inspect: setDetail,
    edit: setForm,
  };
  const views: Record<string, React.ComponentType<ViewProps>> = {
    tasks: TasksView,
    progress: ProgressView,
    git: GitView,
    usage: UsageView,
    conflicts: ConflictsView,
  };
  const View = views[tab];
  return (
    <>
      <div className="workspace-toolbar">
        <span>
          <span className="source-dot" /> FACTORY STATE{" "}
          <small>· {at ? date(at) : "đang tải…"}</small>
        </span>
        <div>
          {busy && <span role="status">Đang xử lý…</span>}
          <button
            onClick={() => {
              void refresh();
              if (tab === "sessions") void history.refresh();
            }}
            disabled={busy || (tab === "sessions" && !!history.pending)}
            aria-label="Làm mới dữ liệu"
          >
            ↻ Làm mới
          </button>
          {tab === "tasks" && project.role !== "viewer" && (
            <button className="primary" onClick={() => setForm(true)}>
              ＋ Tạo công việc
            </button>
          )}
        </div>
      </div>
      {error && (
        <div className="banner error" role="alert">
          {error}
        </div>
      )}
      {tab === "sessions" ? (
        <SessionsView {...props} history={history} />
      ) : !loaded ? (
        <div
          className="skeleton"
          role="status"
          aria-label="Đang tải dữ liệu dự án"
        />
      ) : (
        <View {...props} />
      )}
      {form && (
        <TaskForm
          project={project}
          tasks={data.tasks}
          item={form === true ? undefined : form}
          close={() => setForm(null)}
          saved={refresh}
        />
      )}
      {detail && (
        <AttemptDetail
          key={detail.id}
          busy={busy}
          error={error}
          item={
            (tab === "sessions" ? history.items : data.attempts).find(
              (a) => a.id === detail.id,
            ) ?? detail
          }
          project={project}
          close={() => setDetail(null)}
          action={action}
        />
      )}
    </>
  );
}

export function Workspace(props: {
  project: Project;
  tab: string;
  system: System | null;
}) {
  const [runs, setRuns] = useState<RunRecord[]>([]),
    [selected, setSelected] = useState(
      () => sessionStorage.getItem(`factory-run:${props.project.id}`) ?? "",
    ),
    [error, setError] = useState("");
  const refresh = useCallback(async () => {
    try {
      const values = await api<RunRecord[]>(
        `/projects/${props.project.id}/runs`,
      );
      setRuns(values);
      setSelected((id) => (values.some((run) => run.id === id) ? id : ""));
      setError("");
    } catch (error) {
      setError(String(error));
    }
  }, [props.project.id]);
  useEffect(() => {
    sessionStorage.setItem(`factory-run:${props.project.id}`, selected);
  }, [props.project.id, selected]);
  useEffect(() => {
    let mounted = true;
    const poll = () => {
      if (mounted) refresh();
    };
    poll();
    const id = setInterval(poll, 4000);
    return () => {
      mounted = false;
      clearInterval(id);
    };
  }, [refresh]);
  const run = runs.find((r) => r.id === selected) ?? null;
  return (
    <>
      <RunBar
        project={props.project}
        runs={runs}
        selected={selected}
        select={setSelected}
        refresh={refresh}
        system={props.system}
      />
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <Content key={run?.id ?? "all"} {...props} run={run} />
    </>
  );
}
