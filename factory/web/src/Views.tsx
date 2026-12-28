import {
  type ReactNode,
  lazy,
  Suspense,
  useEffect,
  useRef,
  useState,
} from "react";
import { DiffText, gitLink, readPatch } from "./PinnedDiff";
import { EvidencePanel, useEvidence } from "./EvidencePanel";
import { taskQuery } from "./navigation";
import { usePreference } from "./Appearance";
import { TaskBoard } from "./TaskBoard";
import { DeskPreviews } from "./DeskPreviews";
import { TaskLogs } from "./TaskLogs";
import { PlanList } from "./WorkPlans";
import { Readiness, ScopeNote, ChangeScope, useReadiness } from "./Readiness";
import { roleNames } from "./agents";
import { DeliveryPanel } from "./DeliveryPanel";
import { RetireGitHub } from "./GitHubDelivery";
import { AttemptNavigation, AttemptSummary } from "./AttemptSummary";
import { RepairQuestion, repairLabel } from "./RepairQuestion";
import type { DispatchCommand } from "./types";
import { api, ApiError } from "./api";
import {
  AttemptRecovery,
  awaitingTester,
  retryableTaskStates,
  taskRecovery,
} from "./AttemptRecovery";
import { AssignmentInfo } from "./AssignmentInfo";
import { RouteDialog, type PoolRef } from "./Routing";
import { useObserved } from "./useObserved";
import { providerWait } from "./CapacityPanel";
import { runtimeName } from "./agents";
import {
  Badge,
  Icon,
  Empty,
  Modal,
  short,
  labels,
  focusAttemptTrigger,
  unavailableSection,
} from "./components";
import {
  deliveryNames,
  type Attempt,
  type Data,
  type Project,
  type Progress,
  type System,
  type Task,
  type RunRecord,
} from "./types";

const ProductAcceptance = lazy(() =>
  import("./ProductAcceptance").catch(() =>
    unavailableSection("tiêu chí nghiệm thu"),
  ),
);
const ProposeLesson = lazy(() =>
  import("./Lessons")
    .then((m) => ({ default: m.ProposeLesson }))
    .catch(() => unavailableSection("biểu mẫu đề xuất bài học")),
);
const DeliveryArtifact = lazy(() =>
  import("./DeliveryArtifact").catch(() => unavailableSection("mục bàn giao")),
);

export type ViewProps = {
  project: Project;
  run?: RunRecord | null;
  data: Data;
  system: System | null;
  action: (work: () => Promise<unknown>) => void;
  inspect: (item: Attempt | string) => void;
  edit: (item: Task) => void;
  openPlan: (id: string) => void;
};

const priorities: Record<string, string> = {
  low: "Thấp",
  normal: "Bình thường",
  high: "Cao",
  urgent: "Khẩn cấp",
};

function TaskNote({ task }: { task: Task }) {
  const { criteria } = task;
  const source = task.delivery?.sync_run_name ? task.title : null;
  if (!source && criteria.length <= 90 && !criteria.includes("\n"))
    return <p className="cell-note">{criteria}</p>;
  return (
    <details className="cell-note criteria">
      <summary title={source ? "Tiêu chí nghiệm thu" : undefined}>
        {source ?? (
          <>
            <span>
              {criteria.length > 90 ? criteria.slice(0, 90) + "…" : criteria}
            </span>
            <b>Tiêu chí nghiệm thu</b>
          </>
        )}
      </summary>
      <p>{criteria}</p>
    </details>
  );
}

