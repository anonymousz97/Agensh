import { lazy, Suspense, useEffect, useState } from "react";
import { api } from "./api";
import { date, Icon, unavailableSection } from "./components";
import { TaskForm } from "./forms";
import { WorkspaceContext } from "./WorkspaceContext";
import { tabs } from "./navigation";
import { RunBar } from "./RunBar";
import { PlanDialog } from "./WorkPlans";
import { useObserved } from "./useObserved";
import { useSessionHistory } from "./useSessionHistory";
import type {
  Attempt,
  Project,
  Progress,
  System,
  Task,
  RunRecord,
} from "./types";
import {
  AttemptDetail,
  ProgressView,
  TasksView,
  type ViewProps,
} from "./Views";
import { useWorkspaceData } from "./useWorkspaceData";
import { useRuns } from "./useRuns";

const GitView = lazy(() =>
  import("./GitViews")
    .then(({ GitView }) => ({ default: GitView }))
    .catch(() => unavailableSection("Git tree")),
);
const ConflictsView = lazy(() =>
  import("./GitViews")
    .then(({ ConflictsView }) => ({ default: ConflictsView }))
    .catch(() => unavailableSection("Conflicts")),
);
const SessionsView = lazy(() =>
  import("./SessionsView")
    .then(({ SessionsView }) => ({ default: SessionsView }))
    .catch(() => unavailableSection("lịch sử phiên")),
);

const UsageView = lazy(() =>
  import("./UsageView")
    .then(({ UsageView }) => ({ default: UsageView }))
    .catch(() => unavailableSection("báo cáo Token burn")),
);

const AgentsView = lazy(() =>
  import("./AgentsView")
    .then(({ AgentsView }) => ({ default: AgentsView }))
    .catch(() => ({
      default: () => (
        <p role="alert" className="banner error">
          Chưa tải được giao diện agent.{" "}
          <button onClick={() => location.reload()}>Tải lại trang</button>
        </p>
      ),
    })),
);

type ShellProps = {
  context: HTMLElement | null;
  target: { project: string; task: string } | null;
  clearTarget: () => void;
};

