import { useState, type FormEvent } from "react";
import { Modal } from "./components";
import { ModelFields, ModelSelect, Choices, modelChoice } from "./ModelFields";
import {
  roleNames,
  kinds,
  complexities,
  practices,
  inherited,
  runtimeName,
} from "./agents";
import type {
  AgentSettings,
  Scope,
  AgentProfile,
  Policy,
  Rule,
} from "./agents";

export type EditTarget =
  { role: string } | { rule: number } | { model: string };
type Props = {
  settings: AgentSettings;
  scope: Scope;
  target: EditTarget;
  close: () => void;
  save: (change: Partial<Policy>) => Promise<void>;
};

function ProfileFields({
  settings,
  scope,
  role,
}: Pick<Props, "scope" | "settings"> & { role: string }) {
  const current = settings[scope].profiles[role] ?? {};
  const parent = inherited(settings, scope, role);
  const model =
    parent.model ?? settings.registry.models.find((m) => m.default)?.id;
  const [customSkills, setSkills] = useState(current.skills !== undefined);
  return (
    <>
      <div className="agent-grid">
        <ModelFields
          settings={settings}
          choice={current}
          inherited={{ ...parent, model }}
        />
        <label>
          Runtime
          <select name="runtime" defaultValue={current.runtime ?? ""}>
            <option value="">Kế thừa · {runtimeName(parent.runtime)}</option>
            <option value="agensh">Agensh ACP</option>
            <option value="codex">Codex exec</option>
          </select>
        </label>
        <label>
          Quyền trên repo
          <select name="permissions" defaultValue={current.permissions ?? ""}>
            <option value="">
              Kế thừa ·{" "}
              {parent.permissions === "read-only" ? "Chỉ đọc" : "Đọc và sửa"}
            </option>
            <option value="read-only">Chỉ đọc · run nội bộ</option>
            <option value="workspace-write">Đọc và sửa trong checkout</option>
          </select>
        </label>
        <small className="agent-wide">
          Chọn runtime “Theo vai trò” khi tạo run để dùng thiết lập này. Factory
          luôn chạy lệnh nghiệm thu của dự án.
        </small>
      </div>
      <fieldset className="agent-fields">
        <legend>Ngân sách và dự phòng</legend>
        <div className="agent-grid">
          <label>
            Token tối đa mỗi lượt
            <input
              type="number"
              name="token_limit"
              min={0}
              max={2000000000}
              defaultValue={current.token_limit}
              placeholder={
                "Kế thừa · " + (parent.token_limit || "không giới hạn thêm")
              }
            />
          </label>
          <label>
            Số lượt song song
            <input
              type="number"
              name="max_concurrency"
              min={0}
              max={32}
              defaultValue={current.max_concurrency}
              placeholder={
                "Kế thừa · " + (parent.max_concurrency || "theo dự án")
              }
            />
          </label>
          <label>
            Timeout agent (giây)
            <input
              type="number"
              name="timeout"
              min={1}
              max={86400}
              defaultValue={current.timeout ?? ""}
              placeholder={"Kế thừa · " + (parent.timeout ?? "theo run")}
            />
          </label>
          <ModelSelect
            settings={settings}
            label="Model dự phòng"
            name="fallback_model"
            initial={current.fallback_model}
            placeholder={"Kế thừa · " + (parent.fallback_model || "tắt")}
            allowNone
          />
          <small className="agent-wide">
            Để trống để kế thừa. Số 0 bỏ hạn mức riêng. Mỗi vai trò chia sẻ số
            lượt song song trong một dự án. Worker yêu cầu dừng khi đo đủ token,
            nên thực tế có thể vượt ngưỡng. Timeout luôn chịu giới hạn của run
            hoặc host.
          </small>
          <small className="agent-wide">
            Chỉ chuyển model trước khi giao nếu model chính bị tạm khóa hoặc
            biến mất khỏi danh sách mới nhất. Không tự chạy lại lượt đã bắt đầu.
          </small>
        </div>
      </fieldset>
      <label>
        Chỉ dẫn bổ sung cho agent
        <textarea
          name="instructions"
          maxLength={4000}
          rows={3}
          defaultValue={current.instructions}
          placeholder="Kế thừa nếu để trống. Không nhập khóa hoặc mật khẩu."
        />
      </label>
      <fieldset className="agent-fields">
        <legend>Skills · hướng dẫn trong prompt</legend>
        <div className="agent-practices">
          <label>
            <input
              type="checkbox"
              name="customSkills"
              checked={customSkills}
              onChange={(e) => setSkills(e.target.checked)}
            />
            Chọn riêng
          </label>
          {settings.skills.map((name) => (
            <label key={name}>
              <input
                type="checkbox"
                disabled={!customSkills}
                name="skills"
                value={name}
                defaultChecked={(
                  current.skills ??
                  parent.skills ??
                  []
                ).includes(name)}
              />
              {practices[name]}
            </label>
          ))}
        </div>
      </fieldset>
    </>
  );
}

