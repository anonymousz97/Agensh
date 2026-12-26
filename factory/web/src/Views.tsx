import { useEffect, useRef, useState } from "react";
import { DiffText, gitLink, readPatch } from "./PinnedDiff";
import { EvidencePanel, useEvidence } from "./EvidencePanel";
import { TaskLogs } from "./TaskLogs";
import { PlanList } from "./WorkPlans";
import { roleNames } from "./agents";
import { DeliveryPanel } from "./DeliveryPanel";
import { AttemptNavigation, AttemptSummary } from "./AttemptSummary";
import { RepairQuestion, repairLabel } from "./RepairQuestion";
import type { DispatchCommand } from "./types";
import { api, ApiError } from "./api";
import { useObserved } from "./useObserved";
import { AssignmentInfo } from "./AssignmentInfo";
import { runtimeName } from "./agents";
import {
  Badge,
  Empty,
  Modal,
  Panel,
  short,
  labels,
  focusAttemptTrigger,
} from "./components";
import type { Attempt, Data, Project, System, Task, RunRecord } from "./types";

const retryableTaskStates = ["failed", "cancelled"];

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

function testerUnavailable(runId: string | null, source?: RunRecord) {
  if (
    !runId ||
    (source?.state === "running" && source.desired_state === "running")
  )
    return null;
  if (!source) return "Chưa xác nhận trạng thái run nguồn.";
  if (source.state === "stopped") return "Run cũ đã dừng hẳn.";
  if (source.state === "failed") return "Run nguồn đã thất bại.";
  if (source.state === "paused") return "Run nguồn đang tạm dừng.";
  if (source.state === "blocked") return "Run nguồn đang bị chặn.";
  if (source.desired_state === "paused") return "Run nguồn đang chờ tạm dừng.";
  if (source.desired_state === "stopped") return "Run nguồn đang chờ dừng.";
  return `Run nguồn chưa sẵn sàng (${labels[source.state] ?? source.state}).`;
}

