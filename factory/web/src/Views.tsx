import { useEffect, useState } from "react";
import { DiffText, gitLink, readPatch } from "./PinnedDiff";
import { EvidencePanel } from "./EvidencePanel";
import { DeliveryPanel } from "./DeliveryPanel";
import { SessionTrace } from "./SessionTrace";
import { DispatchStatus } from "./DispatchStatus";
import type { DispatchCommand } from "./types";
import { api } from "./api";
import { AssignmentInfo, AssignmentDetail } from "./AssignmentInfo";
import { runtimeName } from "./agents";
import { Badge, date, Empty, Modal, Panel, short, labels } from "./components";
import type { Attempt, Data, Project, System, Task, RunRecord } from "./types";

export type ViewProps = {
  project: Project;
  run?: RunRecord | null;
  data: Data;
  system: System | null;
  action: (work: () => Promise<unknown>) => void;
  inspect: (item: Attempt | string) => void;
  edit: (item: Task) => void;
  filter: string;
  filterBy: (value: string) => void;
};

const priorities: Record<string, string> = {
  low: "Thấp",
  normal: "Bình thường",
  high: "Cao",
  urgent: "Khẩn cấp",
};

export function TasksView({
  project,
  data,
  system,
  action,
  inspect,
  edit,
  run,
  filter,
  filterBy,
}: ViewProps) {
  const tasks = data.tasks;
  const codex =
    system?.codex_available == null
      ? "Chưa xác nhận Codex trên worker"
      : system.codex_available
        ? `Codex sẵn sàng · ${system.codex_version}`
        : "Codex chưa sẵn sàng · Kiểm tra cài đặt và đăng nhập trên worker";
  const groups = ["backlog", "assigned", "running", "review", "done"];
  return (
    <>
      <div className="pipeline">
        {groups.map((status, i) => (
          <div key={status}>
            <span className="step-index">0{i + 1}</span>
            <Badge status={status} />
            <strong>
              {data.progress ? (data.progress.counts[status] ?? 0) : "—"}
            </strong>
          </div>
        ))}
      </div>
      <Panel
        title="Danh sách công việc"
        note={run ? "Mỗi lần giao gắn với một phiên bản công việc" : codex}
        action={
          <select
            aria-label="Lọc trạng thái task"
            value={filter}
            onChange={(e) => filterBy(e.target.value)}
          >
            <option value="all">Tất cả trạng thái</option>
            {[...groups, "failed", "cancelled", "blocked"].map((s) => (
              <option key={s} value={s}>
                {labels[s] ?? s}
              </option>
            ))}
          </select>
        }
      >
        {!tasks.length ? (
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
                  const attempt = task.delivery;
                  const ready =
                    project.role !== "viewer" &&
                    attempt?.runtime !== "sync" &&
                    ["backlog", "ready", "failed", "cancelled"].includes(
                      task.status,
                    );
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
                              onClick={() =>
                                ready ? edit(task) : attempt && inspect(attempt)
                              }
                            >
                              {task.title}
                            </button>
                          )}
                        </div>
                        {task.criteria.length > 90 ||
                        task.criteria.includes("\n") ? (
                          <details className="cell-note criteria">
                            <summary>
                              <span>
                                {task.criteria.length > 90
                                  ? task.criteria.slice(0, 90) + "…"
                                  : task.criteria}
                              </span>
                              <b>Tiêu chí nghiệm thu</b>
                            </summary>
                            <p>{task.criteria}</p>
                          </details>
                        ) : (
                          <p className="cell-note">{task.criteria}</p>
                        )}
                        {task.dependencies.length > 0 && (
                          <small>
                            {task.dependencies.length} phụ thuộc{" "}
                            {blocked ? "· chưa đạt" : "· đã đạt"}
                          </small>
                        )}
                      </td>
                      <td>
                        {task.assignment && attempt?.runtime !== "sync" ? (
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
                        <Badge status={task.status} />
                      </td>
                      <td>
                        <div className="row-actions">
                          {attempt?.runtime === "sync" &&
                            task.status === "failed" && (
                              <a href="#/git">Đồng bộ lại ở Git tree</a>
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
                            <button onClick={() => inspect(attempt)}>
                              Xem attempt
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
      <p className="footnote">
        Kiểm tra baseline chỉ chạy acceptance commands. Giao Codex cho phép
        agent sửa code trong clone riêng; không push upstream.
      </p>
    </>
  );
}

export { ProgressView } from "./ProgressView";

export function AttemptDetail({
  id,
  initial,
  project,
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
  inspect: (item: Attempt) => void;
  project: Project;
  close: () => void;
  action: (work: () => Promise<unknown>) => void;
}) {
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [retryKey] = useState(() => crypto.randomUUID());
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
      try {
        const next = await api<Attempt & { command: DispatchCommand }>(
          `/projects/${project.id}/attempts/${id}`,
        );
        if (active) {
          setLive(next);
          if (next.status !== "review" || next.delivery?.error)
            setSubmitted(false);
          setDetailError("");
        }
      } catch (error) {
        if (active) setDetailError(String(error));
      }
      if (active) timer = window.setTimeout(read, 3000);
    }
    void read();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [project.id, id]);
  const item = live ?? initial;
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
    <Modal title={`Attempt ${short(item.id)}`} close={close}>
      <div className="detail">
        {(error || diffError || detailError) && (
          <p className="error" role="alert">
            {error || diffError || detailError}
          </p>
        )}
        <div className="detail-heading">
          <Badge status={item.status} />
          <span>{item.runtime}</span>
        </div>
        {live && <DispatchStatus command={live.command} />}
        {live?.delivery && (
          <DeliveryPanel delivery={live.delivery} attempt={live} />
        )}
        {submitted && item.status === "review" && (
          <p role="status">Đã chuyển yêu cầu cho runner.</p>
        )}
        {project.role !== "viewer" && live && (
          <div className="row-actions">
            {live.command.retry_version != null && (
              <button
                className="primary"
                disabled={busy}
                onClick={() =>
                  action(async () => {
                    const next = await api<Attempt>(
                      "/projects/" +
                        project.id +
                        "/attempts/" +
                        item.id +
                        "/retry",
                      {
                        version: live.command.retry_version,
                        idempotency_key: retryKey,
                      },
                    );
                    inspect(next);
                  })
                }
              >
                Thử lại trong lượt mới
              </button>
            )}
            {["queued", "running"].includes(item.status) && (
              <button
                disabled={item.cancel_requested || busy}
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
        <dl>
          {item.agent_profile && (
            <AssignmentDetail item={item} project={project.id} />
          )}
          <dt>Generation</dt>
          <dd className="mono">{item.generation ?? "Chưa bắt đầu"}</dd>
          <dt>Branch</dt>
          <dd>{item.branch ?? "—"}</dd>
          {item.source_sha && (
            <>
              <dt>Commit nguồn</dt>
              <dd className="mono">{item.source_sha}</dd>
            </>
          )}
          <dt>Project Run</dt>
          <dd className="mono">{item.run_id ?? "Trực tiếp / legacy"}</dd>
          <dt>Native session</dt>
          <dd className="mono">
            {item.native_session ??
              (item.runtime === "checks" || item.runtime === "sync"
                ? "Không dùng agent"
                : "Chưa ghi nhận phiên")}
          </dd>
          <dt>Revision</dt>
          <dd className="mono">
            {short(item.base_sha)} → {short(item.head_sha)}
          </dd>
          <dt>Heartbeat</dt>
          <dd>{date(item.heartbeat_at)}</dd>
        </dl>
        {item.error && (
          <p role="alert" className="error">
            {item.error}
          </p>
        )}
        {(item.runtime === "agensh" || item.runtime === "codex") &&
          item.generation && (
            <SessionTrace
              key={item.id}
              project={project.id}
              attempt={item.id}
              direct={item.runtime === "codex"}
            />
          )}
        <EvidencePanel project={project} item={item} />
        {item.telemetry_error && (
          <p className="warning">Telemetry partial: {item.telemetry_error}</p>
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
                disabled={busy || !!detailError || reason.trim().length < 5}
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
            <label>
              Lý do nghiệm thu
              <textarea
                required
                minLength={5}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder="Tôi đã kiểm tra diff và bằng chứng acceptance…"
              />
            </label>
            <p className="muted">
              Chấp nhận sẽ cập nhật base branch của mirror riêng. Không push về
              repository nguồn.
            </p>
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
                !!detailError ||
                (!!live.delivery &&
                  (!live.delivery.can_approve ||
                    (!!live.delivery.protected_paths.length && !confirmed)))
              }
            >
              {live?.delivery
                ? "Duyệt và xếp hàng"
                : "Nghiệm thu revision " + short(item.head_sha)}
            </button>
            <button
              type="button"
              disabled={busy || !!detailError || reason.trim().length < 5}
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
              Yêu cầu sửa · tạo lượt thử mới sau review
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
