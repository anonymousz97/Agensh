import { useState } from "react";
import type { AgentChoice, AgentSettings, TaskAgent } from "./agents";
import { complexities, kinds, roleNames } from "./agents";
import { useObserved } from "./useObserved";

export function Choices({
  values,
  labels,
}: {
  values: string[];
  labels: Record<string, string>;
}) {
  return (
    <>
      {values.map((key) => (
        <option key={key} value={key}>
          {labels[key] ?? key}
        </option>
      ))}
    </>
  );
}

export function ModelSelect({
  settings,
  initial,
  label,
  name,
  placeholder,
  change,
  allowNone = false,
}: {
  settings: AgentSettings;
  initial?: string | null;
  label: string;
  name: string;
  placeholder: string;
  change?: (id: string) => void;
  allowNone?: boolean;
}) {
  const list = settings.registry.models;
  const disabled = settings.global.disabled_models ?? [];
  const value = initial === "" && allowNone ? "_off" : (initial ?? "");
  const [off, setOff] = useState(value === "_off");
  if (!list.length)
    return (
      <div>
        <label>
          {label}
          <input
            name={name}
            defaultValue={initial ?? ""}
            disabled={off}
            maxLength={120}
            placeholder={placeholder}
            onChange={(e) => change?.(e.target.value.trim())}
          />
        </label>
        {allowNone && (
          <div className="agent-practices">
            <label>
              <input
                type="checkbox"
                checked={off}
                onChange={(e) => setOff(e.target.checked)}
              />
              Tắt dự phòng
            </label>
            {off && <input type="hidden" name={name} value="_off" />}
          </div>
        )}
      </div>
    );
  return (
    <label>
      {label}
      <select
        name={name}
        defaultValue={value}
        onChange={(e) => change?.(e.target.value)}
      >
        <option value="">{placeholder}</option>
        {allowNone && <option value="_off">Tắt dự phòng</option>}
        {initial && !list.some((m) => m.id === initial) && (
          <option value={initial}>{initial} · chưa thấy trên worker</option>
        )}
        {list.map((m) => (
          <option
            key={m.id}
            value={m.id}
            disabled={disabled.includes(m.id) && initial !== m.id}
          >
            {m.id}
            {disabled.includes(m.id)
              ? " · tạm khóa"
              : m.default
                ? " · mặc định"
                : ""}
          </option>
        ))}
      </select>
    </label>
  );
}

export function ModelFields({
  settings,
  choice,
  inherited = {},
}: {
  settings: AgentSettings;
  choice?: AgentChoice | null;
  inherited?: AgentChoice;
}) {
  const [selected, select] = useState(choice?.model ?? "");
  const [effort, changeEffort] = useState(choice?.effort ?? "");
  const models = settings.registry.models;
  const model = models.find((m) => m.id === (selected || inherited.model));
  const efforts =
    model?.efforts ??
    (models.length
      ? Array.from(new Set(models.flatMap((m) => m.efforts)))
      : ["low", "medium", "high", "xhigh", "max"]);
  return (
    <>
      <ModelSelect
        settings={settings}
        name="model"
        label="Model"
        initial={choice?.model}
        placeholder={
          inherited.model ? "Kế thừa · " + inherited.model : "Kế thừa"
        }
        change={select}
      />
      <label>
        Reasoning effort
        <select
          name="effort"
          value={effort}
          onChange={(e) => changeEffort(e.target.value)}
        >
          <option value="">
            {inherited.effort ? "Kế thừa · " + inherited.effort : "Kế thừa"}
          </option>
          {effort && !efforts.includes(effort) && (
            <option value={effort}>
              {effort}
              {models.length ? " · không hỗ trợ" : ""}
            </option>
          )}
          {efforts.map((level) => (
            <option key={level} value={level}>
              {level}
            </option>
          ))}
        </select>
      </label>
      {model && effort && !efforts.includes(effort) && (
        <small className="error">
          Hãy chọn mức reasoning được model này hỗ trợ.
        </small>
      )}
      {!models.length && (
        <small className="agent-wide">
          Chưa có danh sách từ worker. Có thể nhập ID model thủ công.
        </small>
      )}
    </>
  );
}

export function OverrideFields({
  project,
  task,
  forTask = false,
  antigravity,
}: {
  project: string;
  task?: TaskAgent | null;
  forTask?: boolean;
  antigravity?: string | null;
}) {
  const { data, error } = useObserved<AgentSettings>(
    "/projects/" + project + "/agents",
    0,
  );
  return (
    <fieldset className="agent-fields">
      <legend>{forTask ? "Phân công agent" : "Model cho run"}</legend>
      <div className="agent-grid">
        {forTask && (
          <>
            <label className="agent-wide">
              Vai trò
              <select name="role" defaultValue={task?.role ?? ""}>
                <option value="">
                  Tự động theo quy tắc · mặc định Main Agent
                </option>
                <Choices
                  values={data?.roles ?? Object.keys(roleNames).slice(1)}
                  labels={roleNames}
                />
              </select>
            </label>
            <label>
              Loại việc
              <select name="kind" defaultValue={task?.kind ?? "general"}>
                <Choices
                  values={data?.kinds ?? Object.keys(kinds)}
                  labels={kinds}
                />
              </select>
            </label>
            <label>
              Độ phức tạp
              <select
                name="complexity"
                defaultValue={task?.complexity ?? "normal"}
              >
                <Choices
                  values={data?.complexities ?? Object.keys(complexities)}
                  labels={complexities}
                />
              </select>
            </label>
          </>
        )}
        {antigravity ? (
          <small className="agent-wide">
            Run Antigravity dùng <strong>{antigravity}</strong> cho mọi vai trò.
            {(task?.model || task?.effort) && (
              <label className="form-check">
                <input type="checkbox" required />
                Bỏ model và reasoning của Codex trên task này khi lưu
              </label>
            )}
            <input type="hidden" name="model" value="" />
            <input type="hidden" name="effort" value="" />
          </small>
        ) : data ? (
          <ModelFields settings={data} choice={task} />
        ) : (
          <small role="status" className="agent-wide">
            {error || "Đang tải model…"}
          </small>
        )}
        {!antigravity && (
          <small className="agent-wide">
            {forTask
              ? "Lựa chọn trên task ưu tiên hơn run và hồ sơ."
              : "Để kế thừa nếu mỗi vai trò dùng model riêng. Model chọn ở đây áp dụng cho cả run, trừ task có lựa chọn riêng."}
          </small>
        )}
      </div>
    </fieldset>
  );
}

export function modelChoice(form: FormData, previous?: AgentChoice | null) {
  return {
    model: form.has("model")
      ? String(form.get("model")).trim() || null
      : previous?.model,
    effort: form.has("effort") ? form.get("effort") || null : previous?.effort,
  };
}
