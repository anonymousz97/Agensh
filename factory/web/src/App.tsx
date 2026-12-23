import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "./api";
import { Empty } from "./components";
import { ProjectForm } from "./forms";
import type { Project, System } from "./types";
import { Login } from "./Login";
import { Sidebar } from "./Sidebar";
import { Workspace } from "./Workspace";
import { SettingsForm } from "./SettingsForm";
const tabs = [
  {
    id: "tasks",
    title: "Giao việc",
    subtitle: "Tổ chức công việc. Giao đúng người. Nghiệm thu đúng revision.",
  },
  {
    id: "progress",
    title: "Tiến độ",
    subtitle: "Theo dõi dây chuyền từ yêu cầu đến kết quả được chấp nhận.",
  },
  {
    id: "git",
    title: "Git tree",
    subtitle: "Nhánh, lịch sử và thay đổi trong không gian tích hợp riêng.",
  },
  {
    id: "sessions",
    title: "Sessions",
    subtitle: "Quan sát worker, session generation và từng lần thực thi.",
  },
  {
    id: "usage",
    title: "Token burn",
    subtitle: "Đo lượng tiêu thụ thực tế và kiểm soát ngân sách model.",
  },
  {
    id: "conflicts",
    title: "Conflicts",
    subtitle: "Phát hiện xung đột tích hợp, kiểm tra lại trước khi bàn giao.",
  },
];
export function App() {
  const [identity, setIdentity] = useState<string | null | undefined>(
    undefined,
  );
  const [projects, setProjects] = useState<Project[]>([]);
  const [selected, setSelected] = useState("");
  const [system, setSystem] = useState<System | null>(null);
  const [error, setError] = useState("");
  const [addProject, setAddProject] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [tab, setTab] = useState(location.hash.slice(2) || "tasks");
  const reload = useCallback(async () => {
    try {
      const [p, s] = await Promise.all([
        api<Project[]>("/projects"),
        api<System>("/system"),
      ]);
      setProjects(p);
      setSystem(s);
      setSelected((old) =>
        p.some((x) => x.id === old) ? old : (p[0]?.id ?? ""),
      );
      setError("");
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) setIdentity(null);
      else setError(String(error));
    }
  }, []);
  useEffect(() => {
    api<{ username: string }>("/me")
      .then((me) => setIdentity(me.username))
      .catch(() => setIdentity(null));
    const hash = () => setTab(location.hash.slice(2) || "tasks");
    window.addEventListener("hashchange", hash);
    return () => window.removeEventListener("hashchange", hash);
  }, []);
  useEffect(() => {
    if (!identity) return;
    reload();
    const interval = setInterval(reload, 5000);
    return () => clearInterval(interval);
  }, [identity, reload]);
  const project = projects.find((p) => p.id === selected);
  const current = tabs.find((t) => t.id === tab) ?? tabs[0];
  if (identity === undefined)
    return (
      <main className="loading-screen" role="status">
        Đang kết nối Factory…
      </main>
    );
  if (!identity)
    return (
      <Login
        signedIn={() =>
          api<{ username: string }>("/me").then((me) =>
            setIdentity(me.username),
          )
        }
      />
    );
  return (
    <div className="app">
      <Sidebar
        identity={identity}
        projects={projects}
        selected={selected}
        system={system}
        tabs={tabs}
        current={current.id}
        onSelect={setSelected}
        onAdd={() => setAddProject(true)}
        onLogout={async () => {
          await api("/logout", {});
          setIdentity(null);
        }}
      />
      <div className="main">
        <header className="topbar">
          <div>
            <span className="breadcrumb">WORKSPACE</span>
            <span>/</span>
            <select
              className="topbar-project"
              aria-label="Chọn dự án"
              value={selected}
              onChange={(e) => setSelected(e.target.value)}
            >
              {!projects.length && <option value="">Khởi tạo dự án</option>}
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
            <button
              className="mobile-add"
              aria-label="Kết nối dự án mới"
              onClick={() => setAddProject(true)}
            >
              ＋
            </button>
          </div>
          <div className="topbar-right">
            <span className="live-label">
              <i /> LIVE DATA
            </span>
            <span className="mode-label">LOCAL FACTORY</span>
          </div>
        </header>
        <main className="content">
          <div className="page-heading">
            <div>
              <span className="eyebrow">
                OPERATIONS /{" "}
                {String(tabs.indexOf(current) + 1).padStart(2, "0")}
              </span>
              <h1>{current.title}</h1>
              <p>{current.subtitle}</p>
            </div>
            <div className="heading-actions">
              {system && (
                <button onClick={() => setSettingsOpen(true)}>Cấu hình</button>
              )}
              {system && (
                <button
                  onClick={async () => {
                    try {
                      await api(
                        "/system",
                        {
                          paused: !system.paused,
                          token_limit: system.token_limit,
                        },
                        "PUT",
                      );
                      reload();
                    } catch (error) {
                      setError(String(error));
                    }
                  }}
                >
                  {system.paused
                    ? "▶ Tiếp tục cấp việc"
                    : "Ⅱ Tạm dừng cấp việc"}
                </button>
              )}
            </div>
          </div>
          {error && (
            <div role="alert" className="banner error">
              {error}
              <button onClick={reload}>Thử lại</button>
            </div>
          )}
          {!system?.runner_online && (
            <div className="banner warning">
              <strong>Runner chưa kết nối.</strong> Dữ liệu vẫn lưu; khởi động{" "}
              <code>factory worker</code> để nhận việc trong hàng đợi.
            </div>
          )}
          {system?.paused && (
            <div className="banner warning">
              Đang tạm dừng cấp việc mới. Attempt đang chạy tiếp tục đến điểm
              kết thúc hoặc được hủy riêng.
            </div>
          )}
          {!!system?.unknown_attempts && (
            <div className="banner error">
              Có {system.unknown_attempts} attempt chưa rõ trạng thái sau
              restart. Runner ngừng cấp việc để tránh thực thi trùng; operator
              cần đối soát tiến trình trước khi recovery.
            </div>
          )}
          {project ? (
            <Workspace
              key={project.id}
              project={project}
              tab={current.id}
              system={system}
            />
          ) : (
            <Empty title="Công xưởng đã sẵn sàng cho dự án đầu tiên">
              Kết nối repository cục bộ để quản lý task, kiểm tra Git và giao
              agent.
              <br />
              <button className="primary" onClick={() => setAddProject(true)}>
                ＋ Kết nối dự án
              </button>
            </Empty>
          )}
          <footer className="page-footer">
            <span>
              SWE-Agent-Factory <b>0.2</b>
            </span>
            <span>
              Source checkout được giữ nguyên · mọi delivery nằm trong mirror
              riêng
            </span>
          </footer>
        </main>
      </div>
      {addProject && (
        <ProjectForm
          close={() => setAddProject(false)}
          saved={reload}
          root={system?.repository_root ?? ""}
        />
      )}
      {settingsOpen && system && (
        <SettingsForm
          project={project}
          system={system}
          close={() => setSettingsOpen(false)}
          saved={reload}
        />
      )}
    </div>
  );
}