function Content({
  context,
  target,
  clearTarget,
  project,
  tab,
  system,
  run,
  runs,
  refreshRuns,
  onAnswer,
}: {
  project: Project;
  tab: string;
  system: System | null;
  run: RunRecord | null;
  runs: RunRecord[];
  refreshRuns: () => Promise<void>;
  onAnswer: (id: string) => void;
} & ShellProps) {
  const {
    data,
    loaded,
    at: refreshed,
    refresh,
    filter,
    filterBy,
    locate,
    search,
    searchBy,
    pager,
    usageFilter,
    setUsageFilter,
    error: readError,
  } = useWorkspaceData(project.id, run?.id, tab);
  // The backlog pipeline counts the whole project. Links to Progress must
  // show the same scope as their destination, including a selected run.
  const scoped = useObserved<Progress>(
    tab !== "progress" && (tab === "tasks" ? !!run : !!context)
      ? "/projects/" +
          project.id +
          "/progress" +
          (run ? "?run_id=" + run.id : "")
      : "",
    system?.observed_at ?? 0,
  );
  const summary =
    tab === "progress" || (tab === "tasks" && !run)
      ? data.progress
      : scoped.data;
  const [issue, setError] = useState("");
  const error = issue || readError;
  const [busy, setBusy] = useState(false);
  const [plan, setPlan] = useState<string | null>(null);
  const [form, setForm] = useState<Task | true | null>(null);
  const [detail, setDetail] = useState<{
    id: string;
    preview?: Attempt;
  } | null>(null);
  const history = useSessionHistory(project.id, run?.id, tab === "sessions");
  const at = tab === "sessions" ? history.at : refreshed;
  const stale = readError || (tab === "sessions" && history.error);
  useEffect(() => {
    setError("");
    setForm(null);
    setPlan(null);
    setDetail(null);
  }, [tab]);
  // The keyed dialog owns its reads. Opening it must not start a workspace
  // refresh or compete with the lock used for mutations.
  function inspect(item: Attempt | string) {
    setError("");
    setDetail(
      typeof item === "string" ? { id: item } : { id: item.id, preview: item },
    );
  }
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
    inspect,
    edit: setForm,
    openPlan: setPlan,
  };
  const views: Record<string, React.ComponentType<ViewProps>> = {
    progress: ProgressView,
    git: GitView,
    conflicts: ConflictsView,
  };
  const View = views[tab];
  const navigation = (pager.next || pager.previous) && (
    <div className="page-navigation">
      <button
        disabled={!pager.previous || pager.pending}
        onClick={pager.previous}
      >
        ← Trang trước
      </button>
      <span>Trang {pager.page}</span>
      <button disabled={!pager.next || pager.pending} onClick={pager.next}>
        Trang tiếp →
      </button>
    </div>
  );
  return (
    <>
      {context && (
        <WorkspaceContext
          {...props}
          outlet={context}
          summary={summary}
          tab={tab}
          stale={!!stale}
        />
      )}
      <div className="workspace-toolbar">
        <small className={stale ? "warning" : undefined}>
          {stale ? "Chưa cập nhật" : "Cập nhật"} ·{" "}
          {at ? date(at) : stale ? "—" : "đang tải…"}
        </small>
        <div>
          {busy && <span role="status">Đang xử lý…</span>}
          <button
            onClick={() => {
              setError("");
              void refresh();
              if (tab === "sessions") void history.refresh();
            }}
            disabled={busy || (tab === "sessions" && !!history.pending)}
            aria-label="Làm mới dữ liệu"
            title="Làm mới dữ liệu"
            className="icon-button"
          >
            <Icon name="refresh" />
          </button>
          {tab === "tasks" && project.role !== "viewer" && (
            <>
              <button onClick={() => setPlan("new")}>Giao việc lớn</button>
              <button className="primary" onClick={() => setForm(true)}>
                <Icon name="plus" /> Tạo công việc
              </button>
            </>
          )}
        </div>
      </div>
      {error && (
        <div className="banner error" role="alert">
          {error}
          {readError && pager.previous && (
            <button onClick={pager.first}>Đọc lại từ đầu</button>
          )}
        </div>
      )}
      {tab === "sessions" ? (
        <Suspense fallback={<p role="status">Đang tải phiên…</p>}>
          <SessionsView
            {...props}
            history={history}
            capacity={readError ? null : data.capacity}
          />
        </Suspense>
      ) : tab === "usage" ? (
        <Suspense fallback={<p role="status">Đang tải báo cáo…</p>}>
          <UsageView
            {...props}
            refresh={refresh}
            selection={usageFilter}
            select={setUsageFilter}
            error={readError}
          />
        </Suspense>
      ) : tab === "tasks" ? (
        <TasksView
          {...props}
          refresh={refresh}
          runs={runs}
          navigation={navigation}
          busy={busy}
          summary={summary}
          showPlans={!context}
          locate={locate}
          target={target}
          clearTarget={clearTarget}
          create={project.role !== "viewer" ? () => setForm(true) : undefined}
          filter={filter}
          filterBy={filterBy}
          search={search}
          searchBy={searchBy}
          loaded={loaded}
          readError={readError}
        />
      ) : !loaded && readError ? (
        <p>Dữ liệu tạm thời không khả dụng.</p>
      ) : !loaded ? (
        <div
          className="skeleton"
          role="status"
          aria-label="Đang tải dữ liệu dự án"
        />
      ) : tab === "agents" && data.agents ? (
        <Suspense fallback={<p role="status">Đang tải cấu hình agent…</p>}>
          <AgentsView
            settings={data.agents}
            observed={refreshed ?? 0}
            inspect={inspect}
            run={run}
            project={project}
            refresh={refresh}
            stale={!!readError}
          />
        </Suspense>
      ) : (
        <Suspense fallback={<p role="status">Đang tải màn hình…</p>}>
          <View {...props} />
        </Suspense>
      )}
      {tab === "progress" && navigation}
      {plan && (
        <PlanDialog
          key={plan}
          id={plan}
          project={project}
          selected={run}
          runs={runs}
          maxWorkers={system?.max_workers ?? 1}
          refreshRuns={refreshRuns}
          open={setPlan}
          close={() => setPlan(null)}
          observed={at ?? 0}
          onAnswer={onAnswer}
          refresh={tab === "sessions" ? history.refresh : refresh}
          inspect={(id) => {
            setPlan(null);
            inspect(id);
          }}
        />
      )}
      {form && (
        <TaskForm
          run={run}
          project={project}
          tasks={data.tasks}
          item={form === true ? undefined : form}
          close={() => setForm(null)}
          saved={() => {
            if (form === true && (pager.page > 1 || filter !== "all" || search))
              locate("");
            else void refresh();
          }}
        />
      )}
      {detail && (
        <AttemptDetail
          key={detail.id}
          busy={busy}
          error={error}
          id={detail.id}
          initial={detail.preview}
          task={
            tab === "tasks" && !readError
              ? data.tasks.find((task) => task.delivery?.id === detail.id)
              : undefined
          }
          run={run}
          runs={runs}
          openPlan={(id) => {
            setDetail(null);
            setPlan(id);
          }}
          inspect={(next) =>
            setDetail((current) =>
              current === detail ? { id: next.id, preview: next } : current,
            )
          }
          project={project}
          close={() =>
            setDetail((current) => (current === detail ? null : current))
          }
          action={action}
        />
      )}
    </>
  );
}

export function Workspace(
  props: {
    project: Project;
    tab: string;
    system: System | null;
    onAnswer: (id: string) => void;
  } & ShellProps,
) {
  const { runs, selected, setSelected, refresh, error, loadMore, loadingMore } =
    useRuns(props.project.id);
  const run = runs.find((r) => r.id === selected) ?? null;
  return (
    <div
      className={
        "workspace" + (!selected && props.tab !== "agents" ? " all-runs" : "")
      }
    >
      <div className="workspace-title">
        <h1>{tabs.find((t) => t.id === props.tab)?.title}</h1>
        {props.tab !== "agents" && (
          <RunBar
            project={props.project}
            runs={runs}
            loadMore={loadMore}
            loadingMore={loadingMore}
            selected={selected}
            select={setSelected}
            refresh={refresh}
            system={props.system}
          />
        )}
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {selected && !run ? (
        <p role="status">Đang tải run đã chọn…</p>
      ) : (
        <Content
          key={run?.id ?? "all"}
          {...props}
          run={run}
          runs={runs}
          refreshRuns={refresh}
        />
      )}
    </div>
  );
}
