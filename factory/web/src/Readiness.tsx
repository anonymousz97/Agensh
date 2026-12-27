import { useState } from "react";
import { api } from "./api";
import { date, labels, short } from "./components";
import type { Project, RunRecord } from "./types";
import { useObserved } from "./useObserved";
import "./readiness.css";

export type CheckAdvice = {
  kinds: string[];
  targets: number;
  outside: number | null;
  modules: number;
  warnings: string[];
};
type Pair = {
  state: string;
  ahead: number | null;
  behind: number | null;
};
type PolicyDiff = {
  run_id: string | null;
  run_name: string | null;
  checks_changed: boolean;
  positions: number[];
  other_kinds: string[];
  setup_changed: boolean;
};
type Snapshot = {
  observed_at: number;
  git: {
    warnings: string[];
    mirror_sha: string | null;
    source_sha: string | null;
    upstream_sha: string | null;
    upstream_updated_at: number | null;
    upstream_ref: string | null;
    mirror_source: Pair;
    mirror_upstream: Pair;
    source_upstream: Pair;
    pending_sync: { id: string; status: string } | null;
    local: boolean;
  };
  checks: CheckAdvice;
  compared: PolicyDiff | null;
  scope_available: boolean;
};

const notes: Record<string, string> = {
  missing_checks: "Dự án chưa có lệnh nghiệm thu.",
  syntax_only: "Bộ lệnh chỉ kiểm tra cú pháp.",
  no_tests: "Chưa nhận diện được lệnh chạy test chức năng.",
  unknown_checks: "Có lệnh cần kiểm tra thủ công.",
  frozen_tree:
    "Lệnh Git yêu cầu cây tệp giống hệt commit đã ghim. Hãy xem lại nếu cần sửa mã.",
  scope_mismatch: "Các tệp được nêu có thể nằm ngoài phạm vi kiểm thử.",
  scope_partial: "Một số tệp có thể nằm ngoài phạm vi kiểm thử.",
  scope_unknown: "Chưa xác định được phạm vi của bộ test.",
  mirror_unknown: "Không xác định được commit Factory sẽ dùng.",
  sync_pending: "Có lượt đồng bộ chưa hoàn tất.",
  source_newer: "Nguồn có commit mới chưa vào mirror.",
  source_diverged: "Mirror và nguồn đã phân kỳ.",
  source_unrelated: "Mirror và nguồn không có lịch sử chung.",
  source_unknown: "Chưa đối chiếu được mirror với nhánh nguồn.",
  upstream_newer: "Upstream đã lưu có commit mới hơn mirror.",
  upstream_diverged: "Mirror và upstream đã lưu đã phân kỳ.",
  upstream_unrelated: "Không có lịch sử chung với upstream đã lưu.",
  upstream_unknown: "Không xác định được chênh lệch với upstream đã lưu.",
  registered_remote: "Nguồn từ xa. Kiểm tra phiên bản trong Git tree.",
};
const kinds: Record<string, string> = {
  test: "test",
  syntax: "cú pháp",
  build: "build",
  lint: "lint",
  setup: "cài đặt",
  unknown: "chưa rõ",
  diff: "Git diff",
  frozen: "khóa cây tệp",
};

function messages(codes: string[]) {
  return codes
    .filter(
      (k) =>
        k !== "no_tests" ||
        !codes.some((code) => ["missing_checks", "syntax_only"].includes(code)),
    )
    .map((k) => notes[k] ?? k);
}

export function ScopeNote({
  checks,
  delivered = false,
}: {
  checks?: CheckAdvice;
  delivered?: boolean;
}) {
  if (!checks) return null;
  const hasScope = checks.warnings.some(
    (k) => k === "scope_mismatch" || k === "scope_partial",
  );
  if (!hasScope && !delivered) return null;
  return (
    <small className={hasScope ? "scope-warning" : "muted"}>
      {hasScope ? (
        <>
          {checks.outside}/{checks.targets}{" "}
          {delivered ? "tệp thay đổi" : "đường dẫn nêu trong việc"} có thể nằm
          ngoài phạm vi kiểm thử.
        </>
      ) : (
        <>
          {checks.targets} tệp thay đổi · {checks.modules} phạm vi nhận diện từ
          lệnh. Không đo độ bao phủ thực tế.
        </>
      )}
      {delivered &&
        " " +
          messages(
            checks.warnings.filter(
              (k) => !["scope_partial", "scope_mismatch"].includes(k),
            ),
          ).join(" ")}
    </small>
  );
}

