import { lazy, Suspense, useState } from "react";
import { api, ApiError } from "./api";
import { labels, short } from "./components";
import type {
  Attempt,
  DispatchCommand,
  Project,
  RunRecord,
  Task,
} from "./types";
import { useObserved } from "./useObserved";

const WorkerCheckpoint = lazy(() =>
  import("./WorkerCheckpoint").catch(() => ({
    default: () => (
      <p role="alert">
        Chưa tải được checkpoint. Kiểm tra kết nối và tải lại trang.
      </p>
    ),
  })),
);

export const retryableTaskStates = ["failed", "cancelled"];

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
    (run.workflow === "verified" ||
      run.workflow === "integrated" ||
      run.workflow === "parallel") &&
    run.runtime !== "checks" &&
    (!project.require_pr || run.delivery !== "local") &&
    run.desired_state !== "stopped" &&
    !["stopping", "stopped", "failed", "blocked"].includes(run.state)
  );
}

export function awaitingTester(item?: Attempt | null, task?: Task) {
  return (
    !!item?.tester_handoff_sha &&
    (item.retry_stage === "qa" ||
      (!!task &&
        task.delivery?.id === item.id &&
        retryableTaskStates.includes(task.status)))
  );
}

export function taskRecovery(
  project: Project,
  task: Task,
  runs: RunRecord[],
  run?: RunRecord | null,
) {
  const attempt = task.delivery;
  const retryable = retryableTaskStates.includes(task.status);
  const savedCommit = retryable ? (attempt?.tester_handoff_sha ?? null) : null;
  const waitingForTester = !!savedCommit;
  const requirementsChanged = retryable && !!attempt?.retry_requires_fresh;
  const testerRecovery = waitingForTester || requirementsChanged;
  const source = testerRecovery
    ? runs.find((r) => r.id === attempt?.run_id)
    : undefined;
  const unavailable = testerRecovery
    ? testerUnavailable(attempt?.run_id ?? null, source)
    : null;
  let testerAction = null;
  if (testerRecovery && project.role !== "viewer") {
    const restart =
      source?.state === "stopped" &&
      waitingForTester &&
      canRestartInRun(project, task, run);
    if (restart || (!unavailable && requirementsChanged))
      testerAction = "Làm lại từ nhánh gốc";
    else if (!unavailable && attempt?.retry_stage === "qa")
      testerAction = "Tiếp tục bước Tester";
    else testerAction = "Xem tình trạng Tester";
  }
  return {
    savedCommit,
    waitingForTester,
    requirementsChanged,
    testerRecovery,
    unavailable,
    testerAction,
  };
}

function retryLabel(item: Attempt, fresh: boolean) {
  if (item.retry_stage === "repair" && !fresh)
    return "Sửa tiếp từ lần kiểm tra lỗi · Dùng token";
  if (item.tester_handoff_sha || item.retry_requires_fresh)
    return fresh
      ? "Làm lại từ nhánh gốc · Dùng token"
      : "Chạy Tester trên commit đã lưu · Dùng token";
  if (item.retry_stage && !fresh)
    return (
      (item.retry_stage === "qa" ? "Chạy lại Tester" : "Giao sửa theo Tester") +
      " · Dùng token"
    );
  if (
    item.runtime === "checks" &&
    (item.source_sha || item.flow?.kind === "checkpoint")
  )
    return "Giao lại cho agent · Dùng token";
  if (item.can_revise && !fresh)
    return "Sửa tiếp từ " + short(item.head_sha) + " · Dùng token";
  if (item.checkpoint?.can_resume) return "Giao lại cho agent · Dùng token";
  return "Thử lại trong lượt mới";
}

type Props = {
  project: Project;
  item: Attempt;
  command?: DispatchCommand;
  task?: Task;
  run?: RunRecord | null;
  runs: RunRecord[];
  close: () => void;
  inspect: (item: Attempt) => void;
  action: (work: () => Promise<unknown>) => void;
  disabled: boolean;
};

