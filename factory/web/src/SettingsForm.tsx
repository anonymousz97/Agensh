import { useState, type FormEvent } from "react";
import { api } from "./api";
import { Preparation } from "./Preparation";
import { ProductPolicy } from "./ProductPolicy";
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
  const [previous] = useState(project?.github_config ?? null);
  const [initial] = useState(project);
  const [github, setGitHub] = useState(!!previous);
  const canBind =
    admin &&
    project?.repository &&
    !project.repository.includes("://") &&
    !project.base_branch.startsWith("factory/");
  const [draft, setDraft] = useState(() =>
    JSON.stringify(project?.checks ?? [], null, 2),
  );
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const f = new FormData(e.currentTarget);
    try {
      // Validate JSON before updating the project. The server checks each permission.
      const checks = project ? JSON.parse(String(f.get("checks"))) : null;
      const setup = project ? JSON.parse(String(f.get("setup"))) : null;
      const affected_ci = f.has("affected_ci");
      const require_product_acceptance = f.has("require_product_acceptance");
      if (
        project &&
        initial &&
        (require_product_acceptance !== !!initial.require_product_acceptance ||
          JSON.stringify(checks) !== JSON.stringify(initial.checks) ||
          affected_ci !== !!initial.affected_ci ||
          JSON.stringify(setup) !== JSON.stringify(initial.setup ?? []))
      )
        await api(
          `/projects/${project.id}/checks`,
          {
            checks,
            setup,
            affected_ci,
            require_product_acceptance,
            previous_revision: initial.checks_revision,
          },
          "PUT",
        );
      if (admin && Number(f.get("limit")) !== system.token_limit)
        await api(
          "/system",
          { paused: system.paused, token_limit: Number(f.get("limit")) },
          "PUT",
        );
      // A rejected checks or budget update must not silently enable publication.
      if (project && canBind) {
        const config = github
          ? {
              repo: String(f.get("github-repo")).trim(),
              remote: String(f.get("github-remote")).trim(),
              draft_pr: f.has("github-draft"),
              required_checks: String(f.get("github-checks"))
                .split(/\r?\n/)
                .map((s) => s.trim())
                .filter(Boolean),
            }
          : null;
        if (
          previous?.remote !== config?.remote ||
          previous?.repo !== config?.repo ||
          previous?.draft_pr !== config?.draft_pr ||
          JSON.stringify(previous?.required_checks) !==
            JSON.stringify(config?.required_checks)
        )
          await api(
            `/projects/${project.id}/github`,
            { previous, config },
            "PUT",
          );
      }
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
        {project && (
          <label className="form-check">
            <input
              type="checkbox"
              name="affected_ci"
              defaultChecked={project.affected_ci}
            />
            <span>
              Affected CI cho Agensh
              <small>
                Xem sớm kết quả kiểm tra Git trong từng attempt. Nếu mọi lệnh
                cục bộ đều thuộc bộ chuẩn, worker ưu tiên lệnh liên quan đến tệp
                đã đổi. Mọi lệnh nghiệm thu vẫn bắt buộc. Run đã tạo giữ nguyên
                cấu hình.
              </small>
            </span>
          </label>
        )}
        {project && <Preparation key={project.id} project={project} />}
        {project && (
          <ProductPolicy enabled={project.require_product_acceptance} />
        )}
        {canBind && (
          <section className="github-settings" aria-label="Bàn giao GitHub">
            <label className="form-check">
              <input
                type="checkbox"
                checked={github}
                onChange={(e) => setGitHub(e.target.checked)}
              />
              <span>
                Cho phép mở PR trên GitHub.com
                <small>
                  Chỉ dùng với kho tin cậy. Worker dùng tài khoản gh trên máy
                  chủ để đẩy nhánh và mở PR. GitHub Actions có thể chạy ngay khi
                  đẩy.
                </small>
              </span>
            </label>
            {github && (
              <>
                <div className="form-grid">
                  <label>
                    Kho GitHub
                    <input
                      name="github-repo"
                      required
                      maxLength={140}
                      defaultValue={previous?.repo}
                      autoComplete="off"
                      placeholder="owner/repo"
                    />
                  </label>
                  <label>
                    Tên remote
                    <input
                      name="github-remote"
                      required
                      maxLength={64}
                      defaultValue={previous?.remote ?? "origin"}
                      autoComplete="off"
                    />
                  </label>
                </div>
                <label className="form-check">
                  <input
                    type="checkbox"
                    name="github-draft"
                    defaultChecked={previous?.draft_pr ?? true}
                  />
                  <span>Tạo PR nháp</span>
                </label>
                <label>
                  Check bắt buộc trên GitHub
                  <textarea
                    name="github-checks"
                    rows={2}
                    defaultValue={previous?.required_checks.join("\n")}
                    placeholder="Mỗi dòng một tên chính xác"
                  />
                  <small>
                    Để trống nếu chỉ yêu cầu test local trong Docker. Các check
                    GitHub khác chỉ để tham khảo. Run đã tạo giữ nguyên điều
                    kiện nghiệm thu.
                  </small>
                </label>
              </>
            )}
          </section>
        )}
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