function profileFrom(form: FormData): AgentProfile {
  const data: Record<string, unknown> = { ...modelChoice(form) };
  for (const key of ["timeout", "max_concurrency", "token_limit"])
    if (form.get(key)) data[key] = Number(form.get(key));
  for (const key of [
    "permissions",
    "runtime",
    "instructions",
    "fallback_model",
  ]) {
    const value = String(form.get(key) ?? "").trim();
    if (value)
      data[key] = key === "fallback_model" && value === "_off" ? "" : value;
  }
  if (form.has("customSkills")) data.skills = form.getAll("skills");
  return Object.fromEntries(Object.entries(data).filter(([, v]) => v != null));
}

function RuleFields({
  settings,
  rule,
}: {
  settings: AgentSettings;
  rule?: Rule;
}) {
  return (
    <>
      <div className="agent-grid">
        <label>
          Loại việc
          <select name="kind" defaultValue={rule?.kind ?? ""}>
            <option value="">Mọi loại</option>
            <Choices values={settings.kinds} labels={kinds} />
          </select>
        </label>
        <label>
          Độ phức tạp
          <select name="complexity" defaultValue={rule?.complexity ?? ""}>
            <option value="">Mọi mức</option>
            <Choices values={settings.complexities} labels={complexities} />
          </select>
        </label>
      </div>
      <label>
        Vai trò
        <select name="role" defaultValue={rule?.role ?? "main"}>
          <Choices values={settings.roles} labels={roleNames} />
        </select>
      </label>
      <small>
        Chọn ít nhất một điều kiện. Factory dùng quy tắc khớp đầu tiên của dự
        án, sau đó mới xét quy tắc chung.
      </small>
    </>
  );
}

export function AgentEditor({ settings, scope, target, save, close }: Props) {
  const policy = settings[scope];
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const disabled = policy.disabled_models ?? [];
  const disable = "model" in target && !disabled.includes(target.model);
  const title =
    "role" in target
      ? roleNames[target.role]
      : "rule" in target
        ? "Quy tắc định tuyến"
        : disable
          ? "Tạm khóa model"
          : "Mở lại model";
  const existing =
    "role" in target
      ? policy.profiles[target.role]
      : "rule" in target
        ? policy.rules[target.rule]
        : null;
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const action = (
      (event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null
    )?.value;
    setBusy(true);
    setError("");
    try {
      if ("role" in target) {
        const profiles = { ...policy.profiles };
        const profile = profileFrom(form);
        if (action === "reset" || !Object.keys(profile).length)
          delete profiles[target.role];
        else profiles[target.role] = profile;
        await save({ profiles });
      } else if ("rule" in target) {
        const rules = [...policy.rules];
        if (action === "reset") rules.splice(target.rule, 1);
        else {
          const kind = String(form.get("kind")),
            complexity = String(form.get("complexity"));
          if (!kind && !complexity)
            throw new Error("Chọn loại việc hoặc độ phức tạp.");
          rules[target.rule] = {
            role: String(form.get("role")),
            kind: kind || undefined,
            complexity: complexity || undefined,
          };
        }
        await save({ rules });
      } else {
        await save({
          disabled_models: disable
            ? [...disabled, target.model]
            : disabled.filter((id) => id !== target.model),
        });
      }
    } catch (reason) {
      setError(String(reason));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal
      title={title + " · " + (scope === "global" ? "Toàn Factory" : "Dự án")}
      close={busy ? () => {} : close}
    >
      <form className="form agent-form" onSubmit={submit}>
        {"role" in target ? (
          <ProfileFields settings={settings} scope={scope} role={target.role} />
        ) : "rule" in target ? (
          <RuleFields settings={settings} rule={policy.rules[target.rule]} />
        ) : (
          <p>
            Thay đổi trạng thái của <b>{target.model}</b> cho các lần giao mới
            trong mọi dự án. Lượt đã xếp hàng và đang chạy giữ nguyên cấu hình.
          </p>
        )}
        {scope === "global" && !("model" in target) && (
          <small>
            Thay đổi áp dụng cho mọi dự án đang kế thừa cấu hình này.
          </small>
        )}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <div className="row-actions">
          <button className="primary" disabled={busy}>
            {busy
              ? "Đang lưu…"
              : "role" in target
                ? "Lưu hồ sơ"
                : "rule" in target
                  ? "Lưu quy tắc"
                  : title}
          </button>
          {existing && (
            <button value="reset" formNoValidate disabled={busy}>
              {"role" in target ? "Đặt lại về kế thừa" : "Xóa quy tắc"}
            </button>
          )}
        </div>
      </form>
    </Modal>
  );
}
