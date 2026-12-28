import { useState } from "react";
import { api, ApiError } from "./api";
import { complexities, kinds, origin, roleNames, runtimeName } from "./agents";
import { Modal, date, short } from "./components";
import { queueReason } from "./CapacityPanel";
import {
  deliveryNames,
  type Project,
  type RunRecord,
  type Task,
} from "./types";
import { useObserved } from "./useObserved";
import "./routing.css";

export type PoolRef = { id: string; name: string };
export type PoolBalance = {
  degraded: number;
  used: number | null;
  active: number;
  reserved: number;
  unconfirmed: number;
  unresolved: number;
  missing: number;
  available: number;
  overage: number;
  warning: string | null;
};
export type Rule = {
  run_id: string;
  kind?: string;
  role?: string;
  complexity?: string;
};
type Candidate = {
  name: string;
  run_id: string;
  rule: Rule;
  reason: string | null;
  runtime: string;
  model: string | null;
  permissions?: string;
  effort?: string | null;
  tester_model?: string;
  reservation_tokens: number;
  fallback_reason?: string;
  requested_model?: string;
};
export type RouteDecision = {
  selected: string | null;
  pool_id: string;
  pool_name: string;
  pool_version: number;
  role: string;
  role_source: string;
  kind: string;
  complexity: string;
  candidates: Candidate[];
  version: number;
  revision: string;
  base_sha: string | null;
  base_branch: string;
  observed_at: number;
  balance: PoolBalance;
  delivery: RunRecord["delivery"];
  workflow: string;
  affected_ci?: boolean;
  require_product_acceptance?: boolean;
  github_repo?: string | null;
};

export const exact = (value: number | null) =>
  value?.toLocaleString("vi-VN") ?? "—";

const reasons: Record<string, string> = {
  dependencies: "Phụ thuộc chưa được nghiệm thu",
  profile_unavailable: "Model, quyền hoặc mức suy luận không phù hợp",
  model_disabled: "Quản trị viên đã tắt model",
  rule_mismatch: "Không khớp điều kiện của run",
  task_override: "Không khớp model hoặc mức suy luận đã chọn trên task",
  tester_unavailable: "Chưa xác nhận được model hoặc quota của Tester",
  policy_changed: "Cấu hình bàn giao của dự án đã đổi",
  run_expired: "Run đã hết thời gian",
  mirror_unknown: "Chưa đọc được SHA của mirror",
  pool_queued: "Lượt đang chờ đã cần phần còn lại của quỹ",
  run_queued: "Đã có việc chờ các slot còn lại của run",
};
export const reasonText = (reason: string) =>
  reasons[reason] ?? queueReason(reason);

export function ruleLabel(rule: Rule) {
  return (
    [
      rule.role && roleNames[rule.role],
      rule.kind && kinds[rule.kind],
      rule.complexity && complexities[rule.complexity],
    ]
      .filter(Boolean)
      .join(" · ") || "Mọi công việc"
  );
}

