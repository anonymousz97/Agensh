import { useState, type FormEvent } from "react";
import { api } from "./api";
import { Preparation } from "./Preparation";
import { PreviewChecks } from "./Readiness";
import { Modal } from "./components";
import type { Project, System } from "./types";

export function SettingsForm({
  admin,
  project,
  system,
  close,
  saved,
}: {
  admin: boolean;
  project?: Project;
  system: System;
  close: () => void;
  saved: () => void;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState(() =>
    JSON.stringify(project?.checks ?? [], null, 2),
  );
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const f = new FormData(e.currentTarget);
    try {
      // Validate JSON before either mutation; API independently enforces the policy boundary.
      const checks = project ? JSON.parse(String(f.get("checks"))) : null;
      const setup = project ? JSON.parse(String(f.get("setup"))) : null;
      if (
        project &&
        (JSON.stringify(checks) !== JSON.stringify(project.checks) ||
          JSON.stringify(setup) !== JSON.stringify(project.setup ?? []))
      )
        await api(`/projects/${project.id}/checks`, { checks, setup }, "PUT");
      if (admin && Number(f.get("limit")) !== system.token_limit)
        await api(
          "/system",
          { paused: system.paused, token_limit: Number(f.get("limit")) },
          "PUT",
        );
      saved();
      close();
    } catch (error) {
      setError(String(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title="Cấu hình vận hành" close={close}>
      <form className="form" onSubmit={submit}>
        {admin && (
          <label>
            Soft token cap toàn factory
            <input
              name="limit"
              type="number"
              min={0}
              max={2000000000}
              defaultValue={system.token_limit}
              required
            />
            <small>
              0 = không giới hạn. Chặn cấp attempt mới theo usage đã ghi;
              request đang chạy có thể vượt ngưỡng.
            </small>
          </label>
        )}
        {project && (
          <label>
            Acceptance commands: {project.name}
            <textarea
              name="checks"
              rows={5}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              required
            />
            <small>
              Mảng JSON argv. Chỉ đổi khi không còn attempt
              queued/running/review/unknown. Commands chạy cục bộ trong clone
              riêng của repository tin cậy.
            </small>
          </label>
        )}
        {project && <PreviewChecks project={project.id} draft={draft} />}
        {project && <Preparation key={project.id} project={project} />}
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        <button className="primary" disabled={busy}>
          {busy ? "Đang lưu…" : "Lưu cấu hình"}
        </button>
      </form>
    </Modal>
  );
}
