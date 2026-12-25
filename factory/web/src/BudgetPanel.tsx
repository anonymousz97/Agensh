import { useState, type FormEvent } from "react";
import { api } from "./api";
import { date, Modal } from "./components";
import type { Budget, Project, RunRecord, System } from "./types";

const fmt = (tokens: number) => tokens.toLocaleString("vi-VN");
const notes = {
  near_limit: "Còn tối đa 20%",
  exhausted: "Đã hết ngân sách",
  reserved: "Đã giữ chỗ hết",
};
export function ReservationFields({ policy }: { policy?: Budget["policy"] }) {
  return (
    <>
      <label>
        Giữ chỗ mỗi lượt
        <input
          type="number"
          name="reservation_tokens"
          required
          min="0"
          max="2000000000"
          defaultValue={policy?.reservation_tokens ?? 0}
        />
      </label>
      <label>
        Khi hết ngân sách
        <select
          name="on_exhaustion"
          defaultValue={policy?.on_exhaustion ?? "pause"}
        >
          <option value="pause">Tạm dừng cấp việc</option>
          <option value="stop">Yêu cầu dừng ngay</option>
        </select>
      </label>
    </>
  );
}

type DecisionProps = {
  project: Project;
  close: () => void;
  saved: () => Promise<void>;
} & (
  | { policy: Budget["policy"]; run?: undefined; maxWorkers: number }
  | { run: RunRecord; policy?: undefined; maxWorkers?: undefined }
);
export function BudgetDecision({
  project,
  policy,
  run,
  maxWorkers,
  close,
  saved,
}: DecisionProps) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [removeLimit, setRemoveLimit] = useState(false);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (pending) return;
    const f = new FormData(e.currentTarget);
    setPending(true);
    setError("");
    try {
      await api(
        "/projects/" + project.id + (run ? "/runs/" + run.id : "") + "/budget",
        {
          version: (run ?? policy).version,
          reason: f.get("reason"),
          token_limit: removeLimit ? 0 : Number(f.get("token_limit")),
          ...(run && removeLimit ? { remove_limit: true } : {}),
          ...(policy
            ? {
                max_workers: Number(f.get("max_workers")),
                reservation_tokens: Number(f.get("reservation_tokens")),
                on_exhaustion: f.get("on_exhaustion"),
              }
            : {}),
        },
        "PUT",
      );
      await saved();
      close();
    } catch (error) {
      setError(String(error));
    } finally {
      setPending(false);
    }
  }
  return (
    <Modal title={run ? "Tăng ngân sách run" : "Hạn mức dự án"} close={close}>
      <form className="form" onSubmit={submit}>
        <p>
          {project.name} {run && " · " + run.name} · phiên bản{" "}
          {(run ?? policy).version}
        </p>
        <div className="form-grid">
          <label>
            {run ? "Hạn mức mới" : "Hạn mức token dự án"}
            <input
              name="token_limit"
              type="number"
              disabled={removeLimit}
              min={run ? Math.max(run.used_tokens, run.token_limit) + 1 : 0}
              max={2000000000}
              required
              defaultValue={policy?.token_limit}
            />
          </label>
          {policy && (
            <>
              <label>
                Số slot tối đa
                <input
                  type="number"
                  name="max_workers"
                  min={0}
                  max={maxWorkers}
                  required
                  defaultValue={policy.max_workers}
                />
              </label>
              <ReservationFields policy={policy} />
            </>
          )}
        </div>
        {run && (
          <label className="form-check">
            <input
              type="checkbox"
              checked={removeLimit}
              onChange={(e) => setRemoveLimit(e.target.checked)}
              aria-describedby="run-limit-note"
            />
            Bỏ hạn mức token của run
          </label>
        )}
        {run && (
          <p className="muted" id="run-limit-note">
            Hạn mức của Factory, dự án và hồ sơ agent vẫn áp dụng. Lượt đã bị
            hủy cần được giao lại.
          </p>
        )}
        <p>
          {run
            ? "Đã dùng " +
              fmt(run.used_tokens) +
              " / " +
              fmt(run.token_limit) +
              " token. Sau khi duyệt, chọn Resume run để chạy tiếp."
            : "0 token nghĩa là không giới hạn. Đặt 0 slot để dùng giới hạn của host. Khi tạm dừng cấp việc, lượt đang chạy vẫn có thể dùng token. Mỗi run hủy lượt chưa xong khi hết thời gian chờ. Nếu dự án hoặc run chọn dừng ngay, worker gửi yêu cầu hủy khi phát hiện hết hạn mức."}
        </p>
        <label>
          Lý do thay đổi
          <input
            type="text"
            name="reason"
            required
            minLength={5}
            maxLength={500}
          />
        </label>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <button className="primary" disabled={pending}>
          {pending
            ? "Đang lưu…"
            : removeLimit
              ? "Xác nhận bỏ hạn mức"
              : run
                ? "Duyệt hạn mức"
                : "Lưu hạn mức"}
        </button>
      </form>
    </Modal>
  );
}

