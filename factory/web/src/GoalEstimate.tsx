import { useObserved } from "./useObserved";
import "./goalMetrics.css";

type Amount = number | null;
type Reference = {
  samples: number;
  median: Amount;
  p90: Amount;
  match: "model" | "workflow" | "provider" | null;
};
type Forecast = {
  planner: Reference;
  goals: Reference;
  step: Reference;
  expected: Amount;
  upper: Amount;
  expected_total: Amount;
  spent: Amount;
  budget_left: Amount;
  over_budget: boolean;
  partial: boolean;
};

const basis = {
  model: "cùng model chính và quy trình",
  workflow: "cùng quy trình và nhà cung cấp",
  provider: "cùng nhà cung cấp",
};
const count = (n: number) => n.toLocaleString("vi-VN");
const label = (r: Reference) =>
  r.match && r.median != null
    ? count(r.median) + " token · " + r.samples + " mẫu " + basis[r.match]
    : "chưa có mẫu";

export function GoalEstimate({
  project,
  run,
  plan,
  steps,
}: {
  project: string;
  run: string;
  plan?: string;
  steps?: number;
}) {
  const url =
    "/projects/" +
    project +
    "/goal-estimate?run_id=" +
    run +
    (plan ? "&plan_id=" + plan : "") +
    (steps ? "&steps=" + steps : "");
  const { data: f, error, reload } = useObserved<Forecast>(url, 0, 180);
  if (error)
    return (
      <small>
        Chưa thể dự báo token.{" "}
        <button type="button" onClick={() => reload()}>
          Thử lại
        </button>
      </small>
    );
  if (!f) return <small>Đang xem lịch sử token…</small>;
  const r = steps ? f.step : f.goals;
  return (
    <details className="goal-estimate" aria-label="Dự báo token">
      <summary>
        Dự báo token{steps ? " · " + steps + " bước" : ""} ·{" "}
        {f.expected == null
          ? "Chưa đủ lịch sử"
          : count(f.expected) + (steps ? " token nữa" : " token")}
        {r.samples > 0 && <span> · {r.samples} mẫu</span>}
        {f.over_budget && (
          <strong className="warning"> · Có thể vượt ngân sách run</strong>
        )}
      </summary>
      {plan && (
        <p>
          Đã dùng{" "}
          {f.spent == null
            ? "chưa rõ"
            : count(f.spent) + " token" + (f.partial ? " (một phần)" : "")}
          . Tổng dự kiến{" "}
          {f.expected_total == null
            ? "chưa rõ"
            : count(f.expected_total) + " token"}
          .
        </p>
      )}
      {!plan && (
        <p>
          Cả mục tiêu · {label(f.goals)}. Planner · {label(f.planner)}.
        </p>
      )}
      <p>
        Mỗi bước · {label(f.step)}. Gồm các lượt Tester và tự sửa đã ghi nhận.
      </p>
      {f.upper != null && (
        <p>
          Kịch bản cao · {count(f.upper)} token
          {steps ? " theo P90 từng bước" : " theo P90 các mục tiêu"}.
        </p>
      )}
      {f.budget_left != null && (
        <p>
          Ngân sách run còn {count(f.budget_left)} token theo số đã ghi nhận.
        </p>
      )}
      <p>
        Dựa trên trung vị các lượt có đủ số liệu của dự án, đã gồm cache.{" "}
        {r.samples < 5 ? "Ít mẫu, ước lượng có thể lệch nhiều. " : ""}Chi phí
        thực tế phụ thuộc phạm vi công việc. Dự báo không giới hạn token.
      </p>
    </details>
  );
}
