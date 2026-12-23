import { useEffect, useState } from "react";
import { DeliveryPanel } from "./DeliveryPanel";
import { SessionTrace } from "./SessionTrace";
import { DispatchStatus } from "./DispatchStatus";
import type { DispatchCommand } from "./types";
import { api } from "./api";
import { Badge, date, Empty, Metric, Modal, Panel, short } from "./components";
import type { Attempt, Data, Project, System, Task, RunRecord } from "./types";

export type ViewProps = {
  project: Project;
  run?: RunRecord | null;
  data: Data;
  system: System | null;
  action: (work: () => Promise<unknown>) => void;
  inspect: (item: Attempt) => void;
  edit: (item: Task) => void;
  filter: string;
  filterBy: (value: string) => void;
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
  const groups = ["backlog", "assigned", "running", "review", "done"];
  return (
    <>
      <div className="pipeline">
        {groups.map((status, i) => (
          <div key={status}>
            <span className="step-index">0{i + 1}</span>
            <Badge status={status} />
            <strong>{data.progress?.counts[status] ?? 0}</strong>
          </div>
        ))}
      </div>
      <Panel
        title="Danh sách công việc"
        note="Assignment có revision • kết quả phải qua nghiệm thu"
        action={
          <select
            aria-label="Lọc trạng thái task"
            value={filter}
            onChange={(e) => filterBy(e.target.value)}
          >
            <option value="all">Tất cả trạng thái</option>
            {[...groups, "failed", "cancelled", "blocked"].map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        }
      >
        {!tasks.length ? (
          <Empty title="Chưa có công việc trong mục này">
            Tạo task với tiêu chí nghiệm thu để bắt đầu dây chuyền.
          </Empty>
        ) : (
          <div tabIndex={0} className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Công việc</th>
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
                        <small className="mono">TASK / {short(task.id)}</small>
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
                        <p className="cell-note">{task.criteria}</p>
                        {task.dependencies.length > 0 && (
                          <small>
                            {task.dependencies.length} phụ thuộc{" "}
                            {blocked ? "· chưa đạt" : "· đã đạt"}
                          </small>
                        )}
                      </td>
                      <td>
                        <span className={`priority ${task.priority}`}>
                          {task.priority}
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
                                className="primary small"
                                disabled={
                                  blocked ||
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
                                        run_id: run?.id ?? null,
                                        idempotency_key: crypto.randomUUID(),
                                      },
                                    ),
                                  )
                                }
                              >
                                {run
                                  ? `Giao vào run · ${run.runtime === "agensh" ? "Agensh ACP" : run.runtime}`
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

export function ProgressView({
  data,
  run,
  project,
  inspect,
  action,
}: ViewProps) {
  const p = data.progress;
  return (
    <>
      <div className="metrics">
        <Metric
          label="Đã nghiệm thu"
          value={`${p?.accepted ?? 0} / ${p?.total ?? 0}`}
          note={
            run
              ? "Theo lượt mới nhất của mỗi task trong run"
              : "Trong toàn bộ backlog dự án"
          }
        />
        <Metric
          label="Cần chú ý"
          value={
            (p?.counts.blocked ?? 0) +
            (p?.counts.failed ?? 0) +
            (p?.counts.unknown ?? 0)
          }
          note="Task bị chặn hoặc acceptance thất bại"
        />
        <Metric
          label="Chờ review"
          value={p?.counts.review ?? 0}
          note="Đã chạy checks, chưa được chấp nhận"
        />
        <Metric
          label="Đang thực thi"
          value={p?.counts.running ?? 0}
          note="Task đang có worker xử lý"
        />
      </div>
      <Panel
        title="Dòng thời gian sản xuất"
        note="Sự kiện và quyết định có lưu vết • 50 sự kiện mỗi trang"
      >
        {!data.events.length ? (
          <Empty title="Chưa có hoạt động">
            Các lệnh, session và quyết định nghiệm thu sẽ xuất hiện ở đây.
          </Empty>
        ) : (
          <ol className="timeline">
            {data.events.map((event) => (
              <li key={event.id}>
                <div className="timeline-dot" />
                <div>
                  <strong>{event.kind.replaceAll(".", " / ")}</strong>
                  <p>
                    {event.actor}{" "}
                    {event.attempt_id && (
                      <button
                        className="text-button mono"
                        onClick={() =>
                          action(async () =>
                            inspect(
                              await api<Attempt>(
                                `/projects/${project.id}/attempts/${event.attempt_id}`,
                              ),
                            ),
                          )
                        }
                      >
                        · Xem lượt {short(event.attempt_id)}
                      </button>
                    )}
                  </p>
                  <small>
                    {Object.entries(event.detail)
                      .map(([k, v]) => `${k}: ${String(v)}`)
                      .join(" · ")}
                  </small>
                </div>
                <time>{date(event.created_at)}</time>
              </li>
            ))}
          </ol>
        )}
      </Panel>
    </>
  );
}

export function AttemptDetail({
  item: initial,
  project,
  inspect,
  close,
  action,
  busy,
  error,
}: {
  busy: boolean;
  error: string;
  item: Attempt;
  inspect: (item: Attempt) => void;
  project: Project;
  close: () => void;
  action: (work: () => Promise<unknown>) => void;
}) {
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [retryKey] = useState(() => crypto.randomUUID());
  const [patch, setPatch] = useState("");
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
          `/projects/${project.id}/attempts/${initial.id}`,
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
  }, [project.id, initial.id]);
  const item = live ?? initial;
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
            {item.native_session ?? "Chưa có ACP session"}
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
        {item.runtime === "agensh" && item.generation && (
          <SessionTrace project={project.id} attempt={item.id} />
        )}
        <h3>Bằng chứng acceptance</h3>
        {item.telemetry_error && (
          <p className="warning">Telemetry partial: {item.telemetry_error}</p>
        )}
        {!item.checks.length && (
          <p className="muted">Chưa có kết quả kiểm chứng.</p>
        )}
        {item.checks.map((c, i) => (
          <div className="check" key={i}>
            <strong>
              {c.exit_code === 0 ? "PASS" : "FAIL"} · {c.command.join(" ")}
            </strong>
            <small>SHA {short(c.head_sha)}</small>
            {c.restricted ? (
              <p>Chỉ chủ dự án có thể xem log kiểm tra.</p>
            ) : (
              <pre tabIndex={0}>{c.output || "(không có output)"}</pre>
            )}
          </div>
        ))}
        {item.base_sha && item.head_sha && (
          <button
            onClick={async () => {
              setDiffError("");
              try {
                const d = await api<{ patch: string; truncated: boolean }>(
                  `/projects/${project.id}/diff?base=${item.base_sha}&head=${item.head_sha}`,
                );
                setPatch(
                  (d.patch || "(Không có thay đổi code)") +
                    (d.truncated ? "\n… Diff đã rút gọn" : ""),
                );
              } catch (e) {
                setDiffError(String(e));
              }
            }}
          >
            Xem diff bàn giao
          </button>
        )}
        {patch && (
          <pre className="diff" tabIndex={0}>
            {patch}
          </pre>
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