export function BudgetPanel({
  data,
  run,
  project,
  system,
  refresh,
}: {
  data: Budget;
  run?: RunRecord | null;
  project: Project;
  system: System | null;
  refresh: () => Promise<void>;
}) {
  const [editing, setEditing] = useState<Budget["policy"] | null>(null);
  const policy = data.policy;
  const rows = [
    { label: "Toàn xưởng", value: data.factory },
    { label: "Dự án", value: data.project },
    ...(data.run ? [{ label: "Run", value: data.run }] : []),
  ];
  const reserve =
    run?.runtime === "checks"
      ? 0
      : Math.max(run?.reservation_tokens ?? 0, policy.reservation_tokens);
  return (
    <section className="panel" aria-label="Ngân sách và giữ chỗ">
      <div className="panel-header">
        <div>
          <h2>Ngân sách và giữ chỗ</h2>
          <p>
            Toàn kỳ · {date(data.observed_at)} · {fmt(reserve)} token/lượt ·{" "}
            {policy.max_workers || system?.max_workers || "—"} slot dự án ·{" "}
            {policy.on_exhaustion === "stop" || run?.on_exhaustion === "stop"
              ? "dừng khi hết"
              : "tạm dừng khi hết"}
          </p>
        </div>
        {project.role === "owner" && system && (
          <button onClick={() => setEditing(policy)}>Hạn mức dự án</button>
        )}
      </div>
      <div
        tabIndex={0}
        className="table-scroll"
        role="region"
        aria-label="Hạn mức và sử dụng"
      >
        <table>
          <thead>
            <tr>
              <th>Phạm vi</th>
              <th>Hạn mức</th>
              <th>Đã dùng</th>
              <th>Giữ chỗ</th>
              <th>Có thể cấp</th>
              <th>Trạng thái</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ label, value: v }) => {
              const full = "used" in v ? v : undefined;
              return (
                <tr key={label}>
                  <td>{label}</td>
                  <td>{v.limit ? fmt(v.limit) : "Không giới hạn"}</td>
                  <td>{full ? fmt(full.used) : "—"}</td>
                  <td>{full ? fmt(full.reserved) : "—"}</td>
                  <td>
                    {full
                      ? full.available === null
                        ? "∞"
                        : fmt(full.available)
                      : "—"}
                  </td>
                  <td>
                    {v.warning ? (
                      <strong className="budget-alert">
                        {notes[v.warning]}
                      </strong>
                    ) : (
                      "—"
                    )}
                    {full?.overage ? (
                      <small>Vượt {fmt(full.overage)} token</small>
                    ) : null}
                    {full?.missing ? (
                      <small>Thiếu số liệu cho {full.missing} bản ghi</small>
                    ) : null}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {editing && (
        <BudgetDecision
          project={project}
          policy={editing}
          maxWorkers={system?.max_workers ?? 1}
          close={() => setEditing(null)}
          saved={refresh}
        />
      )}
    </section>
  );
}
