import { date, short } from "./components";
import type { Attempt, Delivery } from "./types";

const states: Record<string, string> = {
  checking: "Đang kiểm tra",
  tested: "CI đã đạt · Xem kết quả ở lượt Tester",
  staged: "Đã kiểm thử · Chờ các bước tiếp theo",
  included: "Đã tích hợp trong PR của kế hoạch",
  publishing: "Đang tạo PR",
  review: "Chờ duyệt độc lập",
  blocked: "Kiểm tra chưa đạt",
  queued: "Chờ tích hợp",
  integrating: "Đang tích hợp",
  merged: "Đã tích hợp",
  unknown: "Chờ đối soát merge",
  rejected: "Đã yêu cầu sửa",
};
function count(checks: { head_sha: string; exit_code: number }[], sha: string) {
  return checks.length
    ? checks.filter((c) => c.exit_code === 0 && c.head_sha === sha).length +
        "/" +
        checks.length
    : "chưa có kết quả";
}
export function DeliveryPanel({
  attempt,
  delivery: d,
  waitingForTester,
}: {
  attempt: Attempt;
  delivery: Delivery;
  waitingForTester: boolean;
}) {
  return (
    <section className="pr-evidence" aria-label="Bàn giao PR">
      <h3>
        Gitea ·{" "}
        {d.pull
          ? "PR #" + d.pull
          : d.receipt?.pull
            ? "Thuộc PR #" + d.receipt.pull
            : "Chưa tạo PR"}
        {d.issue ? " · Issue #" + d.issue : ""}
      </h3>
      <p role="status" className="stage">
        {d.state === "tested" && waitingForTester
          ? "CI đã đạt · Chờ Tester"
          : (states[d.state] ?? d.state)}{" "}
        · {date(d.updated_at)}
      </p>
      <p>
        Base {count(d.base_checks, d.base_sha)} ·{" "}
        <code>{short(d.base_sha)}</code> → Head{" "}
        {count(attempt.checks, d.head_sha)} · <code>{short(d.head_sha)}</code>
      </p>
      {d.decision && (
        <p>
          Người duyệt {d.decision.actor} · {d.decision.reason}
        </p>
      )}
      {d.receipt?.merge_sha && (
        <p>
          Merge <code>{short(d.receipt.merge_sha)}</code> · Review #
          {d.receipt.review_id}
        </p>
      )}
      {d.protected_paths.length > 0 && (
        <details>
          <summary>{d.protected_paths.length} đường dẫn được bảo vệ</summary>
          <ul>
            {d.protected_paths.map((path) => (
              <li key={path}>
                <code>{path}</code>
              </li>
            ))}
          </ul>
        </details>
      )}
      {d.error && <p className="error">{d.error}</p>}
      {d.state === "review" && !d.can_approve && (
        <p>
          Cần chủ dự án khác người giao việc duyệt khi run đang chạy hoặc tạm
          dừng.
        </p>
      )}
    </section>
  );
}
