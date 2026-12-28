import { date, short } from "./components";

export type AffectedReport =
  | { mode: "stale" }
  | {
      mode: "targeted" | "full" | "unchanged" | "unavailable" | "unsupported";
      base_sha: string;
      head_sha: string;
      observed_at: number;
      groups: string[];
      reasons: string[];
      changed_paths: number | null;
      deleted_paths: number | null;
      diff_check: "passed" | "failed" | "unknown" | "not_run";
      order_reason:
        "priority" | "custom" | "unmatched" | "isolated" | "configured";
      prioritized: number[];
      results: { number: number; exit_code: number }[];
    };

const groups: Record<string, string> = {
  diff: "Git diff",
  skills: "Skills",
  router: "Mini-router",
  planner: "Bộ chọn kiểm tra",
  web: "Web",
  factory: "Factory (gồm Web)",
};
const reasons: Record<string, string> = {
  docs: "tài liệu Markdown",
  skills: "CLI hoặc kiểm thử Skills",
  planner: "bộ chọn kiểm tra",
  router: "mã hoặc kiểm thử Mini-router",
  web: "giao diện hoặc kiểm thử trình duyệt",
  factory: "thành phần Factory",
  deleted: "xóa hoặc đổi tên",
  special: "tên hoặc loại tệp đặc biệt",
  protected: "đường dẫn được bảo vệ",
  shared_or_unknown: "tệp dùng chung hoặc chưa phân loại",
  large_diff: "hơn 1.000 đường dẫn",
  non_descendant: "head không xuất phát từ base",
  repository: "không nhận diện cấu trúc Agensh ở base",
  checkout: "chưa xác minh được bản sao sạch đúng SHA",
  git: "không đọc được hai bản Git",
  planner_unavailable: "chưa có bộ chọn phù hợp trên worker",
  unavailable: "không đọc được bộ chọn hoặc dữ liệu Git",
};
const order = {
  custom: "Có lệnh tùy chỉnh, giữ nguyên thứ tự.",
  unmatched: "Không có lệnh cấu hình khớp nhóm ưu tiên.",
  isolated: "CI cho PR giữ nguyên thứ tự trên cả base và head.",
  configured: "Giữ nguyên thứ tự đã cấu hình.",
  priority: "Lệnh ưu tiên theo số thứ tự trong cấu hình",
};

export default function AffectedCI({
  report,
  running,
}: {
  report: AffectedReport;
  running: boolean;
}) {
  if (report.mode === "stale")
    return (
      <p className="warning">
        Affected CI · Kết quả cũ không khớp SHA hoặc phiên hiện tại.
      </p>
    );
  const mode = {
    targeted: "Theo tệp thay đổi",
    full: "Đề xuất toàn bộ nhóm",
    unchanged: "Không có thay đổi",
    unsupported: "Kho chưa hỗ trợ",
    unavailable: "Chưa đủ dữ liệu",
  }[report.mode];
  const diff =
    report.diff_check === "failed"
      ? "Git phát hiện lỗi khoảng trắng hoặc dấu xung đột"
      : report.diff_check === "passed"
        ? "Git diff --check đạt"
        : "";
  const passed = report.results.filter((item) => item.exit_code === 0).length;
  const failed = report.results.length - passed;
  const remaining = report.prioritized.length - report.results.length;
  return (
    <details className="affected-ci" aria-label="Affected CI">
      <summary>
        <strong>Affected CI</strong> · {mode}
        {report.prioritized.length > 0 && (
          <span>
            {" "}
            · Ưu tiên {passed}/{report.prioritized.length} đạt
            {failed > 0 && <span className="error">, {failed} trượt</span>}
            {remaining > 0 && (
              <span>
                , {remaining} {running ? "đang chờ" : "chưa rõ"}
              </span>
            )}
          </span>
        )}
        {diff && (
          <span className={report.diff_check === "failed" ? "warning" : ""}>
            {" "}
            · {diff}
          </span>
        )}
      </summary>
      <small>
        <code title={report.base_sha}>{short(report.base_sha)}</code> →{" "}
        <code title={report.head_sha}>{short(report.head_sha)}</code> ·{" "}
        {date(report.observed_at)}
      </small>
      {report.reasons.length > 0 && (
        <p>
          {report.changed_paths !== null && (
            <>
              {report.changed_paths} đường dẫn
              {report.deleted_paths
                ? " (" + report.deleted_paths + " đã xóa)"
                : ""}{" "}
              ·{" "}
            </>
          )}
          {report.reasons.map((reason) => reasons[reason] ?? reason).join(", ")}
        </p>
      )}
      {report.mode !== "unchanged" && report.groups.length > 0 && (
        <p>
          Nhóm đề xuất ·{" "}
          {report.groups.map((group) => groups[group] ?? group).join(", ")}
        </p>
      )}
      <p>
        {order[report.order_reason]}
        {report.prioritized.map((number) => {
          const code = report.results.find(
            (item) => item.number === number,
          )?.exit_code;
          const status =
            code === undefined
              ? running
                ? "đang chờ"
                : "chưa có kết quả"
              : code === 0
                ? "đạt"
                : "trượt (mã " + code + ")";
          return (
            <span key={number}>
              {" "}
              · Lệnh {number} {status}
            </span>
          );
        })}
      </p>
      <small>
        Phản hồi sớm chỉ để tham khảo. Mọi lệnh nghiệm thu vẫn bắt buộc.
      </small>
    </details>
  );
}