export function TasksView({
  busy,
  summary,
  navigation,
  showPlans,
  target,
  clearTarget,
  create,
  locate,
  refresh,
  project,
  data,
  system,
  action: submitAction,
  inspect: inspectAttempt,
  edit: editItem,
  openPlan: viewPlan,
  run,
  runs,
  filter,
  filterBy,
  search,
  searchBy,
  loaded,
  readError,
}: ViewProps & {
  refresh: () => Promise<void>;
  runs: RunRecord[];
  navigation: ReactNode;
  busy: boolean;
  summary?: Progress | null;
  showPlans: boolean;
  target: { project: string; task: string } | null;
  clearTarget: () => void;
  create?: () => void;
  locate: (id: string) => void;
  filter: string;
  filterBy: (value: string) => void;
  search: string;
  searchBy: (value: string) => void;
  loaded: boolean;
  readError: string;
}) {
  const [logs, openLogs] = useState<Attempt | null>(null);
  const [routing, setRouting] = useState<{
    task: Task;
    pools: PoolRef[];
  } | null>(null);
  const pools = useObserved<{ pools: PoolRef[] }>(
    project.role === "viewer"
      ? ""
      : "/projects/" + project.id + "/routing?summary=true",
    system?.observed_at ?? 0,
  );
  const [searchText, setSearchText] = useState(search);
  useEffect(() => setSearchText(search), [search]);
  const [layout, chooseLayout] = usePreference("factory.task-layout", [
    "board",
    "list",
  ] as const);
  const board = layout === "board";
  const [picked, pick] = useState<string | null>(null);
  useEffect(() => {
    if (!target || target.project !== project.id) return;
    locate(target.task);
    pick(target.task);
    clearTarget();
  }, [target, project.id, locate, clearTarget]);
  const [verification, chooseVerification] = useState<Record<string, boolean>>(
    {},
  );
  const searchInput = useRef<HTMLInputElement>(null);
  const tasks = data.tasks;
  const selected = tasks.find((t) => t.id === picked);
  const preview = useReadiness(project, run, system?.observed_at);
  const mirror = preview.data?.git.mirror_sha;
  const codex =
    system?.codex_available == null
      ? "Chưa xác nhận Codex trên worker"
      : system.codex_available
        ? `Codex sẵn sàng · ${system.codex_version}`
        : "Codex chưa sẵn sàng · Kiểm tra cài đặt và đăng nhập trên worker";
  function inspect(attempt: Attempt | string) {
    pick(null);
    inspectAttempt(attempt);
  }
  function edit(task: Task) {
    pick(null);
    editItem(task);
  }
  function openPlan(id: string) {
    pick(null);
    viewPlan(id);
  }
  function action(work: () => Promise<unknown>) {
    submitAction(() => {
      pick(null);
      return work();
    });
  }
  function renderTask(task: Task, single = false) {
    const Row = single ? "div" : "tr";
    const Cell = single ? "div" : "td";
    const attempt = task.delivery && {
      ...task.delivery,
      task_title: task.title,
    };
    const {
      savedCommit,
      waitingForTester,
      requirementsChanged,
      testerRecovery,
      unavailable,
      testerAction,
    } = taskRecovery(project, task, runs, run);
    const editable =
      project.role !== "viewer" &&
      !task.plan_id &&
      attempt?.runtime !== "sync" &&
      ["backlog", "ready", ...retryableTaskStates].includes(task.status);
    const ready = editable && !testerRecovery;
    const blocked =
      busy ||
      !!readError ||
      !mirror ||
      !!task.blocked_by?.length ||
      (project.require_pr && !run) ||
      (run?.delivery !== "local" && run?.runtime === "checks");
    return (
      <Row key={task.id}>
        <Cell>
          <div className="task-heading">
            {!single && <small className="mono">{short(task.id)}</small>}
            {single || (!ready && !attempt) ? (
              <strong>{attempt?.sync_run_name ?? task.title}</strong>
            ) : (
              <button
                className="text-button task-title"
                onClickCapture={attempt ? focusAttemptTrigger : undefined}
                onClick={() => (attempt ? inspect(attempt) : edit(task))}
              >
                {attempt?.sync_run_name ?? task.title}
              </button>
            )}
          </div>
          {single ? (
            <>
              {attempt?.sync_run_name && <small>{task.title}</small>}
              {task.description && <p>{task.description}</p>}
              <h3>Tiêu chí nghiệm thu</h3>
              <p>{task.criteria}</p>
            </>
          ) : (
            <TaskNote task={task} />
          )}
          <ScopeNote checks={task.check_advice} />
          {task.plan_id && (
            <button
              className="text-button plan-ref"
              onClick={() => openPlan(task.plan_id!)}
            >
              Bước {task.plan_step} ·{" "}
              {task.status === "question" ? "Trả lời agent" : "Xem kế hoạch"}
            </button>
          )}
          {task.dependencies.length > 0 && (
            <small>
              {task.dependencies.length} phụ thuộc{" "}
              {task.blocked_by
                ? task.blocked_by.length
                  ? "· chưa đạt"
                  : "· đã đạt"
                : "· chưa xác định"}
            </small>
          )}
        </Cell>
        <Cell>
          {task.plan_id && !attempt ? (
            <small>
              {roleNames[task.agent?.role ?? ""] ?? "Theo vai trò"} · Theo kế
              hoạch
            </small>
          ) : task.assignment &&
            !waitingForTester &&
            attempt?.runtime !== "sync" ? (
            <AssignmentInfo value={task.assignment} preview />
          ) : (
            attempt && <AssignmentInfo value={attempt} />
          )}
        </Cell>
        <Cell>
          <span className={`priority ${task.priority}`}>
            {priorities[task.priority] ?? task.priority}
          </span>
        </Cell>
        <Cell>
          <Badge
            status={
              waitingForTester
                ? "tester_pending"
                : task.status === "failed" && attempt?.status === "rejected"
                  ? "rejected"
                  : task.status
            }
          />
          {waitingForTester && (
            <small>
              Đã lưu commit{" "}
              <code title={savedCommit ?? undefined}>{short(savedCommit)}</code>{" "}
              · Kiểm thử đã đạt
            </small>
          )}
          {requirementsChanged && (
            <small>
              Phiên bản công việc đã đổi.
              {project.role !== "viewer" && " Cần làm lại từ nhánh gốc."}
            </small>
          )}
          {unavailable && <small>{unavailable}</small>}
          {attempt && providerWait(attempt) && (
            <small>{providerWait(attempt)}</small>
          )}
          {attempt?.recovery && (
            <small>Đã tự giao lại {attempt.recovery.round}/2</small>
          )}
          {attempt?.flow?.kind === "qa" && <small>Tester độc lập</small>}
          {attempt?.flow?.kind === "qa_fix" && (
            <small>
              {attempt.flow.continued
                ? "Tiếp tục theo chỉ dẫn"
                : `Tự sửa ${attempt.flow.round}/2`}
            </small>
          )}
          {attempt?.repair && (
            <small>
              {repairLabel(
                attempt.repair,
                task.status,
                task.status === "question" && !!attempt.head_sha,
              )}
            </small>
          )}
        </Cell>
        <Cell>
          {single && ready && (
            <section
              className="task-destination"
              aria-label="Phạm vi giao việc"
            >
              <div>
                <Icon name="folder" />
                <strong>{project.name}</strong> ·{" "}
                {run?.name ?? "Giao trực tiếp"}
              </div>
              {run?.delivery === "github" ? (
                <p className="warning">
                  Worker có thể đẩy nhánh và mở PR tới{" "}
                  {run.github_config?.repo ?? "GitHub.com"}.
                </p>
              ) : (
                <span>
                  {!run && project.require_pr
                    ? "Dự án yêu cầu run bàn giao qua PR."
                    : deliveryNames[run?.delivery ?? "local"]}
                </span>
              )}
              <Readiness state={preview} />
              {busy && <p role="status">Đang xử lý lệnh trước…</p>}
            </section>
          )}
          <div className="row-actions">
            {task.plan_id && !attempt && (
              <small>
                {task.blocked_by?.length ? "Chờ bước trước" : "Chờ tự giao"}
              </small>
            )}
            {attempt?.runtime === "sync" && task.status === "failed" && (
              <a href="#/git">Đồng bộ lại ở Git tree</a>
            )}
            {editable && (single || attempt) && (
              <button onClick={() => edit(task)}>Sửa công việc</button>
            )}
            {ready && (
              <>
                <button
                  disabled={
                    blocked ||
                    (!!run &&
                      (run.runtime !== "checks" ||
                        ["stopping", "stopped", "failed", "blocked"].includes(
                          run.state,
                        )))
                  }
                  onClick={() =>
                    action(() =>
                      api(`/projects/${project.id}/tasks/${task.id}/dispatch`, {
                        version: task.version,
                        runtime: "checks",
                        expected_base_sha: mirror,
                        run_id: run?.id ?? null,
                        idempotency_key: crypto.randomUUID(),
                      }),
                    )
                  }
                >
                  Kiểm tra baseline
                </button>
                {!!pools.data?.pools.length && (
                  <button
                    disabled={busy || !!task.blocked_by?.length || !!readError}
                    onClickCapture={focusAttemptTrigger}
                    onClick={() => {
                      pick(null);
                      setRouting({
                        task,
                        pools: pools.data!.pools,
                      });
                    }}
                  >
                    Chọn run theo quỹ
                  </button>
                )}
                {!run && !project.require_pr && (
                  <label className="form-check">
                    <input
                      type="checkbox"
                      checked={verification[task.id] ?? true}
                      onChange={(e) =>
                        chooseVerification({
                          ...verification,
                          [task.id]: e.target.checked,
                        })
                      }
                    />
                    <span>Thêm Tester · Dùng token</span>
                  </label>
                )}
                <button
                  className="dispatch"
                  disabled={
                    blocked ||
                    !!task.assignment?.error ||
                    (!run && !system?.codex_available) ||
                    (!!run &&
                      ["stopping", "stopped", "failed", "blocked"].includes(
                        run.state,
                      ))
                  }
                  onClick={() =>
                    action(() =>
                      api(`/projects/${project.id}/tasks/${task.id}/dispatch`, {
                        version: task.version,
                        runtime: run?.runtime ?? "codex",
                        independent_qa:
                          !run &&
                          !project.require_pr &&
                          (verification[task.id] ?? true),
                        expected_base_sha: mirror,
                        agent_revision:
                          task.assignment?.agent_profile?.revision,
                        run_id: run?.id ?? null,
                        idempotency_key: crypto.randomUUID(),
                      }),
                    )
                  }
                >
                  {run
                    ? `Giao vào run · ${runtimeName(run.runtime)}`
                    : "Giao Codex ↗"}
                </button>
              </>
            )}
            {attempt && (
              <button
                className={testerAction ? "dispatch" : undefined}
                onClickCapture={focusAttemptTrigger}
                onClick={() => inspect(attempt)}
              >
                {testerAction ?? "Xem attempt"}
              </button>
            )}
            {attempt && project.role === "owner" && (
              <button
                className="logs-trigger"
                onClickCapture={focusAttemptTrigger}
                onClick={() => {
                  pick(null);
                  openLogs(attempt);
                }}
              >
                Logs
              </button>
            )}
          </div>
        </Cell>
      </Row>
    );
  }

  const groups = ["backlog", "assigned", "running", "review", "done"];
  const pipeline = [...groups];
  if (data.progress?.counts.staged) pipeline.splice(3, 0, "staged");
  return (
    <>
      {!board && (
        <div
          className={pipeline.length > 5 ? "pipeline has-staged" : "pipeline"}
        >
          {pipeline.map((status, i) => (
            <div key={status}>
              <span className="step-index">0{i + 1}</span>
              <Badge status={status} />
              <strong>
                {data.progress ? (data.progress.counts[status] ?? 0) : "—"}
              </strong>
            </div>
          ))}
        </div>
      )}
      {run?.quota_pool_id && (
        <p className="footnote">
          Lượt agent trong run này dùng quỹ{" "}
          <b>
            {pools.data?.pools.find((p) => p.id === run.quota_pool_id)?.name ??
              short(run.quota_pool_id)}
          </b>
          , kể cả khi giao trực tiếp.
        </p>
      )}
      {showPlans && <PlanList rows={data.plans ?? []} open={openPlan} />}
      <div className="task-workbar">
        <div className="layout-switch" role="group" aria-label="Cách hiển thị">
          <button
            aria-label="Bảng Kanban"
            title="Bảng Kanban"
            aria-pressed={board}
            onClick={() => chooseLayout("board")}
          >
            <Icon name="board" />
            <span>Bảng</span>
          </button>
          <button
            aria-label="Danh sách"
            title="Danh sách"
            aria-pressed={!board}
            onClick={() => chooseLayout("list")}
          >
            <Icon name="list" />
            <span>Danh sách</span>
          </button>
        </div>
        <Readiness state={preview} inspect={inspect} />
        <form
          className="task-filters"
          role="search"
          aria-label="Danh sách công việc"
          onSubmit={(e) => {
            e.preventDefault();
            const query = taskQuery(searchText);
            setSearchText(query);
            searchBy(query);
          }}
        >
          <div className="task-search">
            <input
              ref={searchInput}
              type="search"
              aria-label="Tìm công việc theo tiêu đề hoặc mã ngắn"
              placeholder="Tên hoặc mã"
              value={searchText}
              maxLength={200}
              onChange={(e) => {
                setSearchText(e.target.value);
                if (!e.target.value && search) searchBy("");
              }}
            />
            <button type="submit" title="Tìm" aria-label="Tìm">
              <Icon name="search" />
            </button>
            <button
              type="button"
              aria-label="Xóa tìm kiếm"
              title="Xóa tìm kiếm"
              hidden={!searchText && !search}
              disabled={!searchText && !search}
              onClick={() => {
                setSearchText("");
                searchBy("");
                searchInput.current?.focus();
              }}
            >
              Xóa tìm kiếm
            </button>
          </div>
          <select
            aria-label="Lọc trạng thái task"
            value={filter}
            onChange={(e) => filterBy(e.target.value)}
          >
            <option value="all">Tất cả trạng thái</option>
            {[
              ...groups,
              "staged",
              "question",
              "failed",
              "cancelled",
              "blocked",
            ].map((s) => (
              <option key={s} value={s}>
                {retryableTaskStates.includes(s)
                  ? `${labels[s]} / Chờ Tester`
                  : (labels[s] ?? s)}
              </option>
            ))}
          </select>
        </form>
      </div>
      <section
        className={board ? "kanban-area" : "panel list-area"}
        aria-label="Công việc trên trang"
      >
        {!loaded ? (
          readError ? (
            <p>Dữ liệu tạm thời không khả dụng.</p>
          ) : (
            <p role="status">Đang tải danh sách công việc…</p>
          )
        ) : !tasks.length && search ? (
          <div role="status">
            <Empty title="Không tìm thấy công việc phù hợp">
              Thử từ khóa khác, đổi trạng thái hoặc xóa tìm kiếm.
            </Empty>
          </div>
        ) : board ? (
          <TaskBoard
            tasks={tasks}
            project={project}
            run={run}
            inspect={inspect}
            edit={edit}
            openPlan={openPlan}
            onDetails={(task) => pick(task.id)}
            onCreate={create}
          />
        ) : !tasks.length ? (
          <Empty title="Chưa có công việc trong mục này">
            Tạo task với tiêu chí nghiệm thu để bắt đầu dây chuyền.
          </Empty>
        ) : (
          <div
            tabIndex={0}
            className="table-scroll"
            role="region"
            aria-label="Bảng công việc"
          >
            <table className="task-table">
              <thead>
                <tr>
                  <th>Công việc</th>
                  <th>Agent / Model</th>
                  <th>Ưu tiên</th>
                  <th>Trạng thái</th>
                  <th>Thực thi</th>
                </tr>
              </thead>
              <tbody>{tasks.map((task) => renderTask(task))}</tbody>
            </table>
          </div>
        )}
      </section>
      {navigation}
      {board && loaded && !readError && (
        <DeskPreviews
          project={project}
          run={run}
          data={data}
          progress={summary}
          mirror={mirror}
        />
      )}
      {picked && (
        <Modal title={"Công việc " + short(picked)} close={() => pick(null)}>
          <div className="task-sheet">
            {readError ? (
              <p role="alert">Chưa thể kiểm tra dữ liệu mới nhất.</p>
            ) : !loaded ? (
              <p role="status">Đang tải công việc…</p>
            ) : !selected ? (
              <p>Công việc không còn trong trang này.</p>
            ) : (
              renderTask(selected, true)
            )}
          </div>
        </Modal>
      )}
      {logs && project.role === "owner" && (
        <Modal title="Nhật ký công việc" close={() => openLogs(null)}>
          <div className="detail">
            <TaskLogs project={project} item={logs} />
          </div>
        </Modal>
      )}
      {pools.error && (
        <p role="alert" className="warning">
          Chưa đọc được quỹ token.{" "}
          <button onClick={() => pools.reload()}>Thử lại</button>
        </p>
      )}
      {routing && project.role !== "viewer" && (
        <RouteDialog
          project={project}
          task={routing.task}
          pools={routing.pools}
          stale={!!readError || !!pools.error}
          close={() => setRouting(null)}
          done={() => {
            setRouting(null);
            void refresh();
          }}
        />
      )}
      <details className="dispatch-note">
        <summary>{run ? "Phạm vi giao việc" : codex}</summary>
        <p className="footnote">
          {!run && (
            <>
              Để dùng Antigravity, chọn <strong>Tạo run</strong> rồi chọn
              profile và model.{" "}
            </>
          )}
          Kiểm tra baseline chỉ chạy các lệnh nghiệm thu. Agent làm việc trong
          bản sao Git riêng theo quyền đã cấp.{" "}
          {run?.delivery === "github"
            ? `Sau khi kiểm tra, worker có thể đẩy nhánh và mở PR trên ${run.github_config?.repo ?? "GitHub.com"}.`
            : "Chỉ run bàn giao qua GitHub mới có thể đẩy nhánh lên GitHub.com."}
        </p>
      </details>
    </>
  );
}

