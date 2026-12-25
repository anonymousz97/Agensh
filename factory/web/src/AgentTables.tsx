import type { AgentSettings, Policy, Scope } from "./agents";
import {
  roleNames,
  inherited,
  optimizationSummary,
  runtimeName,
  complexities,
  kinds,
} from "./agents";
import { Panel, Empty } from "./components";
import type { EditTarget } from "./AgentEditor";

type Props = {
  settings: AgentSettings;
  scope: Scope;
  edit?: (target: EditTarget) => void;
};
export function Profiles({ settings, scope, edit }: Props) {
  const profiles = settings[scope].profiles;
  const worker = settings.registry.models.find((m) => m.default);
  return (
    <Panel
      title={scope === "global" ? "Hồ sơ chung" : "Hồ sơ theo dự án"}
      note="Mỗi task có một vai trò và một phiên riêng. Các vai trò có thể làm việc song song trong cùng run."
    >
      <div
        className="table-scroll"
        role="region"
        aria-label="Bảng vai trò"
        tabIndex={0}
      >
        <table className="profile-table">
          <thead>
            <tr>
              <th>Vai trò</th>
              <th>Model / Reasoning</th>
              <th>Runtime / Quyền</th>
              <th>Giới hạn</th>
              <th>Thiết lập</th>
            </tr>
          </thead>
          <tbody>
            {["default", ...settings.roles].map((role) => {
              const local = profiles[role];
              const effective = {
                ...inherited(settings, scope, role),
                ...local,
              };
              const model = effective.model || worker?.id;
              const blocked =
                model && settings.global.disabled_models?.includes(model);
              return (
                <tr key={role}>
                  <td>
                    <div className="agent-role">
                      <span aria-hidden="true">
                        {role === "default"
                          ? "∗"
                          : roleNames[role].slice(0, 2).toUpperCase()}
                      </span>
                      <div>
                        <strong>{roleNames[role]}</strong>
                        <small>
                          {role === "default"
                            ? "Mặc định theo phạm vi"
                            : role === "main"
                              ? "Agent chính"
                              : role === "helper"
                                ? "Agent phụ"
                                : effective.skills?.length
                                  ? effective.skills.length + " skills"
                                  : ""}
                        </small>
                      </div>
                    </div>
                  </td>
                  <td>
                    <strong>{model || "Mặc định worker"}</strong>{" "}
                    {blocked && <span className="error">Tạm khóa</span>}
                    <small>
                      {!effective.model && worker ? "Worker · " : ""}
                      {effective.effort ?? "Theo runtime"}
                      {effective.fallback_model
                        ? " · dự phòng " + effective.fallback_model
                        : ""}
                    </small>
                  </td>
                  <td>
                    {runtimeName(effective.runtime)}
                    <small>
                      {effective.permissions === "read-only"
                        ? "Chỉ đọc"
                        : "Đọc và sửa"}
                    </small>
                  </td>
                  <td>
                    {effective.token_limit
                      ? effective.token_limit.toLocaleString("vi-VN") + " token"
                      : "Theo dự án / run"}
                    <small>
                      {[
                        effective.max_concurrency
                          ? effective.max_concurrency + " song song"
                          : "",
                        effective.timeout ? effective.timeout + " giây" : "",
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </small>
                    {optimizationSummary(effective) && (
                      <small>{optimizationSummary(effective)}</small>
                    )}
                  </td>
                  <td>
                    <div className="agent-config">
                      <span className={local ? "agent-chip" : "muted"}>
                        {local ? "Đã đặt" : "Kế thừa"}
                      </span>
                      {edit && (
                        <button
                          aria-label={"Cấu hình " + roleNames[role]}
                          onClick={() => edit({ role })}
                        >
                          Cấu hình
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
    </Panel>
  );
}

export function Rules({
  settings,
  scope,
  edit,
  save,
}: { save: (change: Partial<Policy>) => void } & Props) {
  const { rules } = settings[scope];
  function move(index: number, delta: number) {
    const reordered = [...rules];
    [reordered[index], reordered[index + delta]] = [
      reordered[index + delta],
      reordered[index],
    ];
    save({ rules: reordered });
  }
  return (
    <Panel
      title="Quy tắc định tuyến"
      note="Vai trò chọn trên task có ưu tiên cao nhất. Quy tắc đầu tiên khớp sẽ được áp dụng."
      action={
        edit && (
          <button onClick={() => edit({ rule: rules.length })}>
            Thêm quy tắc
          </button>
        )
      }
    >
      {rules.length === 0 ? (
        <Empty title="Chưa có quy tắc riêng">
          {scope === "project" ? "Dự án dùng quy tắc chung của Factory. " : ""}
          Khi không có điều kiện khớp, task được giao cho Main Agent.
        </Empty>
      ) : (
        <div
          className="table-scroll"
          role="region"
          aria-label="Bảng quy tắc"
          tabIndex={0}
        >
          <table>
            <thead>
              <tr>
                <th>Loại việc</th>
                <th>Độ phức tạp</th>
                <th>Vai trò</th>
                {edit && <th>Thứ tự ưu tiên</th>}
              </tr>
            </thead>
            <tbody>
              {rules.map((rule, i) => (
                <tr key={i}>
                  <td>
                    <span className="mono">{i + 1} · </span>
                    {rule.kind ? kinds[rule.kind] : "Mọi loại"}
                  </td>
                  <td>
                    {rule.complexity
                      ? complexities[rule.complexity]
                      : "Mọi mức"}
                  </td>
                  <td>
                    <strong>{roleNames[rule.role]}</strong>
                  </td>
                  {edit && (
                    <td>
                      <div className="row-actions">
                        <button
                          disabled={i === 0}
                          aria-label={"Tăng ưu tiên quy tắc " + (i + 1)}
                          onClick={() => move(i, -1)}
                        >
                          ↑
                        </button>
                        <button
                          disabled={i === rules.length - 1}
                          aria-label={"Giảm ưu tiên quy tắc " + (i + 1)}
                          onClick={() => move(i, 1)}
                        >
                          ↓
                        </button>
                        <button onClick={() => edit({ rule: i })}>Sửa</button>
                      </div>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
