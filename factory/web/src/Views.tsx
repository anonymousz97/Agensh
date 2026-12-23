import { useState } from "react";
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
};

export function TasksView({
  project,
  data,
  system,
  action,
  inspect,
  edit,
  run,
}: ViewProps) {
  const [filter, setFilter] = useState("all");
  const tasks = data.tasks.filter(
    (t) => filter === "all" || t.status === filter,
  );
  const groups = ["backlog", "assigned", "running", "review", "done"];
  return (
    <>
      <div className="pipeline">
        {groups.map((status, i) => (
          <div key={status}>
            <span className="step-index">0{i + 1}</span>
            <Badge status={status} />
            <strong>
              {data.tasks.filter((t) => t.status === status).length}
            </strong>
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
            onChange={(e) => setFilter(e.target.value)}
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
                  const attempt = data.attempts.find(
                    (a) => a.task_id === task.id,
                  );
                  const ready = [
                    "backlog",
                    "ready",
                    "failed",
                    "cancelled",
                  ].includes(task.status);
                  const blocked = task.dependencies.some(
                    (id) =>
                      data.tasks.find((t) => t.id === id)?.status !== "done",
                  );
                  return (
                    <tr key={task.id}>
                      <td>
                        <small className="mono">TASK / {short(task.id)}</small>
                        <button
                          className="text-button task-title"
                          onClick={() =>
                            ready ? edit(task) : attempt && inspect(attempt)
                          }
                        >
                          {task.title}
                        </button>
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

export function ProgressView({ data, run }: ViewProps) {
  const p = data.progress;
  return (
    <>
      <div className="metrics">
        <Metric
          label="Đã nghiệm thu"
          value={`${p?.accepted ?? 0} / ${p?.total ?? 0}`}
          note="Theo task được operator chấp nhận"
        />
        <Metric
          label="Cần chú ý"
          value={
            run
              ? (p?.counts.blocked ?? 0) +
                (p?.counts.failed ?? 0) +
                (p?.counts.unknown ?? 0)
              : data.tasks.filter((t) =>
                  ["blocked", "failed"].includes(t.status),
                ).length
          }
          note="Task bị chặn hoặc acceptance thất bại"
        />
        <Metric
          label="Chờ review"
          value={
            run
              ? (p?.counts.review ?? 0)
              : data.tasks.filter((t) => t.status === "review").length
          }
          note="Đã chạy checks, chưa được chấp nhận"
        />
        <Metric
          label="Đang thực thi"
          value={data.attempts.filter((t) => t.status === "running").length}
          note="Số attempt, không phải số kết nối"
        />
      </div>
      <Panel
        title="Dòng thời gian sản xuất"
        note="Sự kiện và quyết định có lưu vết • 100 sự kiện gần nhất"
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
                      <span className="mono">· {short(event.attempt_id)}</span>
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

export function SessionsView({
  project,
  data,
  system,
  action,
  inspect,
}: ViewProps) {
  return (
    <>
      <div className="metrics">
        <Metric
          label="Session đang chạy"
          value={data.attempts.filter((a) => a.status === "running").length}
          note={`Giới hạn toàn host: ${system?.max_workers ?? "—"}`}
        />
        <Metric
          label="Session đã bắt đầu"
          value={data.attempts.filter((a) => a.started_at).length}
          note="Mỗi attempt là một generation cục bộ"
        />
        <Metric
          label="Trong hàng đợi"
          value={data.attempts.filter((a) => a.status === "queued").length}
          note={
            system?.paused
              ? "Đang tạm ngừng cấp việc"
              : "Runner nhận việc theo capacity"
          }
        />
        <Metric
          label="Runner"
          value={system?.runner_online ? "Online" : "Offline"}
          note="Heartbeat có hiệu lực trong 15 giây"
        />
      </div>
      <Panel
        title="Sessions & attempts"
        note="Kiểm tra baseline và Codex được phân biệt theo runtime"
      >
        {!data.attempts.length ? (
          <Empty title="Chưa có session">
            Giao một task từ tab Giao việc để tạo attempt.
          </Empty>
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Session / task</th>
                  <th>Runtime</th>
                  <th>Trạng thái</th>
                  <th>Bắt đầu</th>
                  <th>Điều khiển</th>
                </tr>
              </thead>
              <tbody>
                {data.attempts.map((a) => (
                  <tr key={a.id}>
                    <td>
                      <button
                        className="text-button mono"
                        onClick={() => inspect(a)}
                      >
                        {short(a.generation ?? a.id)}
                      </button>
                      <p className="cell-note">
                        {data.tasks.find((t) => t.id === a.task_id)?.title ??
                          short(a.task_id)}
                      </p>
                    </td>
                    <td>
                      {a.runtime}
                      {a.native_session && (
                        <p className="cell-note mono">
                          Native: {short(a.native_session)}
                        </p>
                      )}
                    </td>
                    <td>
                      <Badge status={a.status} />
                      {a.status === "running" &&
                        (!system?.runner_online ||
                          (a.heartbeat_at &&
                            Date.now() / 1000 - a.heartbeat_at > 15)) && (
                          <p className="warning">Telemetry stale</p>
                        )}
                    </td>
                    <td>{date(a.started_at)}</td>
                    <td>
                      {["queued", "running"].includes(a.status) ? (
                        <button
                          disabled={a.cancel_requested}
                          onClick={() =>
                            action(() =>
                              api(
                                `/projects/${project.id}/attempts/${a.id}/cancel`,
                                {},
                              ),
                            )
                          }
                        >
                          {a.cancel_requested
                            ? "Đang yêu cầu hủy…"
                            : "Yêu cầu hủy"}
                        </button>
                      ) : (
                        <button onClick={() => inspect(a)}>Chi tiết →</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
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
  item,
  project,
  close,
  action,
}: {
  item: Attempt;
  project: Project;
  close: () => void;
  action: (work: () => Promise<unknown>) => void;
}) {
  const [reason, setReason] = useState("");
  const [patch, setPatch] = useState("");
  return (
    <Modal title={`Attempt ${short(item.id)}`} close={close}>
      <div className="detail">
        <div className="detail-heading">
          <Badge status={item.status} />
          <span>{item.runtime}</span>
        </div>
        <dl>
          <dt>Generation</dt>
          <dd className="mono">{item.generation ?? "Chưa bắt đầu"}</dd>
          <dt>Branch</dt>
          <dd>{item.branch ?? "—"}</dd>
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
            <pre>{c.output || "(không có output)"}</pre>
          </div>
        ))}
        {item.base_sha && item.head_sha && (
          <button
            onClick={() =>
              action(async () => {
                const d = await api<{ patch: string }>(
                  `/projects/${project.id}/diff?base=${item.base_sha}&head=${item.head_sha}`,
                );
                setPatch(d.patch || "(Không có thay đổi code)");
              })
            }
          >
            Xem diff bàn giao
          </button>
        )}
        {patch && <pre className="diff">{patch}</pre>}
        {item.status === "review" && (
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
            <button className="primary">
              Nghiệm thu revision {short(item.head_sha)}
            </button>
            <button
              type="button"
              disabled={reason.trim().length < 5}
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
