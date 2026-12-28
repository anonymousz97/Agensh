import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { Modal, date } from "./components";
import type { Project, Role } from "./types";

export const projectRoles = {
  viewer: "Chỉ xem",
  operator: "Điều phối",
  owner: "Chủ dự án",
};

type Member = { username: string; role: Role; bootstrap?: boolean };

function Members({ project, user }: { project: Project; user: string }) {
  const path = "/projects/" + project.id + "/members";
  const [members, setMembers] = useState<Member[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [role, setRole] = useState<Role>("viewer");
  const [name, setName] = useState("");
  const load = useCallback(async () => {
    setError("");
    try {
      setMembers(await api<Member[]>(path));
    } catch (err) {
      setError(String(err));
    }
  }, [path]);
  useEffect(() => {
    void load();
  }, [load]);
  async function grant(username: string, next: Role | null) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await api(
        path + "/" + encodeURIComponent(username),
        next ? { role: next } : undefined,
        next ? "PUT" : "DELETE",
      );
      setName("");
      setRole("viewer");
      await load();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="member-list" aria-label="Thành viên">
      <h3>Thành viên</h3>
      <ul>
        {members.map((row) => (
          <li key={row.username}>
            <strong>{row.username}</strong>
            <span>
              {row.bootstrap ? "Chủ Factory" : projectRoles[row.role]}
            </span>
            {!row.bootstrap && row.username !== user && (
              <button
                disabled={busy}
                aria-label={"Thu hồi quyền của " + row.username}
                onClick={() => grant(row.username, null)}
              >
                Thu hồi
              </button>
            )}
          </li>
        ))}
      </ul>
      <form
        className="form"
        onSubmit={(e) => {
          e.preventDefault();
          void grant(name, role);
        }}
      >
        <div className="form-grid">
          <label>
            Tài khoản thành viên
            <input
              required
              maxLength={120}
              value={name}
              pattern="[a-z0-9][a-z0-9_.\-]*"
              onChange={(e) => setName(e.target.value)}
              placeholder="Tên đã tạo trên máy chủ"
            />
          </label>
          <label>
            Vai trò thành viên
            <select
              value={role}
              onChange={(e) => setRole(e.target.value as Role)}
            >
              {Object.entries(projectRoles).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        </div>
        <small>
          {role === "owner"
            ? "Có thể cấp quyền, thay đổi lệnh chạy trên máy chủ và duyệt tích hợp. Chỉ cấp cho người tin cậy."
            : role === "operator"
              ? "Có thể giao việc, chạy agent và sử dụng ngân sách dự án."
              : "Xem tiến độ, mã nguồn và kết quả kiểm tra của dự án."}
        </small>
        <button className="primary" disabled={busy}>
          Cấp quyền
        </button>
      </form>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
    </section>
  );
}

export function ProjectDetails({
  project,
  user,
  close,
}: {
  project: Project;
  user: string;
  close: () => void;
}) {
  return (
    <Modal title="Chi tiết dự án" close={close}>
      <div className="detail">
        <h3>{project.name}</h3>
        <dl>
          <dt>Quyền của bạn</dt>
          <dd>{projectRoles[project.role]}</dd>
          <dt>Nhánh gốc</dt>
          <dd>
            <code>{project.base_branch}</code>
          </dd>
          {project.repository && (
            <>
              <dt>Repository</dt>
              <dd>
                <code>{project.repository}</code>
              </dd>
            </>
          )}
          <dt>Ngày tạo</dt>
          <dd>{date(project.created_at)}</dd>
          <dt>Lệnh kiểm tra</dt>
          <dd>{project.check_count}</dd>
          {project.github_config && (
            <>
              <dt>GitHub</dt>
              <dd>
                {project.github_config.repo} · {project.github_config.remote} ·{" "}
                {project.github_config.draft_pr ? "PR nháp" : "PR mở"}
              </dd>
              <dt>CI bắt buộc</dt>
              <dd>
                Docker local
                {project.github_config.required_checks.length > 0
                  ? " và " + project.github_config.required_checks.join(", ")
                  : ""}
              </dd>
            </>
          )}
        </dl>
        {project.checks?.length ? (
          <pre tabIndex={0}>
            {project.checks.map((c) => c.join(" ")).join("\n")}
          </pre>
        ) : null}
        {project.role === "owner" && <Members project={project} user={user} />}
      </div>
    </Modal>
  );
}
