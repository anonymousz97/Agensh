import { BudgetPanel } from "./BudgetPanel";
import { EfficiencyPanel } from "./EfficiencyPanel";
import { GoalMetrics } from "./GoalMetrics";
import {
  date,
  Empty,
  Metric,
  Panel,
  short,
  number,
  focusAttemptTrigger,
} from "./components";
import type { Usage } from "./types";
import type { UsageFilter } from "./useWorkspaceData";
import type { ViewProps } from "./Views";

const exact = (value: number | null) => value?.toLocaleString("vi-VN") ?? "—";
function componentTotal(
  value: number | null,
  records: number,
  measured: number,
) {
  if (value == null || !records) return "—";
  return records < measured
    ? exact(value) + " (" + records + "/" + measured + ")"
    : exact(value);
}

const windows = [
  [0, "Toàn bộ"],
  [5, "5 phút"],
  [60, "1 giờ"],
  [1440, "24 giờ"],
  [10080, "7 ngày"],
] as const;
function Chart({ usage: u }: { usage: Usage }) {
  const peak = Math.max(0, ...u.buckets.map((b) => b.input + b.output));
  const scale = peak ? 180 / peak : 0;
  const step = u.bucket_seconds;
  const first = Math.floor(u.chart_start / step);
  const count = Math.floor(u.observed_at / step) - first + 1;
  const unit = step === 60 ? "phút" : "giờ";
  const span = u.window_minutes
    ? windows.find(([n]) => n === u.window_minutes)?.[1]
    : "24 giờ";
  const bar = 1500 / count;
  const width = Math.min(Math.max(1, bar * 0.86), 64);
  return (
    <Panel
      title={"Token theo " + unit + " · " + span}
      note={
        date(u.chart_start) +
        " – " +
        date(u.observed_at) +
        " · khoảng trống là thời gian thiếu số đo"
      }
    >
      {u.buckets.length ? (
        <>
          <div className="chart-legend">
            <span>
              <b>■ Input</b>　<i>■ Output</i>
            </span>
            <span>
              Đỉnh {exact(peak)} token/{unit}
            </span>
          </div>
          <svg
            className="burn-chart"
            role="img"
            aria-label={
              u.buckets.length +
              " " +
              unit +
              " có số đo, cao nhất " +
              exact(peak) +
              " token"
            }
            viewBox="0 0 1500 180"
            preserveAspectRatio="none"
          >
            {u.buckets.map((b) => {
              const x = (b.at / step - first + 0.5) * bar - width / 2;
              const input = b.input * scale,
                output = b.output * scale;
              return (
                <g key={b.at}>
                  <title>
                    {date(b.at) +
                      " · " +
                      exact(b.input) +
                      " vào, " +
                      exact(b.output) +
                      " ra · " +
                      b.requests +
                      " bản ghi"}
                  </title>
                  <rect
                    x={x}
                    width={width}
                    y={180 - input}
                    height={input}
                    fill="var(--chart-input)"
                  />
                  <rect
                    x={x}
                    width={width}
                    y={180 - input - output}
                    height={output}
                    fill="var(--chart-output)"
                  />
                </g>
              );
            })}
          </svg>
          <div className="chart-legend">
            <span>{date(u.chart_start)}</span>
            <span>
              {u.buckets.length} {unit} có số đo
            </span>
            <span>{date(u.observed_at)}</span>
          </div>
        </>
      ) : (
        <Empty title="Chưa có số đo trong biểu đồ">
          Số liệu cũ hơn vẫn có trong tổng khi chọn toàn bộ.
        </Empty>
      )}
    </Panel>
  );
}