export function AttemptRecovery({
  project,
  item,
  command,
  task,
  run,
  runs,
  close,
  inspect,
  action,
  disabled,
}: Props) {
  const [retryKey] = useState(() => crypto.randomUUID());
  const [fresh, setFresh] = useState(false);
  const waitingForTester = awaitingTester(item, task);
  const savedCommit = item.tester_handoff_sha;
  const blockedHandoff = !!savedCommit;
  const retryVersion = command?.retry_version;
  const requirementsChanged =
    (retryVersion != null || task?.delivery?.id === item.id) &&
    item.retry_requires_fresh;
  const canResumeTester = blockedHandoff && item.retry_stage === "qa";
  const sourceRun = runs.find((source) => source.id === item.run_id);
  const { data: olderRun } = useObserved<RunRecord>(
    blockedHandoff &&
      command &&
      project.role !== "viewer" &&
      item.run_id &&
      !sourceRun
      ? `/projects/${project.id}/runs/${item.run_id}`
      : "",
    command?.observed_at ?? 0,
  );
  const sourceStopped =
    blockedHandoff && (sourceRun ?? olderRun)?.state === "stopped";
  const unavailable = testerUnavailable(item.run_id, sourceRun ?? olderRun);
  const restartRun =
    sourceStopped &&
    retryVersion == null &&
    task?.delivery?.id === item.id &&
    canRestartInRun(project, task, run)
      ? run
      : null;
  const canChooseFresh =
    blockedHandoff ||
    requirementsChanged ||
    item.can_revise ||
    item.retry_stage;
  const canRetry =
    retryVersion != null &&
    (!requirementsChanged || fresh) &&
    (!blockedHandoff || canResumeTester || fresh);
  function nextAction() {
    if (sourceStopped) {
      const original = sourceRun ?? olderRun;
      if (original?.delivery === "local" && original.reason === "deadline")
        return "Run cũ hết thời hạn. Chủ dự án có thể chọn Gia hạn run trong Giao việc để tiếp tục từ kết quả đã lưu.";
      if (restartRun)
        return (
          "Run cũ đã dừng hẳn. Làm lại sẽ chạy Developer từ nhánh gốc trong run “" +
          restartRun.name +
          "” rồi qua bước Tester. Lượt mới dùng token. Commit của lượt này vẫn được giữ."
        );
      return "Run cũ đã dừng hẳn. Để làm lại từ nhánh gốc, hãy chọn một run có Tester bắt buộc và còn nhận việc trên bảng Giao việc.";
    }
    if (retryVersion != null)
      return canResumeTester && !fresh
        ? "Tiếp tục sẽ chạy Tester trên commit đã lưu và dùng token cho lượt Tester."
        : "Làm lại sẽ chạy Developer và dùng token.";
    if (unavailable)
      return unavailable + " Hiện chưa thể tiếp tục bước Tester.";
    return "Hiện chưa thể tiếp tục từ lượt này.";
  }
  return (
    <>
      {command && !item.checks.length && item.checkpoint && (
        <Suspense fallback={<p role="status">Đang tải checkpoint…</p>}>
          <WorkerCheckpoint
            key={item.id}
            item={item}
            project={project}
            disabled={disabled}
            close={close}
            inspect={inspect}
            action={action}
          />
        </Suspense>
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
            <code title={savedCommit ?? undefined}>{short(savedCommit)}</code>.
            Kiểm thử đã đạt trên commit này.
            {waitingForTester &&
              !requirementsChanged &&
              " Commit này còn chờ Tester kiểm tra độc lập."}
          </p>
          {item.flow?.verdict === "pass" && (
            <p>Tester đã báo đạt. Runner chưa hoàn tất kiểm tra lại commit.</p>
          )}
          {requirementsChanged && (
            <p>Phiên bản công việc đã đổi. Chỉ có thể làm lại từ nhánh gốc.</p>
          )}
          {project.role !== "viewer" &&
            (waitingForTester || sourceStopped || retryVersion != null) && (
              <p>{nextAction()}</p>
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
      {project.role !== "viewer" && command && (
        <div className="row-actions">
          {restartRun && task && (
            <button
              className="primary"
              disabled={disabled}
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
                : item.retry_stage
                  ? "Làm lại từ nhánh gốc, bỏ kết quả đã lưu"
                  : "Làm lại từ nhánh gốc, bỏ bản đã từ chối"}
            </label>
          )}
          {canRetry && (
            <button
              className={item.checkpoint?.can_resume ? "" : "primary"}
              disabled={disabled}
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
                      ...(item.runtime === "checks" &&
                      (item.source_sha ||
                        (item.flow?.kind === "checkpoint" &&
                          (fresh || !item.tester_handoff_sha)))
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
              {retryLabel(item, fresh)}
            </button>
          )}
          {["queued", "running"].includes(item.status) && (
            <button
              disabled={item.cancel_requested || disabled}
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
    </>
  );
}
