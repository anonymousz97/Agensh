import {
  profileLabel,
  type AgentSettings,
  type AntigravityCatalog,
  type AntigravityProfile,
} from "./agents";
import { date, Panel } from "./components";

const problems = {
  offline:
    "Worker đang ngoại tuyến. Khởi động worker để đọc danh sách profile.",
  stale: "Dữ liệu profile đã cũ. Chờ worker cập nhật rồi tải lại.",
  unknown: "Worker chưa báo danh sách profile. Hãy tải lại sau ít giây.",
  unavailable:
    "Chưa có model khả dụng. Kiểm tra agy, mgy list và đăng nhập trên máy worker.",
  ready: "",
};

function Quotas({
  profile,
  compact = false,
}: {
  profile: AntigravityProfile;
  compact?: boolean;
}) {
  if (!profile.quotas.length)
    return <small>Chưa có số đo hạn mức từ agy usage.</small>;
  const groups = Array.from(new Set(profile.quotas.map((q) => q.group)));
  return (
    <div className="agy-limits">
      {groups.map((group) => (
        <div
          key={group}
          role="group"
          aria-label={profileLabel(profile.name) + " · " + group}
        >
          {compact ? (
            <strong className="agy-group">{group}</strong>
          ) : (
            <h4>{group}</h4>
          )}
          {profile.quotas
            .filter((q) => q.group === group)
            .map((q, i) => {
              const label =
                q.window === "Weekly Limit Remaining"
                  ? "Tuần"
                  : q.window === "Five Hour Limit Remaining"
                    ? "5 giờ"
                    : q.window;
              return (
                <div key={i} className="agy-limit">
                  <span>{label}</span>
                  <meter
                    min="0"
                    max="100"
                    value={q.remaining}
                    low={15}
                    high={50}
                    optimum={100}
                    aria-label={
                      profileLabel(profile.name) +
                      " · " +
                      group +
                      " · " +
                      label +
                      " còn lại"
                    }
                  />
                  <strong className={q.remaining === 0 ? "error" : ""}>
                    {q.remaining}%
                  </strong>
                  {!compact && (
                    <small>
                      {q.reset_at
                        ? "Đặt lại lúc " + date(q.reset_at)
                        : "Chưa có mốc đặt lại"}
                    </small>
                  )}
                </div>
              );
            })}
        </div>
      ))}
    </div>
  );
}

export function AntigravityAccounts({
  catalog,
  stale,
}: {
  catalog: AntigravityCatalog;
  stale: boolean;
}) {
  return (
    <Panel
      title="Antigravity"
      note={[
        "agy " + (catalog.version ?? "· chưa rõ phiên bản"),
        catalog.profiles.length + " profile",
        "Cập nhật " + date(catalog.observed_at),
      ].join(" · ")}
    >
      <div className="agy-accounts">
        <p>
          Chọn profile và model ở <strong>Tạo run → Antigravity</strong>. Mỗi
          run giữ nguyên một tài khoản. Để dùng nhiều tài khoản song song, hãy
          tạo các run riêng.
        </p>
        <small>
          Hạn mức còn lại do agy usage báo cho cả tài khoản. Token của từng task
          nằm ở tab Token burn.
        </small>
        {(stale || problems[catalog.status]) && (
          <p role="status" className="warning">
            {stale ? problems.stale : problems[catalog.status]}
          </p>
        )}
        {!stale &&
          catalog.profiles.map((profile) => (
            <section key={profile.name} className="agy-account">
              <div>
                <h3>{profileLabel(profile.name)}</h3>
                <small>
                  {profile.name === "@default" ? "Antigravity CLI" : "mgy"} ·{" "}
                  {profile.models.length
                    ? profile.models.length + " model"
                    : "Kiểm tra đăng nhập"}
                </small>
              </div>
              <Quotas profile={profile} />
              {!!profile.models.length && (
                <details>
                  <summary>Xem model</summary>
                  <ul>
                    {profile.models.map((m) => (
                      <li key={m.id}>
                        {m.name} <code>{m.id}</code>
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </section>
          ))}
      </div>
    </Panel>
  );
}

export function AntigravityFields({
  settings,
  error,
  reload,
  profile,
  change,
}: {
  settings?: AgentSettings;
  error?: string;
  reload: () => void;
  profile: string;
  change: (profile: string, model: string) => void;
}) {
  const catalog = settings?.antigravity;
  const current = catalog?.profiles.find((p) => p.name === profile);
  const unavailable =
    error ||
    (!settings
      ? "Đang tải profile…"
      : !catalog
        ? "Chỉ quản trị viên Factory có thể chọn tài khoản trên worker. Bạn có thể giao việc vào một run đã cấu hình."
        : problems[catalog.status]);
  const disabled = settings?.global.disabled_models ?? [];
  return (
    <fieldset className="agent-fields">
      <legend>Antigravity CLI</legend>
      {unavailable ? (
        <div role="status" className="agent-hint">
          {unavailable}
          {(error || catalog) && (
            <button type="button" onClick={reload}>
              Tải lại
            </button>
          )}
        </div>
      ) : (
        <div className="agent-grid">
          <label>
            Profile Antigravity
            <select
              required
              name="mgy_profile"
              value={profile}
              onChange={(e) => change(e.target.value, "")}
            >
              <option value="">Chọn tài khoản</option>
              {catalog?.profiles.map((p) => (
                <option key={p.name} value={p.name} disabled={!p.models.length}>
                  {profileLabel(p.name)}
                  {!p.models.length ? " · chưa sẵn sàng" : ""}
                </option>
              ))}
            </select>
          </label>
          <label>
            Model Antigravity
            <select
              key={profile}
              name="model"
              required
              disabled={!current}
              defaultValue=""
              onChange={(e) => change(profile, e.target.value)}
            >
              <option value="">Chọn model</option>
              {current?.models.map((m) => (
                <option
                  key={m.id}
                  value={m.id}
                  disabled={disabled.includes(m.id)}
                >
                  {m.name} · {m.id}
                  {disabled.includes(m.id) ? " · đã tắt" : ""}
                </option>
              ))}
            </select>
          </label>
          {current && (
            <div className="agent-wide">
              <small>
                Hạn mức tài khoản còn lại · {date(catalog?.observed_at ?? null)}
              </small>
              <Quotas profile={current} compact />
            </div>
          )}
          <small className="agent-wide">
            Mọi vai trò trong run dùng profile và model đã chọn. Factory không
            tự chuyển tài khoản khi hết hạn mức.
          </small>
        </div>
      )}
    </fieldset>
  );
}