export function ChangeScope({
  project,
  attempt,
}: {
  project: string;
  attempt: string;
}) {
  const { data, error } = useObserved<Snapshot>(
    "/projects/" +
      project +
      "/readiness?attempt_id=" +
      encodeURIComponent(attempt),
    0,
  );
  if (error || data?.scope_available === false)
    return <small>Không đủ dữ liệu để đối chiếu phạm vi diff.</small>;
  return <ScopeNote checks={data?.checks} delivered />;
}

function comparison(pair: Pair) {
  switch (pair.state) {
    case "same":
      return "cùng commit";
    case "ahead":
      return "bên trái đi trước " + pair.ahead + " commit";
    case "behind":
      return "bên trái chậm " + pair.behind + " commit";
    case "diverged":
      return (
        "phân kỳ · riêng mỗi bên " +
        pair.ahead +
        " / " +
        pair.behind +
        " commit"
      );
    case "unrelated":
      return "không có lịch sử chung";
    default:
      return "chưa đủ dữ liệu";
  }
}

export function useReadiness(
  project: Project,
  run?: RunRecord | null,
  observed = 0,
) {
  return useObserved<Snapshot>(
    "/projects/" +
      project.id +
      "/readiness" +
      (run ? "?run_id=" + encodeURIComponent(run.id) : ""),
    Math.floor(observed / 45),
  );
}

