import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useState,
  useRef,
} from "react";
import { version } from "../package.json";
import { api, ApiError } from "./api";
import { Empty } from "./components";
import { ProjectForm } from "./forms";
import type { Project, System } from "./types";
import { Login } from "./Login";
import { Sidebar } from "./Sidebar";
import { Workspace } from "./Workspace";
import { SettingsForm } from "./SettingsForm";
import { ProjectDetails } from "./ProjectDetails";
import { gitTarget } from "./PinnedDiff";

const HelpView = lazy(() =>
  import("./HelpView").catch(() => ({
    default: () => (
      <div role="alert" className="banner error">
        Chưa tải được hướng dẫn. Kiểm tra kết nối rồi tải lại trang.
        <button onClick={() => location.reload()}>Tải lại trang</button>
      </div>
    ),
  })),
);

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
    id: "agents",
    title: "Agents & Models",
    subtitle: "Chọn model, quyền và ngân sách cho từng vai trò trong dự án.",
  },
  {
    id: "conflicts",
    title: "Conflicts",
    subtitle: "Phát hiện xung đột tích hợp, kiểm tra lại trước khi bàn giao.",
  },
  {
    id: "help",
    title: "Help",
    subtitle:
      "Hướng dẫn sử dụng Factory, từ kết nối repo đến nghiệm thu và lấy mã về.",
  },
];
type Identity = { username: string; role: "owner" | "member" };

export function App() {
  const [account, setAccount] = useState<Identity | null | undefined>();
  const identify = useCallback(
    () =>
      api<Identity>("/me")
        .then(setAccount)
        .catch(() => setAccount(null)),
    [],
  );
  useEffect(() => {
    void identify();
  }, [identify]);
  if (account === undefined)
    return (
      <main className="loading-screen" role="status">
        Đang kết nối Factory…
      </main>
    );
  if (!account) return <Login signedIn={identify} />;
  return (
    <Dashboard
      key={account.username}
      account={account}
      setAccount={setAccount}
    />
  );
}

