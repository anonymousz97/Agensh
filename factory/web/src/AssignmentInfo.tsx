import {
  optimizationSummary,
  origin,
  roleNames,
  runtimeName,
  type Assignment,
} from "./agents";
import type { Attempt, Usage } from "./types";
import { useObserved } from "./useObserved";

export function AssignmentInfo({
  value,
  preview = false,
}: {
  value: Assignment;
  preview?: boolean;
}) {
  if (value.error && !value.agent_role && preview)
    return <small className="error">{value.error}</small>;
  const profile = value.agent_profile;
  if (!profile || !value.agent_role) return null;
  return (
    <div className="agent-summary">
      <b>
        {roleNames[value.agent_role]} · {profile.model || "Mặc định worker"}
        {profile.effort ? " / " + profile.effort : ""}
      </b>
      <small>
        {preview ? "Dự kiến" : "Đã giao"} · {runtimeName(profile.runtime)} ·{" "}
        {origin(profile.model_source)}
      </small>
      {optimizationSummary(profile) && (
        <details>
          <summary>Tối ưu token</summary>
          <small>{optimizationSummary(profile)}</small>
        </details>
      )}
      {profile.fallback_reason && (
        <small>
          Dự phòng cho {profile.requested_model || "model mặc định"}
        </small>
      )}
    </div>
  );
}

export function AssignmentDetail({
  item,
  project,
}: {
  item: Attempt;
  project: string;
}) {
  const profile = item.agent_profile!;
  const { data, error } = useObserved<Usage>(
    item.generation
      ? "/projects/" + project + "/usage?attempt_id=" + item.id
      : "",
    item.ended_at ?? 0,
  );
  const reported = Array.from(
    new Set(
      data?.groups
        .filter((g) => g.measured > 0 && g.model !== "unknown")
        .map((g) => g.model),
    ),
  );
  return (
    <>
      <dt>Vai trò</dt>
      <dd>
        {roleNames[item.agent_role!]} · {origin(profile.role_source)}
      </dd>
      <dt>Model đã giao</dt>
      <dd>
        {profile.model || "Mặc định worker"} · {origin(profile.model_source)}
        {profile.fallback_reason && (
          <small>
            {" "}
            · dự phòng cho {profile.requested_model ?? "mặc định"} (
            {profile.fallback_reason === "disabled"
              ? "đã khóa"
              : "không có trong danh sách"}
            )
          </small>
        )}
      </dd>
      <dt>Model ghi nhận</dt>
      <dd>
        {error
          ? "Chưa đọc được dữ liệu"
          : reported.join(", ") || "Chưa có xác nhận từ telemetry"}
      </dd>
      <dt>Reasoning</dt>
      <dd>
        {profile.effort || "Theo runtime"} · {origin(profile.effort_source)}
      </dd>
      <dt>Hồ sơ</dt>
      <dd>
        Factory v{profile.versions.global} · Dự án v{profile.versions.project} ·{" "}
        {profile.permissions === "read-only" ? "Chỉ đọc" : "Đọc và sửa"}
      </dd>
      {optimizationSummary(profile) && (
        <>
          <dt>Tối ưu token</dt>
          <dd>{optimizationSummary(profile)}</dd>
        </>
      )}
      {!!profile.token_limit && (
        <>
          <dt>Ngân sách lượt</dt>
          <dd>
            {data?.measured_requests
              ? data.budget_tokens.toLocaleString("vi-VN")
              : "—"}{" "}
            / {profile.token_limit.toLocaleString("vi-VN")} token
          </dd>
        </>
      )}
    </>
  );
}