function Cost({ usage: u }: { usage: Usage }) {
  const cost = u.cost;
  return (
    <Panel
      title="Chi phí ước tính"
      note={
        cost
          ? cost.priced +
            "/" +
            u.requests +
            " bản ghi có giá · " +
            cost.unpriced +
            " số đo thiếu giá hoặc chi tiết cache · tính riêng từng tiền tệ"
          : "Chưa có giá phù hợp hoặc chưa đủ chi tiết cache để ước tính"
      }
    >
      {cost && (
        <div
          tabIndex={0}
          className="table-scroll"
          role="region"
          aria-label="Bảng chi phí"
        >
          <table>
            <thead>
              <tr>
                <th>Provider / model</th>
                <th>Bảng giá</th>
                <th>Hiệu lực từ</th>
                <th>Bản ghi</th>
                <th>Ước tính</th>
              </tr>
            </thead>
            <tbody>
              {cost.estimates.map((p, i) => (
                <tr key={i}>
                  <td>
                    {p.provider} / {p.model}
                  </td>
                  <td>{p.version}</td>
                  <td>{date(p.effective_at)}</td>
                  <td>{exact(p.records)}</td>
                  <td>
                    <strong>
                      {p.amount.replace(".", ",")} {p.currency}
                    </strong>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

type Props = ViewProps & {
  selection: UsageFilter;
  select: (next: UsageFilter) => void;
  error: string;
  refresh: () => Promise<void>;
};
export function UsageView({
  data,
  project,
  run,
  system,
  inspect,
  openPlan,
  selection,
  refresh,
  select,
  error,
}: Props) {
  const u = data.usage;
  const { attempt, minutes } = selection;
  const coverage =
    u?.coverage === "partial"
      ? "Một phần"
      : u?.coverage === "measured"
        ? "Đã đo"
        : "Chưa đủ dữ liệu";
  return (
    <>
      <div className="usage-toolbar">
        <label>
          Cửa sổ usage
          <select
            value={minutes}
            onChange={(e) =>
              select({ ...selection, minutes: Number(e.target.value) })
            }
          >
            {windows.map(([n, label]) => (
              <option key={n} value={n}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {attempt && (
          <button onClick={() => select({ ...selection, attempt: "" })}>
            Bỏ lọc lượt {short(attempt)} ×
          </button>
        )}
        {u && <small>Bản ghi cuối · {date(u.last_record_at)}</small>}
      </div>
      {!u ? (
        error ? (
          <p>Dữ liệu tạm thời không khả dụng.</p>
        ) : (
          <div className="skeleton" role="status" aria-label="Đang tải usage" />
        )
      ) : (
        <>
          <div className="metrics usage-metrics">
            <Metric
              label="Token tính vào ngân sách"
              value={u.available ? number(u.budget_tokens) : "—"}
              note={
                run?.token_limit
                  ? "Run còn " +
                    exact(Math.max(0, run.token_limit - run.used_tokens)) +
                    " token"
                  : system?.token_limit
                    ? "Giới hạn toàn xưởng " + exact(system.token_limit)
                    : "Chưa đặt giới hạn cho run"
              }
            />
            <Metric
              label="Tổng token"
              value={u.available ? number(u.total_tokens) : "—"}
              note={
                u.available
                  ? exact(u.final_tokens) +
                    " token đánh giá cuối, ngoài ngân sách"
                  : "Chờ bản ghi có usage"
              }
            />
            <Metric
              label="Burn rate"
              value={
                u.burn_per_minute === null ? (
                  <span>Chưa có số đo</span>
                ) : (
                  exact(u.burn_per_minute) + "/phút"
                )
              }
              note={
                "Token nhóm trong " + u.burn_window_minutes + " phút vừa qua"
              }
            />
            <Metric
              label={"Độ phủ · " + coverage}
              value={u.measured_requests + "/" + u.requests}
              note={
                u.missing_usage +
                " bản ghi thiếu usage · " +
                u.partial_attempts +
                " lượt lỗi telemetry"
              }
            />
          </div>
          {data.budget && (
            <BudgetPanel
              data={data.budget}
              project={project}
              run={run}
              system={system}
              refresh={refresh}
            />
          )}
          {u.efficiency && (
            <EfficiencyPanel
              data={u.efficiency}
              inspect={inspect}
              balance={
                attempt
                  ? undefined
                  : run
                    ? data.budget?.run
                    : data.budget?.project
              }
              rate={u.coverage === "measured" ? u.burn_per_minute : null}
              projects={!run && !attempt}
            />
          )}
          {!attempt && !minutes && (
            <GoalMetrics
              costs
              project={project}
              run={run}
              observed={system?.observed_at ?? 0}
              inspect={inspect}
              openPlan={openPlan}
            />
          )}
          {u.available ? (
            <>
              <div className="usage-summary">
                <span>
                  Input <b>{exact(u.input_tokens)}</b> · đọc cache{" "}
                  {componentTotal(
                    u.cached_tokens,
                    u.component_records.cached,
                    u.measured_requests,
                  )}{" "}
                  · ghi cache{" "}
                  {componentTotal(
                    u.cache_creation_tokens,
                    u.component_records.written,
                    u.measured_requests,
                  )}
                </span>
                <span>
                  Output <b>{exact(u.output_tokens)}</b> · reasoning{" "}
                  {componentTotal(
                    u.reasoning_tokens,
                    u.component_records.reasoning,
                    u.measured_requests,
                  )}
                </span>
              </div>
              <Chart usage={u} />
            </>
          ) : (
            <Panel title="Token burn">
              <Empty title="Chưa có số đo token">
                Chọn khoảng thời gian khác hoặc kiểm tra nguồn. Lượt chỉ chạy
                checks không dùng model.
              </Empty>
            </Panel>
          )}
          {u.feeds.length > 0 && (
            <Panel
              title="Nguồn usage"
              note="Tình trạng hiện tại của tối đa 50 nguồn gần nhất. Snapshot chỉ dùng để đối chiếu."
            >
              <div
                tabIndex={0}
                className="table-scroll"
                role="region"
                aria-label="Bảng nguồn usage"
              >
                <table>
                  <thead>
                    <tr>
                      <th>Nguồn · trạng thái</th>
                      <th>Đã đọc</th>
                      <th>Snapshot</th>
                      <th>Quan sát lúc</th>
                    </tr>
                  </thead>
                  <tbody>
                    {u.feeds.map((f) => (
                      <tr key={f.source_id}>
                        <td>
                          {f.source_id} · {f.state}
                        </td>
                        <td>{exact(f.lines)} dòng</td>
                        <td>{f.snapshot?.state ?? "—"}</td>
                        <td>{date(f.at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>
          )}
          {u.groups.length > 0 && (
            <Panel
              title="Usage theo lượt chạy"
              note={
                u.unattributed_requests +
                " bản ghi chưa gắn lượt · cache nằm trong input, reasoning nằm trong output" +
                (u.groups_truncated ? " · hiển thị 100 nhóm mới nhất" : "")
              }
            >
              <div
                tabIndex={0}
                className="table-scroll"
                role="region"
                aria-label="Bảng usage theo lượt"
              >
                <table>
                  <thead>
                    <tr>
                      <th>Lượt / task</th>
                      <th>Agent / generation</th>
                      <th>Provider / model</th>
                      <th>Độ phủ</th>
                      <th>Input</th>
                      <th>Output</th>
                      <th>Đọc cache</th>
                      <th>Gần nhất</th>
                    </tr>
                  </thead>
                  <tbody>
                    {u.groups.map((g, i) => {
                      const id = g.attempt_id;
                      return (
                        <tr key={i}>
                          <td>
                            {id ? (
                              <>
                                <button
                                  onClickCapture={
                                    attempt ? focusAttemptTrigger : undefined
                                  }
                                  onClick={() =>
                                    attempt
                                      ? inspect(id)
                                      : select({ ...selection, attempt: id })
                                  }
                                >
                                  {attempt ? "Xem" : "Lọc"} lượt {short(id)}
                                </button>
                                <small>Task {short(g.task_id)}</small>
                              </>
                            ) : g.final_evaluation ? (
                              "Đánh giá cuối"
                            ) : (
                              "Chưa gắn lượt"
                            )}
                          </td>
                          <td>
                            {g.agent}
                            <small>{g.generation ?? "—"}</small>
                          </td>
                          <td>
                            {g.provider}
                            <small>{g.model}</small>
                          </td>
                          <td>
                            {g.measured}/{g.requests}
                          </td>
                          <td>{exact(g.input)}</td>
                          <td>{exact(g.output)}</td>
                          <td>
                            {componentTotal(
                              g.cached,
                              g.cached_records,
                              g.measured,
                            )}
                          </td>
                          <td>{date(g.last_at)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </Panel>
          )}
          {u.available && <Cost usage={u} />}
          <p className="footnote">
            Giới hạn mềm áp dụng lúc cấp lượt. Lượt đang chạy có thể vượt mức.
            Các số liệu chỉ phản ánh usage đã nhận từ Codex, Antigravity và
            proxy. Tỷ lệ trong ngoặc cho biết bao nhiêu bản ghi đã đo có báo
            thành phần đó. Dấu — biểu thị chưa có số đo.
          </p>
        </>
      )}
    </>
  );
}