function Dashboard({
  account,
  setAccount,
}: {
  account: Identity;
  setAccount: (value: Identity | null) => void;
}) {
  const identity = account.username;
  const [details, setDetails] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const key = "factory-project:" + identity;
  const [selected, setSelected] = useState(
    () => gitTarget()?.project || sessionStorage.getItem(key) || "",
  );
  useEffect(() => {
    sessionStorage.setItem(key, selected);
  }, [key, selected]);
  const [system, setSystem] = useState<System | null>(null);
  const [error, setError] = useState("");
  const [addProject, setAddProject] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [route, setRoute] = useState(() => location.hash.slice(2));
  const [tab, query] = route.split("?", 2);
  function selectProject(id: string) {
    if (gitTarget()) location.hash = "/git";
    setSelected(id);
  }
  const generation = useRef(0);
  const reload = useCallback(async () => {
    const current = ++generation.current;
    try {
      const [p, s, me] = await Promise.all([
        api<Project[]>("/projects"),
        api<System>("/system"),
        api<Identity>("/me"),
      ]);
      if (current !== generation.current) return;
      if (me.username !== identity || me.role !== account.role) {
        setAccount(me);
        return;
      }
      setProjects(p);
      setSystem(s);
      setSelected((old) =>
        p.some((x) => x.id === old) ? old : (p[0]?.id ?? ""),
      );
      setError("");
    } catch (error) {
      if (current !== generation.current) return;
      if (error instanceof ApiError && error.status === 401) setAccount(null);
      else setError(String(error));
    }
  }, [identity, account.role, setAccount]);
  useEffect(() => {
    const hash = () => {
      setRoute(location.hash.slice(2));
      const id = gitTarget()?.project;
      if (id && projects.some((p) => p.id === id)) setSelected(id);
    };
    window.addEventListener("hashchange", hash);
    return () => window.removeEventListener("hashchange", hash);
  }, [projects]);
  useEffect(() => {
    if (!identity) return;
    let active = true,
      timer = 0;
    async function poll() {
      await reload();
      if (active) timer = window.setTimeout(poll, 5000);
    }
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
      generation.current++;
    };
  }, [identity, reload]);
  const restored = system?.restore_id;
  const admin = account.role === "owner" && !restored;
  const visible = projects.find((p) => p.id === selected);
  const project: Project | undefined =
    restored && visible ? { ...visible, role: "viewer" } : visible;
  const current = tabs.find((t) => t.id === tab) ?? tabs[0];
  const configure = admin || project?.role === "owner";
  const logout = async () => {
    try {
      await api("/logout", {});
      setAccount(null);
    } catch (error) {
      setError(String(error));
    }
  };
  return (
    <div className="app">
      <Sidebar
        identity={identity}
        projects={projects}
        selected={selected}
        system={system}
        tabs={tabs}
        current={current.id}
        onSelect={selectProject}
        onAdd={admin ? () => setAddProject(true) : undefined}
        onLogout={logout}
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
              onChange={(e) => selectProject(e.target.value)}
            >
              {!projects.length && <option value="">Chưa có dự án</option>}
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
            {admin && (
              <button
                className="mobile-add"
                aria-label="Kết nối dự án mới"
                onClick={() => setAddProject(true)}
              >
                ＋
              </button>
            )}
          </div>
          <div className="topbar-right">
            <span className="live-label">
              <i /> {restored ? "CHỈ ĐỌC" : "LIVE DATA"}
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
              {project && (
                <button onClick={() => setDetails(project.id)}>
                  Chi tiết dự án
                </button>
              )}
              {system && configure && (
                <button onClick={() => setSettingsOpen(true)}>Cấu hình</button>
              )}
              {system && admin && current.id !== "help" && (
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
          {restored && (
            <div role="status" className="banner warning">
              <strong>Đã khôi phục dữ liệu, đang chờ đối soát.</strong> Chỉ có
              thể xem lịch sử. Chủ hệ thống cần kiểm tra máy cũ và các lệnh chưa
              hoàn tất trước khi chạy <code>factory reconcile-restore</code>. Mã
              bản sao <code>{restored.slice(0, 8)}</code>.
            </div>
          )}
          {!restored && !system?.runner_online && (
            <div className="banner warning">
              <strong>Runner chưa kết nối.</strong> Dữ liệu vẫn lưu; khởi động{" "}
              <code>factory worker</code> để nhận việc trong hàng đợi.
            </div>
          )}
          {!restored && system?.paused && (
            <div className="banner warning">
              Đang tạm dừng cấp việc mới. Attempt đang chạy tiếp tục đến điểm
              kết thúc hoặc được hủy riêng.
            </div>
          )}
          {!restored && !!system?.unknown_attempts && (
            <div className="banner error">
              Có {system.unknown_attempts} attempt chưa rõ trạng thái sau
              restart. Cần đối soát tiến trình trước khi cấp việc lại cho dự án
              bị ảnh hưởng.
            </div>
          )}
          {current.id === "help" ? (
            <Suspense fallback={<p role="status">Đang tải hướng dẫn…</p>}>
              <HelpView
                query={query}
                tabs={tabs}
                system={error ? null : system}
                project={error ? undefined : project}
                connect={
                  system && !error && admin
                    ? () => setAddProject(true)
                    : undefined
                }
              />
            </Suspense>
          ) : project ? (
            <Workspace
              key={project.id + project.role}
              project={project}
              tab={current.id}
              system={system}
            />
          ) : !system ? (
            <p role="status">Đang tải dự án…</p>
          ) : !admin ? (
            <Empty title="Chưa được cấp dự án">
              Liên hệ chủ dự án để nhận quyền truy cập.{" "}
              <a className="text-button" href="#/help">
                Xem hướng dẫn
              </a>
            </Empty>
          ) : (
            <Empty title="Công xưởng đã sẵn sàng cho dự án đầu tiên">
              Kết nối repository cục bộ để quản lý task, kiểm tra Git và giao
              agent.
              <br />
              <button className="primary" onClick={() => setAddProject(true)}>
                ＋ Kết nối dự án
              </button>{" "}
              <a className="text-button" href="#/help">
                Xem hướng dẫn
              </a>
            </Empty>
          )}
          <footer className="page-footer">
            <button className="logout-mobile" onClick={logout}>
              Đăng xuất · {identity}
            </button>
            <span>
              SWE-Agent-Factory <b>{version}</b>
            </span>
            <span>
              Source checkout được giữ nguyên · mọi delivery nằm trong mirror
              riêng
            </span>
          </footer>
        </main>
      </div>
      {details && project?.id === details && (
        <ProjectDetails
          key={project.id + project.role}
          project={project}
          user={identity}
          close={() => setDetails("")}
        />
      )}
      {admin && addProject && (
        <ProjectForm
          close={() => setAddProject(false)}
          saved={(created) => {
            setProjects((previous) => [
              ...previous.filter((p) => p.id !== created.id),
              created,
            ]);
            selectProject(created.id);
            void reload();
          }}
          root={system?.repository_root ?? ""}
        />
      )}
      {settingsOpen && system && configure && (
        <SettingsForm
          key={project?.id}
          admin={admin}
          project={project}
          system={system}
          close={() => setSettingsOpen(false)}
          saved={reload}
        />
      )}
    </div>
  );
}
