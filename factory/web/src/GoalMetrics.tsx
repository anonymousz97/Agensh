import { useState } from "react";
import { focusAttemptTrigger } from "./components";
import { useObserved } from "./useObserved";
import type { ViewProps } from "./Views";
import "./goalMetrics.css";

type Counts = {
  attempts: number;
  questions: number;
  answers: number;
  auto_fixes: number;
  manual_retries: number;
  renewals: number;
  intermediate_reviews: number;
  interventions: number;
  requeues: number;
  testers: number;
  provider_waits: number;
  loop_warnings: number;
};
const statuses = {
  accepted: "Đã nghiệm thu",
  review: "Chờ duyệt cuối",
  active: "Đang xử lý",
  approval: "Chờ duyệt kế hoạch",
  blocked: "Bị chặn",
  discarded: "Đã bỏ kế hoạch",
};
type Goal = Counts & {
  id: string;
  kind: "plan" | "task";
  title: string;
  latest_attempt_id: string;
  outcome: keyof typeof statuses;
  autonomous: boolean;
  tokens: number | null;
  cached: number | null;
  partial_cache: boolean;
  partial: boolean;
  steps: number;
};
type Report = {
  limit: number;
  truncated: boolean;
  summary: Counts &
    Record<keyof typeof statuses, number> & {
      evaluated: number;
      autonomous: number;
      accepted_autonomous: number;
    };
  goals: Goal[];
};
type Props = Pick<ViewProps, "project" | "run" | "inspect" | "openPlan"> & {
  observed: number;
  costs?: boolean;
};
const exact = (value: number) => value.toLocaleString("vi-VN");
const rate = (n: number, d: number) =>
  d ? Math.round((n / d) * 100) + "% · " + n + "/" + d : "Chưa có mẫu";

export function GoalMetrics({
  project,
  run,
  inspect,
  openPlan,
  observed,
  costs = false,
}: Props) {
  const [size, show] = useState(8);
  const scope = run ? "?run_id=" + run.id : "";
  const path = "/projects/" + project.id + "/autonomy" + scope;
  const { data, error, reload } = useObserved<Report>(
    run?.runtime === "checks" ? "" : path,
    Math.floor(observed / 30),
  );
  const title = costs ? "Token theo mục tiêu" : "Mức tự chủ của Factory";
  if (error)
    return (
      <p className="warning">
        {title} · Không tải được số liệu.{" "}
        <button onClick={() => reload()}>Thử lại</button>
      </p>
    );
  if (!data || !data.goals.length) return null;
  const s = data.summary;
  const rows = costs
    ? [...data.goals].sort((a, b) => (b.tokens ?? -1) - (a.tokens ?? -1))
    : data.goals;
  return (
    <section className="panel goal-metrics" aria-label={title}>
      <div className="panel-header">
        <div>
          <h2>{title}</h2>
          <p>
            {data.truncated
              ? data.limit + " mục tiêu gần nhất"
              : rows.length + " mục tiêu"}{" "}
            · {s.review} chờ duyệt cuối · {s.blocked} bị chặn · {s.active} đang
            xử lý
          </p>
        </div>
        {!costs && (
          <strong>Tự đến bước duyệt · {rate(s.autonomous, s.evaluated)}</strong>
        )}
      </div>
      <details>
        <summary>
          {costs ? "Xem token theo từng mục tiêu" : "Xem chi tiết mức tự chủ"} ·{" "}
          {s.questions} câu hỏi · {s.auto_fixes} lượt tự sửa · {s.loop_warnings}{" "}
          cảnh báo lặp
        </summary>
        <div className="goal-method">
          <p>
            Một kế hoạch hoặc một việc riêng có agent là một mục tiêu. Bỏ qua
            đồng bộ Git và việc chỉ kiểm thử.
          </p>
          {costs ? (
            <p>
              Token gồm đầu vào và đầu ra của Planner, người thực hiện, Tester
              và các lần làm lại. Cache đã nằm trong đầu vào. Dấu * chỉ số liệu
              chưa đầy đủ.
            </p>
          ) : (
            <>
              <p>
                Tỷ lệ tính trên các mục tiêu đã nghiệm thu, chờ duyệt cuối hoặc
                bị chặn. Mục tiêu tự chủ phải đến bước duyệt mà không hỏi hoặc
                cần trợ giúp. Duyệt kế hoạch ban đầu và nghiệm thu cuối không
                làm giảm tỷ lệ này.
              </p>
              <p>
                Đã nghiệm thu không cần trợ giúp ·{" "}
                {rate(s.accepted_autonomous, s.accepted)}. Đã trả lời{" "}
                {s.answers} câu · {s.manual_retries} lượt giao lại thủ công ·{" "}
                {s.intermediate_reviews} lần duyệt trung gian · {s.requeues} lần
                tự giao lại · {s.provider_waits} lượt chờ công cụ.
              </p>
            </>
          )}
        </div>
        <ul>
          {rows.slice(0, size).map((g) => (
            <li key={g.id}>
              <div>
                <button
                  className="text-button"
                  onClick={(e) => {
                    focusAttemptTrigger(e);
                    if (g.kind === "plan") openPlan(g.id);
                    else inspect(g.latest_attempt_id);
                  }}
                >
                  {g.title}
                </button>
                <small>
                  {statuses[g.outcome]}
                  {g.autonomous ? " · Tự chủ" : ""}
                  {g.kind === "plan" ? " · " + g.steps + " bước" : ""} ·{" "}
                  {g.attempts} lượt chạy · {g.testers} lượt Tester
                </small>
              </div>
              <div>
                <span>
                  {g.tokens == null
                    ? "Chưa đo token"
                    : exact(g.tokens) + " token" + (g.partial ? "*" : "")}
                </span>
                <small>
                  {g.cached == null
                    ? "Chưa đo cache"
                    : "Đọc cache " +
                      exact(g.cached) +
                      (g.partial || g.partial_cache ? "*" : "")}
                </small>
              </div>
              <div>
                <span>
                  {g.questions} câu hỏi · {g.auto_fixes} tự sửa
                </span>
                <small>
                  {g.interventions} can thiệp · {g.loop_warnings} cảnh báo lặp
                  {g.renewals > 0 && ` · ${g.renewals} lần gia hạn run`}
                </small>
              </div>
            </li>
          ))}
        </ul>
        {size < rows.length && (
          <button
            type="button"
            className="more-goals"
            onClick={() => show((n) => n + 16)}
          >
            Xem thêm mục tiêu
          </button>
        )}
      </details>
    </section>
  );
}