export function Readiness({
  state,
  inspect,
}: {
  state: ReturnType<typeof useReadiness>;
  inspect?: (id: string) => void;
}) {
  const { data, error, reload } = state;
  if (error)
    return (
      <div className="readiness">
        <span className="scope-warning">
          Chưa kiểm tra được phiên bản và lệnh nghiệm thu.
        </span>{" "}
        <button type="button" onClick={() => reload()}>
          Thử lại
        </button>
      </div>
    );
  if (!data)
    return (
      <small className="muted">Đang đối chiếu Git và lệnh nghiệm thu…</small>
    );
  const { git, checks, compared } = data;
  const alerts = messages([...git.warnings, ...checks.warnings]);
  const changed =
    compared && (compared.checks_changed || compared.setup_changed);
  const pending = git.pending_sync;
  return (
    <details className="readiness" aria-label="Kiểm tra trước khi giao">
      <summary>
        <strong>
          Mirror{" "}
          <code title={git.mirror_sha ?? ""}>{short(git.mirror_sha)}</code>
        </strong>
        {" · "}
        {checks.kinds.length} lệnh nghiệm thu
        {changed && (
          <span className="scope-warning">
            {" "}
            ·{" "}
            {compared.run_id ? "Khác run gần nhất" : "Run khác cấu hình dự án"}
          </span>
        )}
        {alerts.length > 0 && (
          <span className="scope-warning">
            {" "}
            · {alerts[0]}
            {alerts.length > 1 && " (+" + (alerts.length - 1) + ")"}
          </span>
        )}
      </summary>
      <div className="readiness-body">
        {alerts.length > 0 && (
          <ul>
            {alerts.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        )}
        {pending && (
          <div>
            Đồng bộ {short(pending.id)} ·{" "}
            {labels[pending.status] ?? pending.status}{" "}
            {inspect && (
              <button
                type="button"
                className="text-button"
                onClick={() => inspect(pending.id)}
              >
                Xem lượt đồng bộ
              </button>
            )}
          </div>
        )}
        <div>
          <strong>Phiên bản Git</strong>
          <p>Factory lấy mã từ mirror. Nguồn chỉ gồm các commit đã lưu.</p>
          {git.local && (
            <p>
              Mirror và nguồn{" "}
              <code title={git.source_sha ?? ""}>{short(git.source_sha)}</code>{" "}
              · {comparison(git.mirror_source)}
            </p>
          )}
          {git.upstream_ref ? (
            <>
              <p>
                {git.upstream_ref}{" "}
                <code title={git.upstream_sha ?? ""}>
                  {short(git.upstream_sha)}
                </code>{" "}
                ·{" "}
                {git.upstream_updated_at
                  ? "Cập nhật ref " + date(git.upstream_updated_at)
                  : "Chưa có thời điểm cập nhật ref"}
              </p>
              <p>Mirror và upstream · {comparison(git.mirror_upstream)}</p>
              <p>Nguồn và upstream · {comparison(git.source_upstream)}</p>
              <p>
                Chỉ đọc upstream đã lưu trên máy. Máy chủ có thể đã thay đổi.
              </p>
            </>
          ) : (
            git.local && <p>Chưa có thông tin về nhánh upstream.</p>
          )}
        </div>
        <div>
          <strong>Lệnh nghiệm thu</strong>
          <p>
            {checks.kinds
              .map((k, i) => i + 1 + ". " + (kinds[k] ?? k))
              .join(" · ") || "Chưa cấu hình"}
          </p>
          {changed && (
            <>
              <p>
                So với{" "}
                {compared.run_id
                  ? "run " + compared.run_name
                  : "cấu hình dự án hiện tại"}
                {compared.checks_changed &&
                  " · Lệnh khác ở vị trí " + compared.positions.join(", ")}
                {compared.setup_changed && " · Lệnh chuẩn bị đã thay đổi"}
              </p>
              {compared.checks_changed && (
                <p>
                  {compared.positions
                    .map(
                      (n) =>
                        n +
                        ". " +
                        (kinds[compared.other_kinds[n - 1]] ?? "chưa có") +
                        " → " +
                        (kinds[checks.kinds[n - 1]] ?? "đã bỏ"),
                    )
                    .join(" · ")}
                </p>
              )}
            </>
          )}
          <p>
            Phân tích từ tên và đối số lệnh. Hãy kiểm tra nội dung script và kết
            quả chạy thực tế.
          </p>
        </div>
        <div className="readiness-time">
          <small>Đọc trên máy lúc {date(data.observed_at)}</small>
          <button type="button" onClick={() => reload()}>
            Đối chiếu lại
          </button>
        </div>
      </div>
    </details>
  );
}

export function PreviewChecks({
  project,
  run,
  goal,
  draft,
}: {
  project: string;
  run?: string;
  goal?: string;
  draft?: string;
}) {
  const [result, show] = useState<{
    input: string;
    message: string;
    warn: boolean;
  }>();
  const [busy, setBusy] = useState(false);
  const input = JSON.stringify([project, run, goal, draft]);
  async function submit() {
    setBusy(true);
    try {
      const checks = draft === undefined ? undefined : JSON.parse(draft);
      if (draft !== undefined && !Array.isArray(checks))
        throw new Error("JSON");
      const response = await api<{ checks: CheckAdvice }>(
        "/projects/" + project + "/readiness/preview",
        { run_id: run, goal, checks },
      );
      const warnings = messages(response.checks.warnings);
      const info = goal ? response.checks.targets + " đường dẫn. " : "";
      show({
        input,
        message:
          info +
          (warnings.join(" ") ||
            "Chưa thấy bất thường từ đối số lệnh. Cần chạy kiểm thử để xác nhận."),
        warn: warnings.length > 0,
      });
    } catch {
      show({
        input,
        message:
          draft === undefined
            ? "Chưa đối chiếu được phạm vi."
            : "Không đọc được danh sách lệnh. Kiểm tra mảng JSON argv.",
        warn: true,
      });
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="policy-preview">
      <button
        type="button"
        disabled={busy || (draft === undefined && !goal?.trim())}
        onClick={submit}
      >
        {draft === undefined ? "Kiểm tra phạm vi" : "Đánh giá lệnh"}
      </button>
      {result?.input === input && (
        <small
          role="status"
          className={result.warn ? "scope-warning" : "muted"}
        >
          {result.message}
        </small>
      )}
    </div>
  );
}