export { ProgressView } from "./ProgressView";

export function AttemptDetail({
  id,
  initial,
  project,
  task,
  run,
  runs = [],
  openPlan,
  inspect,
  close,
  action,
  busy,
  error,
}: {
  busy: boolean;
  error: string;
  id: string;
  initial?: Attempt;
  openPlan: (id: string) => void;
  inspect: (item: Attempt) => void;
  project: Project;
  task?: Task;
  run?: RunRecord | null;
  runs?: RunRecord[];
  close: () => void;
  action: (work: () => Promise<unknown>) => void;
}) {
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [editingProduct, setEditingProduct] = useState(false);
  const [patch, setPatch] = useState<Awaited<
    ReturnType<typeof readPatch>
  > | null>(null);
  const [diffError, setDiffError] = useState("");
  const [live, setLive] = useState<
    (Attempt & { command: DispatchCommand }) | null
  >(null);
  const [detailError, setDetailError] = useState("");
  useEffect(() => {
    setEditingProduct(false);
    let active = true;
    let timer: number;
    async function read() {
      if (document.hidden) {
        timer = window.setTimeout(read, 3000);
        return;
      }
      let delay = 3000;
      try {
        const next = await api<Attempt & { command: DispatchCommand }>(
          `/projects/${project.id}/attempts/${id}`,
        );
        if (next.id !== id)
          throw new Error("Phản hồi không khớp với lượt đã chọn.");
        if (active) {
          setLive((previous) =>
            previous?.id === next.id &&
            previous.product_acceptance &&
            next.product_acceptance &&
            previous.product_acceptance.revision ===
              next.product_acceptance.revision &&
            previous.product_acceptance.version >
              next.product_acceptance.version
              ? { ...next, product_acceptance: previous.product_acceptance }
              : next,
          );
          if (
            [
              "failed",
              "accepted",
              "cancelled",
              "rejected",
              "planned",
              "tested",
              "staged",
              "question",
            ].includes(next.status)
          )
            delay = 12000;
          if (
            next.status !== "review" ||
            next.delivery?.error ||
            next.delivery?.external?.approved
          )
            setSubmitted(false);
          setDetailError("");
        }
      } catch (error) {
        if (active) {
          if (error instanceof ApiError && [401, 403].includes(error.status)) {
            setLive(null);
            setPatch(null);
          }
          setDetailError(String(error));
        }
      }
      if (active) timer = window.setTimeout(read, delay);
    }
    void read();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [project.id, id]);
  const item = live ?? (detailError ? undefined : initial);
  const github = live?.delivery?.external;
  const merged = github?.state === "merged";
  const waitingForTester = awaitingTester(item, task);
  // Sample ancillary reads at most once per interval, and again on completion.
  const observed = Math.max(
    Math.floor((live?.command.observed_at ?? 0) / 12) * 12,
    live?.ended_at ?? 0,
  );
  const evidence = useEvidence(project, live, observed);
  if (!item) {
    return (
      <Modal title={`Attempt ${short(id)}`} close={close}>
        <div className="detail">
          {detailError ? (
            <p className="error" role="alert">
              {detailError}
            </p>
          ) : (
            <p role="status">Đang tải chi tiết lượt chạy…</p>
          )}
        </div>
      </Modal>
    );
  }
  return (
    <Modal
      title={`Attempt ${short(item.id)}`}
      navigation={<AttemptNavigation />}
      close={close}
    >
      <div className="detail">
        <AttemptSummary
          item={item}
          command={live?.command}
          project={project.id}
          evidence={evidence}
          waitingForTester={waitingForTester}
          previous={(previousId) =>
            action(async () => {
              inspect(
                await api<Attempt>(
                  `/projects/${project.id}/attempts/${previousId}`,
                ),
              );
            })
          }
        />
        {(live?.repair_waiting || live?.question_waiting) &&
          project.role !== "viewer" && (
            <RepairQuestion
              clarify={live.question_waiting}
              project={project.id}
              id={item.id}
              observed={observed}
              onResolved={() =>
                action(async () => {
                  setLive(
                    await api(`/projects/${project.id}/attempts/${item.id}`),
                  );
                })
              }
            />
          )}
        {live?.plan_id && (
          <div className="plan-actions">
            {live.status === "question" && !live.repair_waiting && (
              <small>
                Lượt này kết thúc bằng câu hỏi. Mở kế hoạch để xem trạng thái
                trả lời.
              </small>
            )}
            {live.status === "planned" && (
              <small>
                Planner đã gửi đề xuất. Lượt phân tích không tạo commit.
              </small>
            )}
            <button onClick={() => openPlan(live.plan_id!)}>
              Mở kế hoạch công việc
            </button>
          </div>
        )}
        {(error || detailError) && (
          <p className="error" role="alert">
            {detailError
              ? "Chưa cập nhật được lượt này · " + detailError
              : error}
          </p>
        )}
        {live?.delivery && (
          <DeliveryPanel
            project={project.id}
            delivery={live.delivery}
            attempt={live}
            waitingForTester={waitingForTester}
            busy={busy || !!detailError}
            sync={
              project.role === "owner" && github
                ? () =>
                    action(() =>
                      api(
                        `/projects/${project.id}/attempts/${live.id}/github/sync`,
                        { head_sha: live.head_sha },
                      ),
                    )
                : undefined
            }
          />
        )}
        {project.role === "owner" &&
          (live?.status === "review" || live?.status === "rejected") &&
          merged &&
          github?.phase !== "retired" &&
          github?.phase !== "archived" &&
          github?.merged_sha &&
          !live.delivery?.receipt && (
            <RetireGitHub
              sha={github.merged_sha}
              busy={busy || !!detailError || !!live.delivery?.sync_pending}
              retire={(reason) =>
                action(async () => {
                  await api(
                    `/projects/${project.id}/attempts/${live.id}/reject`,
                    {
                      head_sha: live.head_sha,
                      merged_sha: github.merged_sha,
                      reason,
                    },
                  );
                  close();
                })
              }
            />
          )}
        {submitted && item.status === "review" && (
          <p role="status">Đã chuyển yêu cầu cho runner.</p>
        )}
        <AttemptRecovery
          project={project}
          item={item}
          command={live?.command}
          task={task}
          run={run}
          runs={runs}
          close={close}
          inspect={inspect}
          action={action}
          disabled={busy || !!detailError}
        />
        <section id="attempt-changes" aria-label="Thay đổi code" tabIndex={-1}>
          <h3>Thay đổi code</h3>
          {item.head_sha && item.base_sha && (
            <ChangeScope project={project.id} attempt={item.id} />
          )}
          {diffError && (
            <p className="error" role="alert">
              {diffError}
            </p>
          )}
          {item.base_sha && item.head_sha ? (
            <p className="mono muted">
              {short(item.base_sha)} → {short(item.head_sha)}
            </p>
          ) : (
            <p className="muted">Chưa đủ hai SHA để so sánh.</p>
          )}
          {item.base_sha && item.head_sha && (
            <button
              onClick={async () => {
                setDiffError("");
                try {
                  if (item.base_sha && item.head_sha)
                    setPatch(
                      await readPatch(project.id, item.base_sha, item.head_sha),
                    );
                } catch (e) {
                  setDiffError(String(e));
                }
              }}
            >
              Xem diff bàn giao
            </button>
          )}
          {patch &&
            patch.head_sha === item.head_sha &&
            patch.base_sha === item.base_sha && (
              <>
                <DiffText patch={patch} />
                <a
                  className="text-button"
                  href={gitLink(project.id, patch.base_sha, patch.head_sha)}
                  onClick={close}
                >
                  Mở trên Git tree
                </a>
              </>
            )}
          {project.role === "owner" &&
            !detailError &&
            live?.id === id &&
            live.base_sha &&
            live.head_sha &&
            (live.status === "review" || live.status === "accepted") && (
              <Suspense fallback={<p role="status">Đang tải gói…</p>}>
                <DeliveryArtifact
                  key={[
                    project.id,
                    id,
                    live.generation,
                    live.status,
                    live.base_sha,
                    live.head_sha,
                  ].join("/")}
                  project={project.id}
                  item={live}
                />
              </Suspense>
            )}
        </section>
        <EvidencePanel
          project={project}
          item={item}
          evidence={evidence}
          showAttemptError={!item.tester_handoff_sha}
        />
        {live?.product_acceptance && (
          <Suspense fallback={<p role="status">Đang tải tiêu chí…</p>}>
            <ProductAcceptance
              key={
                live.id + (live.product_acceptance.editable ? "-edit" : "-read")
              }
              project={project.id}
              item={live}
              report={live.product_acceptance}
              disabled={busy || !!detailError}
              editing={setEditingProduct}
              saved={(report) =>
                setLive((prev) =>
                  prev?.id === live.id
                    ? { ...prev, product_acceptance: report }
                    : prev,
                )
              }
            />
          </Suspense>
        )}
        {project.role === "owner" && live && (
          <>
            {!!live.lesson_ids?.length && (
              <p>
                Bài học đã cấp cho lượt này ·{" "}
                {live.lesson_ids.map(short).join(", ")}
              </p>
            )}
            {live.task_accepted &&
              live.head_sha &&
              live.checks.length > 0 &&
              (!live.review?.integration_id ||
                live.review.integration_id === live.id) && (
                <Suspense fallback={<p role="status">Đang tải biểu mẫu…</p>}>
                  <ProposeLesson
                    project={project.id}
                    item={live}
                    disabled={busy || !!detailError}
                  />
                </Suspense>
              )}
          </>
        )}
        {project.role === "owner" &&
          live?.delivery?.state === "unknown" &&
          item.status === "accepting" && (
            <form
              className="form review-form"
              onSubmit={(e) => {
                e.preventDefault();
                action(async () => {
                  await api(
                    `/projects/${project.id}/attempts/${item.id}/withdraw`,
                    { head_sha: item.head_sha, reason },
                  );
                  setReason("");
                });
              }}
            >
              <p>
                Runner đang đối soát phản hồi merge. Nếu PR đã merge, runner sẽ
                cập nhật mirror. Nếu PR vẫn mở, bạn có thể yêu cầu đóng và trả
                task về trạng thái cần sửa.
              </p>
              <label>
                Lý do yêu cầu đóng PR
                <textarea
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  minLength={5}
                  required
                />
              </label>
              <button
                disabled={
                  busy || !live || !!detailError || reason.trim().length < 5
                }
              >
                Đóng PR nếu chưa merge
              </button>
            </form>
          )}
        {project.role === "owner" &&
          item.status === "review" &&
          !(merged && github?.approved) && (
            <form
              className="form review-form"
              onSubmit={(e) => {
                e.preventDefault();
                action(async () => {
                  await api(
                    `/projects/${project.id}/attempts/${item.id}/accept`,
                    {
                      head_sha: item.head_sha,
                      product_version: live?.product_acceptance?.version,
                      reason,
                      confirm_protected: confirmed,
                    },
                  );
                  if (live?.delivery) setSubmitted(true);
                  else close();
                });
              }}
            >
              {github && (
                <p className="muted">
                  {live?.integrated_review &&
                    "Quyết định áp dụng cho cả kế hoạch. "}
                  {github.state === "closed"
                    ? "PR đã đóng. Chọn từ chối hoặc mở lại PR trên GitHub rồi đồng bộ."
                    : merged
                      ? "PR đã merge. Duyệt đúng SHA trong Factory để worker đối chiếu và cập nhật mirror."
                      : github.approved
                        ? "Factory đã ghi nhận duyệt. Bạn vẫn có thể yêu cầu sửa trước khi merge."
                        : "Duyệt đúng SHA trong Factory. Người có quyền sẽ merge trên GitHub."}
                </p>
              )}
              {!github && live?.integrated_review && (
                <p className="muted">
                  Đây là bản ghép toàn bộ kế hoạch. Duyệt sẽ cập nhật nhánh đích
                  trong mirror và nghiệm thu tất cả các bước.
                </p>
              )}
              {live?.delivery && live.can_revise && !merged && (
                <small>
                  Khi giao sửa, Factory sẽ xác nhận PR cũ đã đóng trước khi mở
                  PR mới.
                </small>
              )}
              <label>
                Lý do nghiệm thu
                <textarea
                  required
                  minLength={5}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  maxLength={2000}
                  placeholder="Tôi đã kiểm tra diff và bằng chứng acceptance…"
                />
              </label>
              <small>
                Nhập ít nhất 5 ký tự. Khi yêu cầu sửa, nội dung này được gửi cho
                agent.
              </small>
              {!github && !live?.integrated_review && (
                <p className="muted">
                  Chấp nhận sẽ cập nhật base branch của mirror riêng. Không push
                  về repository nguồn.
                </p>
              )}
              {!github?.approved &&
                !!live?.delivery?.protected_paths.length && (
                  <label className="form-check">
                    <input
                      type="checkbox"
                      checked={confirmed}
                      onChange={(e) => setConfirmed(e.target.checked)}
                    />
                    <span>
                      Tôi đã xem thay đổi trong các đường dẫn được bảo vệ.
                    </span>
                  </label>
                )}
              {!github?.approved && github?.state !== "closed" && (
                <button
                  className="primary"
                  disabled={
                    busy ||
                    !live ||
                    submitted ||
                    editingProduct ||
                    (!!live.product_acceptance &&
                      !live.product_acceptance.ready) ||
                    reason.trim().length < 5 ||
                    !!detailError ||
                    (!!live.delivery &&
                      (!live.delivery.can_approve ||
                        (!!live.delivery.protected_paths.length && !confirmed)))
                  }
                >
                  {github
                    ? github.phase === "ready" && github.approval_before_push
                      ? "Duyệt để mở PR"
                      : "Duyệt trong Factory"
                    : live?.delivery
                      ? "Duyệt và xếp hàng"
                      : live?.integrated_review
                        ? "Nghiệm thu toàn bộ kế hoạch · " +
                          short(item.head_sha)
                        : "Nghiệm thu revision " + short(item.head_sha)}
                </button>
              )}
              {!merged && live?.can_revise && (
                <button
                  type="button"
                  disabled={busy || !!detailError || reason.trim().length < 5}
                  onClick={() =>
                    action(async () => {
                      const next = await api<Attempt>(
                        `/projects/${project.id}/attempts/${item.id}/reject`,
                        { head_sha: item.head_sha, reason, revision: true },
                      );
                      inspect(next);
                    })
                  }
                >
                  Yêu cầu sửa và giao lại · Dùng token
                </button>
              )}
              {!merged && (
                <button
                  type="button"
                  disabled={
                    busy || !live || !!detailError || reason.trim().length < 5
                  }
                  onClick={() =>
                    action(async () => {
                      await api(
                        `/projects/${project.id}/attempts/${item.id}/reject`,
                        { head_sha: item.head_sha, reason },
                      );
                      close();
                    })
                  }
                >
                  Từ chối và dừng
                </button>
              )}
            </form>
          )}
        {item.review && (
          <p>
            {item.status === "accepted"
              ? "Đã duyệt bởi"
              : github?.phase === "retired"
                ? "Đã kết thúc bởi"
                : "Yêu cầu sửa từ"}{" "}
            {item.review.actor} · {item.review.reason}
          </p>
        )}
      </div>
    </Modal>
  );
}