function canRestartInRun(
  project: Project,
  task?: Task,
  run?: RunRecord | null,
) {
  return (
    project.role !== "viewer" &&
    task &&
    retryableTaskStates.includes(task.status) &&
    !task.plan_id &&
    !task.blocked_by?.length &&
    !task.assignment?.error &&
    run &&
    run.id !== task.delivery?.run_id &&
    (run.workflow === "verified" || run.workflow === "integrated") &&
    run.runtime !== "checks" &&
    (!project.require_pr || run.delivery === "gitea") &&
    run.desired_state !== "stopped" &&
    !["stopping", "stopped", "failed", "blocked"].includes(run.state)
  );
}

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
  project,
  data,
  system,
  action,
  inspect,
  edit,
  openPlan,
  run,
  runs,
  filter,
  filterBy,
  search,
  searchBy,
  loaded,
  readError,
}: ViewProps & {
  runs: RunRecord[];
  filter: string;
  filterBy: (value: string) => void;
  search: string;
  searchBy: (value: string) => void;
  loaded: boolean;
  readError: string;
}) {
  const [logs, openLogs] = useState<Attempt | null>(null);
  const [searchText, setSearchText] = useState(search);
  const [verification, chooseVerification] = useState<Record<string, boolean>>(
    {},
  );
  const searchInput = useRef<HTMLInputElement>(null);
  const tasks = data.tasks;
  const codex =
    system?.codex_available == null
      ? "Chưa xác nhận Codex trên worker"
      : system.codex_available
        ? `Codex sẵn sàng · ${system.codex_version}`
        : "Codex chưa sẵn sàng · Kiểm tra cài đặt và đăng nhập trên worker";
  const groups = ["backlog", "assigned", "running", "review", "done"];
  const pipeline = [...groups];
  if (data.progress?.counts.staged) pipeline.splice(3, 0, "staged");
  return (
    <>
      <div className={pipeline.length > 5 ? "pipeline has-staged" : "pipeline"}>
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
      <PlanList rows={data.plans ?? []} open={openPlan} />
      <Panel
        title="Danh sách công việc"
        note={run ? "Mỗi lần giao gắn với một phiên bản công việc" : codex}
        action={
          <form
            className="task-filters"
            role="search"
            aria-label="Danh sách công việc"
            onSubmit={(e) => {
              e.preventDefault();
              const query = searchText.trim();
              setSearchText(query);
              searchBy(query);
            }}
          >
            <div className="task-search">
              <input
                ref={searchInput}
                type="search"
                aria-label="Tìm công việc theo tiêu đề hoặc mã ngắn"
                placeholder="Tiêu đề hoặc mã ngắn"
                value={searchText}
                maxLength={200}
                onChange={(e) => {
                  setSearchText(e.target.value);
                  if (!e.target.value && search) searchBy("");
                }}
              />
              <button type="submit">Tìm</button>
              <button
                type="button"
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
        }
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
              <tbody>
                {tasks.map((task) => {
                  const attempt = task.delivery && {
                    ...task.delivery,
                    task_title: task.title,
                  };
                  const savedCommit = retryableTaskStates.includes(task.status)
                    ? attempt?.tester_handoff_sha
                    : null;
                  const waitingForTester = !!savedCommit;
                  const requirementsChanged =
                    retryableTaskStates.includes(task.status) &&
                    attempt?.retry_requires_fresh;
                  const testerRecovery =
                    waitingForTester || requirementsChanged;
                  const sourceRun = testerRecovery
                    ? runs.find((source) => source.id === attempt?.run_id)
                    : undefined;
                  const unavailable = testerRecovery
                    ? testerUnavailable(
                        attempt ? attempt.run_id : null,
                        sourceRun,
                      )
                    : null;
                  const testerAction =
                    testerRecovery && project.role !== "viewer"
                      ? unavailable
                        ? sourceRun?.state === "stopped" &&
                          waitingForTester &&
                          canRestartInRun(project, task, run)
                          ? "Làm lại từ nhánh gốc"
                          : "Xem tình trạng Tester"
                        : requirementsChanged
                          ? "Làm lại từ nhánh gốc"
                          : attempt && attempt.retry_stage === "qa"
                            ? "Tiếp tục bước Tester"
                            : "Xem tình trạng Tester"
                      : null;
                  const editable =
                    project.role !== "viewer" &&
                    !task.plan_id &&
                    attempt?.runtime !== "sync" &&
                    ["backlog", "ready", ...retryableTaskStates].includes(
                      task.status,
                    );
                  const ready = editable && !testerRecovery;
                  const blocked =
                    !!task.blocked_by?.length ||
                    (project.require_pr && !run) ||
                    (run?.delivery === "gitea" && run.runtime === "checks");
                  return (
                    <tr key={task.id}>
                      <td>
                        <div className="task-heading">
                          <small className="mono">{short(task.id)}</small>
                          {!ready && !attempt ? (
                            <strong>{task.title}</strong>
                          ) : (
                            <button
                              className="text-button task-title"
                              onClickCapture={
                                attempt ? focusAttemptTrigger : undefined
                              }
                              onClick={() =>
                                attempt ? inspect(attempt) : edit(task)
                              }
                            >
                              {attempt?.sync_run_name ?? task.title}
                            </button>
                          )}
                        </div>
                        <TaskNote task={task} />
                        {task.plan_id && (
                          <button
                            className="text-button plan-ref"
                            onClick={() => openPlan(task.plan_id!)}
                          >
                            Bước {task.plan_step} ·{" "}
                            {task.status === "question"
                              ? "Trả lời agent"
                              : "Xem kế hoạch"}
                          </button>
                        )}
                        {task.dependencies.length > 0 && (
                          <small>
                            {task.dependencies.length} phụ thuộc{" "}
                            {blocked ? "· chưa đạt" : "· đã đạt"}
                          </small>
                        )}
                      </td>
                      <td>
                        {task.plan_id && !attempt ? (
                          <small>
                            {roleNames[task.agent?.role ?? ""] ??
                              "Theo vai trò"}{" "}
                            · Theo kế hoạch
                          </small>
                        ) : task.assignment &&
                          !waitingForTester &&
                          attempt?.runtime !== "sync" ? (
                          <AssignmentInfo value={task.assignment} preview />
                        ) : (
                          attempt && <AssignmentInfo value={attempt} />
                        )}
                      </td>
                      <td>
                        <span className={`priority ${task.priority}`}>
                          {priorities[task.priority] ?? task.priority}
                        </span>
                      </td>
                      <td>
                        <Badge
                          status={
                            waitingForTester
                              ? "tester_pending"
                              : task.status === "failed" &&
                                  attempt?.status === "rejected"
                                ? "rejected"
                                : task.status
                          }
                        />
                        {waitingForTester && (
                          <small>
                            Đã lưu commit{" "}
                            <code title={savedCommit ?? undefined}>
                              {short(savedCommit)}
                            </code>{" "}
                            · Kiểm thử đã đạt
                          </small>
                        )}
                        {requirementsChanged && (
                          <small>
                            Phiên bản công việc đã đổi.
                            {project.role !== "viewer" &&
                              " Cần làm lại từ nhánh gốc."}
                          </small>
                        )}
                        {unavailable && <small>{unavailable}</small>}
                        {attempt?.flow?.kind === "qa" && (
                          <small>Tester độc lập</small>
                        )}
                        {attempt?.flow?.kind === "qa_fix" && (
                          <small>Tự sửa {attempt.flow.round}/2</small>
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
                      </td>
                      <td>
                        <div className="row-actions">
                          {task.plan_id && !attempt && (
                            <small>
                              {task.blocked_by?.length
                                ? "Chờ bước trước"
                                : "Chờ tự giao"}
                            </small>
                          )}
                          {attempt?.runtime === "sync" &&
                            task.status === "failed" && (
                              <a href="#/git">Đồng bộ lại ở Git tree</a>
                            )}
                          {editable && attempt && (
                            <button onClick={() => edit(task)}>
                              Sửa công việc
                            </button>
                          )}
                          {ready && (
                            <>
                              <button
                                disabled={
                                  blocked ||
                                  (!!run &&
                                    (run.runtime !== "checks" ||
                                      [
                                        "stopping",
                                        "stopped",
                                        "failed",
                                        "blocked",
                                      ].includes(run.state)))
                                }
                                onClick={() =>
                                  action(() =>
                                    api(
                                      `/projects/${project.id}/tasks/${task.id}/dispatch`,
                                      {
                                        version: task.version,
                                        runtime: "checks",
                                        run_id: run?.id ?? null,
                                        idempotency_key: crypto.randomUUID(),
                                      },
                                    ),
                                  )
                                }
                              >
                                Kiểm tra baseline
                              </button>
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
                                    [
                                      "stopping",
                                      "stopped",
                                      "failed",
                                      "blocked",
                                    ].includes(run.state))
                                }
                                onClick={() =>
                                  action(() =>
                                    api(
                                      `/projects/${project.id}/tasks/${task.id}/dispatch`,
                                      {
                                        version: task.version,
                                        runtime: run?.runtime ?? "codex",
                                        independent_qa:
                                          !run &&
                                          !project.require_pr &&
                                          (verification[task.id] ?? true),
                                        agent_revision:
                                          task.assignment?.agent_profile
                                            ?.revision,
                                        run_id: run?.id ?? null,
                                        idempotency_key: crypto.randomUUID(),
                                      },
                                    ),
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
                              onClick={() => openLogs(attempt)}
                            >
                              Logs
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
      {logs && project.role === "owner" && (
        <Modal title="Nhật ký công việc" close={() => openLogs(null)}>
          <div className="detail">
            <TaskLogs project={project} item={logs} />
          </div>
        </Modal>
      )}
      <p className="footnote">
        {!run && (
          <>
            Để dùng Antigravity, chọn <strong>Tạo run</strong> rồi chọn profile
            và model.{" "}
          </>
        )}
        Kiểm tra baseline chỉ chạy các lệnh nghiệm thu. Agent làm việc trong bản
        sao Git riêng theo quyền đã cấp. Factory không tự đẩy code lên upstream.
      </p>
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
  const [retryKey] = useState(() => crypto.randomUUID());
  const [fresh, setFresh] = useState(false);
  const [patch, setPatch] = useState<Awaited<
    ReturnType<typeof readPatch>
  > | null>(null);
  const [diffError, setDiffError] = useState("");
  const [live, setLive] = useState<
    (Attempt & { command: DispatchCommand }) | null
  >(null);
  const [detailError, setDetailError] = useState("");
  useEffect(() => {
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
          setLive(next);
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
          if (next.status !== "review" || next.delivery?.error)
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
  const savedCommit = item?.tester_handoff_sha;
  const blockedHandoff = !!savedCommit;
  const retryVersion = live?.command.retry_version;
  const requirementsChanged =
    (retryVersion != null || task?.delivery?.id === id) &&
    item?.retry_requires_fresh;
  const canResumeTester = blockedHandoff && live?.retry_stage === "qa";
  const waitingForTester =
    blockedHandoff &&
    (canResumeTester || (!!task && retryableTaskStates.includes(task.status)));
  const sourceRun = runs.find((source) => source.id === live?.run_id);
  const { data: olderRun } = useObserved<RunRecord>(
    blockedHandoff && project.role !== "viewer" && live?.run_id && !sourceRun
      ? `/projects/${project.id}/runs/${live.run_id}`
      : "",
    live?.command.observed_at ?? 0,
  );
  const sourceStopped =
    blockedHandoff && (sourceRun ?? olderRun)?.state === "stopped";
  const unavailable =
    item && testerUnavailable(item.run_id, sourceRun ?? olderRun);
  const restartRun =
    sourceStopped &&
    retryVersion == null &&
    task?.delivery?.id === id &&
    canRestartInRun(project, task, run)
      ? run
      : null;
  const canChooseFresh =
    blockedHandoff ||
    requirementsChanged ||
    live?.can_revise ||
    live?.retry_stage;
  const canRetry =
    retryVersion != null &&
    (!requirementsChanged || fresh) &&
    (!blockedHandoff || canResumeTester || fresh);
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
            delivery={live.delivery}
            attempt={live}
            waitingForTester={waitingForTester}
          />
        )}
        {submitted && item.status === "review" && (
          <p role="status">Đã chuyển yêu cầu cho runner.</p>
        )}
        {blockedHandoff && (
          <section className="tester-handoff" aria-label="Bước Tester">
            <h3>
              {item.flow?.kind === "qa" && item.native_session
                ? "Tester chưa hoàn tất"
                : "Tester chưa khởi động"}
            </h3>
            <p>
              Đã lưu commit{" "}
              <code title={savedCommit ?? undefined}>{short(savedCommit)}</code>
              . Kiểm thử đã đạt trên commit này.
              {waitingForTester &&
                !requirementsChanged &&
                " Commit này còn chờ Tester kiểm tra độc lập."}
            </p>
            {item.flow?.verdict === "pass" && (
              <p>
                Tester đã báo đạt. Runner chưa hoàn tất kiểm tra lại commit.
              </p>
            )}
            {requirementsChanged && (
              <p>
                Phiên bản công việc đã đổi. Chỉ có thể làm lại từ nhánh gốc.
              </p>
            )}
            {project.role !== "viewer" &&
              (waitingForTester || sourceStopped || retryVersion != null) && (
                <p>
                  {sourceStopped
                    ? restartRun
                      ? `Run cũ đã dừng hẳn. Làm lại sẽ chạy Developer từ nhánh gốc trong run “${restartRun.name}” rồi qua bước Tester. Lượt mới dùng token. Commit của lượt này vẫn được giữ.`
                      : "Run cũ đã dừng hẳn. Để làm lại từ nhánh gốc, hãy chọn một run có Tester bắt buộc và còn nhận việc trên bảng Giao việc."
                    : retryVersion != null
                      ? canResumeTester && !fresh
                        ? "Tiếp tục sẽ chạy Tester trên commit đã lưu và dùng token cho lượt Tester."
                        : "Làm lại sẽ chạy Developer và dùng token."
                      : unavailable
                        ? `${unavailable} Hiện chưa thể tiếp tục bước Tester.`
                        : "Hiện chưa thể tiếp tục từ lượt này."}
                </p>
              )}
            {project.role === "owner" && item.error && (
              <details>
                <summary>Chẩn đoán bước Tester</summary>
                <p>{item.error}</p>
              </details>
            )}
          </section>
        )}
        {!blockedHandoff && requirementsChanged && (
          <p>Phiên bản công việc đã đổi. Chỉ có thể làm lại từ nhánh gốc.</p>
        )}
        {project.role !== "viewer" && live && (
          <div className="row-actions">
            {restartRun && task && (
              <button
                className="primary"
                disabled={busy || !!detailError}
                onClick={() =>
                  action(async () => {
                    try {
                      inspect(
                        await api<Attempt>(
                          `/projects/${project.id}/tasks/${task.id}/dispatch`,
                          {
                            version: task.version,
                            runtime: restartRun.runtime,
                            run_id: restartRun.id,
                            agent_revision:
                              task.assignment?.agent_profile?.revision,
                            idempotency_key: retryKey,
                          },
                        ),
                      );
                    } catch (error) {
                      const message =
                        "Chưa gửi được yêu cầu làm lại từ nhánh gốc.";
                      throw new Error(
                        project.role === "owner" && error instanceof ApiError
                          ? message + " " + error.message
                          : message,
                      );
                    }
                  })
                }
              >
                Làm lại từ nhánh gốc · Dùng token
              </button>
            )}
            {retryVersion != null && canChooseFresh && (
              <label>
                <input
                  type="checkbox"
                  checked={fresh}
                  onChange={(e) => setFresh(e.target.checked)}
                />
                {blockedHandoff || requirementsChanged
                  ? "Làm lại từ nhánh gốc bằng Developer"
                  : live.retry_stage
                    ? "Làm lại từ nhánh gốc, bỏ kết quả đã lưu"
                    : "Làm lại từ nhánh gốc, bỏ bản đã từ chối"}
              </label>
            )}
            {canRetry && (
              <button
                className="primary"
                disabled={busy || !!detailError}
                onClick={() =>
                  action(async () => {
                    const next = await api<Attempt>(
                      "/projects/" +
                        project.id +
                        "/attempts/" +
                        item.id +
                        "/retry",
                      {
                        version: retryVersion,
                        idempotency_key: retryKey,
                        ...(canChooseFresh ? { fresh } : {}),
                        ...(live.runtime === "checks" && live.source_sha
                          ? { use_agent: true }
                          : {}),
                      },
                    ).catch((error: unknown) => {
                      if (!blockedHandoff) throw error;
                      const message = fresh
                        ? "Chưa gửi được yêu cầu làm lại từ nhánh gốc."
                        : "Chưa gửi được yêu cầu chạy Tester. Factory vẫn giữ commit đã kiểm thử.";
                      throw new Error(
                        project.role === "owner" && error instanceof ApiError
                          ? message + " " + error.message
                          : message,
                      );
                    });
                    inspect(next);
                  })
                }
              >
                {blockedHandoff || requirementsChanged
                  ? fresh
                    ? "Làm lại từ nhánh gốc · Dùng token"
                    : "Chạy Tester trên commit đã lưu · Dùng token"
                  : live.retry_stage && !fresh
                    ? (live.retry_stage === "qa"
                        ? "Chạy lại Tester"
                        : "Giao sửa theo Tester") + " · Dùng token"
                    : live.runtime === "checks" && live.source_sha
                      ? "Giao lại cho agent · Dùng token"
                      : live.can_revise && !fresh
                        ? "Sửa tiếp từ " +
                          short(live.head_sha) +
                          " · Dùng token"
                        : "Thử lại trong lượt mới"}
              </button>
            )}
            {["queued", "running"].includes(item.status) && (
              <button
                disabled={item.cancel_requested || busy || !!detailError}
                onClick={() =>
                  action(async () => {
                    await api(
                      "/projects/" +
                        project.id +
                        "/attempts/" +
                        item.id +
                        "/cancel",
                      {},
                    );
                  })
                }
              >
                {item.cancel_requested ? "Đang yêu cầu hủy…" : "Hủy lượt này"}
              </button>
            )}
          </div>
        )}
        <section id="attempt-changes" aria-label="Thay đổi code" tabIndex={-1}>
          <h3>Thay đổi code</h3>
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
        </section>
        <EvidencePanel
          project={project}
          item={item}
          evidence={evidence}
          showAttemptError={!blockedHandoff}
        />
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
        {project.role === "owner" && item.status === "review" && (
          <form
            className="form review-form"
            onSubmit={(e) => {
              e.preventDefault();
              action(async () => {
                await api(
                  `/projects/${project.id}/attempts/${item.id}/accept`,
                  {
                    head_sha: item.head_sha,
                    reason,
                    confirm_protected: confirmed,
                  },
                );
                if (live?.delivery) setSubmitted(true);
                else close();
              });
            }}
          >
            {live?.integrated_review && (
              <p className="muted">
                Đây là bản ghép toàn bộ kế hoạch. Duyệt sẽ cập nhật nhánh đích
                trong mirror và nghiệm thu tất cả các bước.
              </p>
            )}
            {live?.delivery && live.can_revise && (
              <small>
                Khi giao sửa, Factory sẽ đóng PR bị từ chối trước khi mở lượt
                mới trên commit này.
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
            {!live?.integrated_review && (
              <p className="muted">
                Chấp nhận sẽ cập nhật base branch của mirror riêng. Không push
                về repository nguồn.
              </p>
            )}
            {!!live?.delivery?.protected_paths.length && (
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
            <button
              className="primary"
              disabled={
                busy ||
                !live ||
                submitted ||
                reason.trim().length < 5 ||
                !!detailError ||
                (!!live.delivery &&
                  (!live.delivery.can_approve ||
                    (!!live.delivery.protected_paths.length && !confirmed)))
              }
            >
              {live?.delivery
                ? "Duyệt và xếp hàng"
                : live?.integrated_review
                  ? "Nghiệm thu toàn bộ kế hoạch · " + short(item.head_sha)
                  : "Nghiệm thu revision " + short(item.head_sha)}
            </button>
            {live?.can_revise && (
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
          </form>
        )}
        {item.review && (
          <p>
            {item.status === "accepted" ? "Đã duyệt bởi" : "Yêu cầu sửa từ"}{" "}
            {item.review.actor} · {item.review.reason}
          </p>
        )}
      </div>
    </Modal>
  );
}
