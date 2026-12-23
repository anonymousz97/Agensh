import { useEffect, useState } from "react";
import { DispatchStatus } from "./DispatchStatus";
import type { DispatchCommand } from "./types";
import { api } from "./api";
import {
  Badge,
  date,
  Empty,
  Metric,
  Modal,
  number,
  Panel,
  short,
} from "./components";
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
          <div className="table-scroll">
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
                  const blocked = !!task.blocked_by?.length;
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

export function UsageView({ data, system }: ViewProps) {
  const u = data.usage;
  if (!u?.available)
    return (
      <Panel
        title="Token burn"
        note="Nguồn: Codex usage hoặc Agensh proxy ledger"
      >
        <Empty title="Chưa có dữ liệu token">
          Checks baseline không dùng model. Sau một lượt Codex hoặc import proxy
          ledger, số liệu sẽ xuất hiện. Không quy đổi thiếu dữ liệu thành zero.
        </Empty>
      </Panel>
    );
  const maximum = Math.max(1, ...u.buckets.map((b) => b.input + b.output));
  return (
    <>
      <div className="metrics">
        <Metric
          label="Token tính vào budget"
          value={number(u.budget_tokens)}
          note={
            system?.token_limit
              ? `Soft cap: ${number(system.token_limit)} toàn factory`
              : "Chưa đặt soft cap"
          }
        />
        <Metric
          label="Burn rate"
          value={`${number(u.burn_per_minute)}/min`}
          note="Cửa sổ 5 phút gần nhất"
        />
        <Metric
          label="Coverage"
          value={`${u.measured_requests}/${u.requests}`}
          note={`${u.missing_usage} bản ghi thiếu usage · ${u.partial_attempts} attempt có telemetry không đầy đủ`}
        />
        <Metric
          label="Chi phí tiền"
          value="Chưa có"
          note="Chưa cấu hình bảng giá"
        />
      </div>
      <Panel
        title="Token theo phút"
        note={`Dữ liệu cuối: ${date(u.last_record_at)} · input đã bao gồm cache`}
      >
        <div
          className="burn-chart"
          role="img"
          aria-label="Tổng input và output token theo phút"
        >
          {u.buckets.slice(-60).map((b) => (
            <div
              className="chart-column"
              key={b.at}
              title={`${date(b.at)}: ${b.input + b.output} tokens`}
            >
              <div
                style={{
                  height: `${Math.max(1, ((b.input + b.output) / maximum) * 100)}%`,
                }}
              />
            </div>
          ))}
        </div>
        <div className="chart-legend">
          <span>■ Input + output</span>
          <span>
            {u.buckets.length} phút có dữ liệu · không nội suy thời gian thiếu
          </span>
        </div>
      </Panel>
      <Panel
        title="Usage theo agent / model"
        note={`${u.unattributed_requests} bản ghi chưa gắn attempt`}
      >
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Agent</th>
                <th>Model</th>
                <th>Input</th>
                <th>Output</th>
                <th>Cache trong input</th>
              </tr>
            </thead>
            <tbody>
              {u.groups.map((g, i) => (
                <tr key={i}>
                  <td>{g.agent}</td>
                  <td>{g.model}</td>
                  <td>{g.input.toLocaleString()}</td>
                  <td>{g.output.toLocaleString()}</td>
                  <td>{g.cached.toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
      <p className="footnote">
        Soft cap kiểm tra usage đã hoàn tất trước khi cấp attempt mới; request
        đang chạy có thể vượt cap. Final evaluation không tính vào budget.
      </p>
    </>
  );
}

export function AttemptDetail({
  item: initial,
  project,
  close,
  action,
  busy,
  error,
}: {
  busy: boolean;
  error: string;
  item: Attempt;
  project: Project;
  close: () => void;
  action: (work: () => Promise<unknown>) => void;
}) {
  const [reason, setReason] = useState("");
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
              <pre>{c.output || "(không có output)"}</pre>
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
        {patch && <pre className="diff">{patch}</pre>}
        {project.role === "owner" && item.status === "review" && (
          <form
            className="form review-form"
            onSubmit={(e) => {
              e.preventDefault();
              action(async () => {
                await api(
                  `/projects/${project.id}/attempts/${item.id}/accept`,
                  { head_sha: item.head_sha, reason },
                );
                close();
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
            <button className="primary" disabled={busy || !!detailError}>
              Nghiệm thu revision {short(item.head_sha)}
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
            Đã duyệt bởi {item.review.actor}: {item.review.reason}
          </p>
        )}
      </div>
    </Modal>
  );
}