export function RouteEvidence({ decision: d }: { decision: RouteDecision }) {
  return (
    <div className="routing-evidence">
      <p>
        <b>{d.pool_name}</b> · v{d.pool_version} · {date(d.observed_at)}
      </p>
      <p>
        {roleNames[d.role]} ({origin(d.role_source)}) · {kinds[d.kind]} ·{" "}
        {complexities[d.complexity]}
      </p>
      <p>
        {deliveryNames[d.delivery]}
        {d.github_repo && " · " + d.github_repo} · {d.base_branch} @{" "}
        <code title={d.base_sha ?? undefined}>{short(d.base_sha)}</code> ·{" "}
        {d.workflow}
        {d.affected_ci && " · Affected CI"}
        {d.require_product_acceptance && " · Nghiệm thu từng tiêu chí"}
      </p>
      <small>
        Còn {exact(d.balance.available)} token khi đánh giá. Ưu tiên run đầu
        tiên đáp ứng đủ điều kiện.
      </small>
      <ol className="routing-list">
        {d.candidates.map((c) => (
          <li
            key={c.run_id}
            className={c.run_id === d.selected ? "chosen" : undefined}
          >
            <div>
              <strong>{c.name}</strong> · <code>{short(c.run_id)}</code> ·{" "}
              {runtimeName(c.runtime)}
              {c.model && " · " + c.model}
              {c.effort && " / " + c.effort}
            </div>
            <small>
              {ruleLabel(c.rule)}
              {c.permissions &&
                (c.permissions === "read-only"
                  ? " · Chỉ đọc"
                  : " · Đọc và sửa")}
              {c.fallback_reason &&
                " · Model dự phòng cho " + c.requested_model}
              {c.tester_model && " · Tester dùng " + c.tester_model}
            </small>
            <div className={c.reason ? "muted" : undefined}>
              {c.reason ? (
                reasonText(c.reason)
              ) : c.run_id === d.selected ? (
                <b>
                  Được chọn · Giữ chỗ {exact(c.reservation_tokens)} token khi
                  cấp slot
                </b>
              ) : (
                "Đủ điều kiện · Ưu tiên sau"
              )}
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}

export function RouteDialog({
  project,
  task,
  pools,
  close,
  done,
  stale,
}: {
  project: Project;
  task: Task;
  pools: PoolRef[];
  close: () => void;
  done: () => void;
  stale: boolean;
}) {
  const [pool, select] = useState(pools[0].id);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [key] = useState(() => crypto.randomUUID());
  const url = "/projects/" + project.id + "/tasks/" + task.id + "/route";
  const {
    data,
    error: failure,
    reload,
  } = useObserved<RouteDecision>(url + "?pool_id=" + pool, 0);
  const changed = !!data && data.version !== task.version;
  const selected = data?.candidates.find((c) => c.run_id === data.selected);
  async function submit() {
    if (!data?.selected || busy || stale || changed) return;
    setBusy(true);
    setError("");
    try {
      await api(url, {
        pool_id: pool,
        version: task.version,
        revision: data.revision,
        expected_base_sha: data.base_sha,
        idempotency_key: key,
      });
      done();
    } catch (reason) {
      setError(
        reason instanceof ApiError && reason.status === 409
          ? "Chưa thể giao theo đề xuất này. Kiểm tra lại trước khi xác nhận. " +
              reason.message
          : String(reason),
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title="Chọn run theo quỹ" close={busy ? () => {} : close}>
      <div className="form detail">
        <p>
          <b>{task.title}</b> · {project.name}
        </p>
        <label>
          Quỹ định tuyến
          <select
            value={pool}
            disabled={busy}
            onChange={(e) => {
              select(e.target.value);
              setError("");
            }}
          >
            {pools.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
        {!data && !failure && <p role="status">Đang kiểm tra lựa chọn…</p>}
        {data && (
          <>
            <RouteEvidence decision={data} />
            {selected ? (
              <p>
                Giao vào <b>{selected.name}</b>.{" "}
                {data.workflow === "manual"
                  ? "Run này không có Tester độc lập."
                  : data.workflow === "adaptive"
                    ? "Tester có thể dùng thêm token tùy mức rủi ro."
                    : "Tester độc lập sẽ dùng thêm token."}
                {data.delivery === "github" &&
                  " Worker có thể đẩy nhánh và mở PR trên GitHub.com."}{" "}
                Sau khi giao, Factory giữ nguyên run và model.
              </p>
            ) : (
              <p role="status" className="warning">
                Chưa có run phù hợp. Xem lý do từng lựa chọn rồi kiểm tra lại.
              </p>
            )}
          </>
        )}
        {(failure || error || stale || changed) && (
          <p className="error" role="alert">
            {failure ||
              error ||
              "Dữ liệu công việc đã đổi hoặc chưa cập nhật. Đóng hộp thoại và tải lại công việc."}
          </p>
        )}
        <div className="row-actions">
          <button
            className="primary"
            disabled={!selected || busy || stale || changed || !!error}
            onClick={submit}
          >
            {busy ? "Đang giao…" : "Xác nhận giao · Dùng token"}
          </button>
          <button
            disabled={busy}
            onClick={() => {
              setError("");
              reload();
            }}
          >
            Kiểm tra lại
          </button>
        </div>
      </div>
    </Modal>
  );
}
