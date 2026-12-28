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
import { tabs } from "./navigation";
import { Empty, Icon } from "./components";
import { ProjectForm } from "./forms";
import type { Project, System } from "./types";
import { Login } from "./Login";
import { QuickNavigator } from "./QuickNavigator";
import { Sidebar } from "./Sidebar";
import { Workspace } from "./Workspace";
import { SettingsForm } from "./SettingsForm";
import { ProjectDetails, projectRoles } from "./ProjectDetails";
import { usePreference } from "./Appearance";
import { gitTarget } from "./PinnedDiff";
import { QuestionInbox, questionInboxId } from "./QuestionInbox";
import { QuestionPlan } from "./QuestionPlan";
import { useQuestionAlerts } from "./useQuestionAlerts";
import type { PendingQuestion } from "./plans";
import {
  answersChanged,
  readSession,
  sessionChanged,
  signal,
  writeSession,
} from "./browserState";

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

type Identity = { username: string; role: "owner" | "member" };
type QuestionFeed = { username: string; questions: PendingQuestion[] };
const appTitle = document.title;

export function App() {
  const [account, setAccount] = useState<Identity | null | undefined>();
  const identification = useRef(0);
  const identify = useCallback(async () => {
    const request = ++identification.current;
    const next = await api<Identity>("/me").catch(() => null);
    if (request === identification.current) setAccount(next);
  }, []);
  useEffect(() => {
    const changed = (event: StorageEvent) => {
      if (event.key !== sessionChanged) return;
      setAccount(undefined);
      void identify();
    };
    void identify();
    window.addEventListener("storage", changed);
    return () => window.removeEventListener("storage", changed);
  }, [identify]);
  if (account === undefined)
    return (
      <main className="loading-screen" role="status">
        Đang kết nối Factory…
      </main>
    );
  if (!account)
    return (
      <Login
        signedIn={() => {
          signal(sessionChanged);
          void identify();
        }}
      />
    );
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
  const [sidebar, chooseSidebar] = usePreference("factory.sidebar", [
    "expanded",
    "compact",
  ]);
  const compact = sidebar === "compact";
  const [context, setContext] = useState<HTMLDivElement | null>(null);
  const [wide, setWide] = useState(
    () => matchMedia("(min-width: 1060px)").matches,
  );
  const [target, setTarget] = useState<{
    project: string;
    task: string;
  } | null>(null);
  const clearTarget = useCallback(() => setTarget(null), []);
  useEffect(() => {
    const media = matchMedia("(min-width: 1060px)");
    const resize = () => setWide(media.matches);
    resize();
    media.addEventListener("change", resize);
    return () => media.removeEventListener("change", resize);
  }, []);
  const toggleLabel = compact ? "Mở rộng thanh bên" : "Thu gọn thanh bên";
  const [details, setDetails] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const key = "factory-project:" + identity;
  const [selected, setSelected] = useState(
    () => gitTarget()?.project || readSession(key) || "",
  );
  useEffect(() => {
    writeSession(key, selected);
  }, [key, selected]);
  const [system, setSystem] = useState<System | null>(null);
  const [error, setError] = useState("");
  const [questions, setQuestions] = useState<PendingQuestion[]>();
  const [questionError, setQuestionError] = useState("");
  const [questionFeedback, setQuestionFeedback] = useState("");
  const [questionTarget, setQuestionTarget] = useState<PendingQuestion>();
  const [inbox, setInbox] = useState(false);
  const [opening, setOpening] = useState(false);
  const openingRequest = useRef(false);
  const bell = useRef<HTMLButtonElement>(null);
  const [addProject, setAddProject] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [route, setRoute] = useState(() => location.hash.slice(2));
  const [tab, query] = route.split("?", 2);
  useEffect(() => {
    if (!query) window.scrollTo(0, 0);
  }, [tab, query]);
  function selectProject(id: string) {
    setTarget(null);
    if (gitTarget()) location.hash = "/git";
    setSelected(id);
  }
  const generation = useRef(0);
  const reload = useCallback(async () => {
    const current = ++generation.current;
    const request = new AbortController();
    const deadline = window.setTimeout(() => request.abort(), 4500);
    const feed = api<QuestionFeed>(
      "/pending-plan-questions",
      undefined,
      "GET",
      request.signal,
    )
      .catch(() => undefined)
      .finally(() => clearTimeout(deadline));
    try {
      const [p, s, me] = await Promise.all([
        api<Project[]>("/projects"),
        api<System>("/system"),
        api<Identity>("/me"),
      ]);
      if (current !== generation.current) return;
      if (me.username !== identity || me.role !== account.role) {
        setQuestions(undefined);
        setAccount(me);
        return;
      }
      setProjects(p);
      setSystem(s);
      setSelected((old) =>
        p.some((x) => x.id === old) ? old : (p[0]?.id ?? ""),
      );
      setError("");
      const canAnswer = new Set(
        p
          .filter((project) => project.role !== "viewer")
          .map((project) => project.id),
      );
      const permitted = (q: PendingQuestion) => canAnswer.has(q.project_id);
      setQuestions((old) => {
        if (s.restore_id) return [];
        if (old?.some((q) => !permitted(q))) return old.filter(permitted);
        return old;
      });
      // A slow question feed must not delay the dashboard or restore checks.
      return {
        questions: feed.then((result) => {
          if (current !== generation.current) return;
          const allowed = s.restore_id
            ? []
            : result?.username === identity
              ? result.questions.filter(permitted)
              : undefined;
          setQuestions(allowed);
          setQuestionError(
            allowed ? "" : "Chưa cập nhật được danh sách câu hỏi.",
          );
          return allowed;
        }),
      };
    } catch (error) {
      if (current !== generation.current) return;
      setQuestions(undefined);
      setQuestionError("Chưa cập nhật được danh sách câu hỏi.");
      if (error instanceof ApiError && error.status === 401) setAccount(null);
      else setError(String(error));
    }
  }, [identity, account.role, setAccount]);
  const openQuestion = useCallback(
    async (requested: PendingQuestion) => {
      if (openingRequest.current) return;
      openingRequest.current = true;
      setOpening(true);
      setQuestionFeedback("");
      try {
        const response = await reload();
        const fresh = await response?.questions;
        const target = fresh?.find(
          (q) => q.attempt_id === requested.attempt_id,
        );
        if (target) setQuestionTarget(target);
        else
          setQuestionFeedback(
            fresh
              ? "Câu hỏi đã được xử lý hoặc bạn không còn quyền trả lời."
              : "Chưa kiểm tra được câu hỏi. Hãy mở lại từ danh sách.",
          );
      } finally {
        openingRequest.current = false;
        setOpening(false);
      }
    },
    [reload],
  );
  const alerts = useQuestionAlerts(identity, questions, openQuestion);
  const count = questions?.length ?? 0;
  useEffect(() => {
    document.title = count ? `(${count}) ${appTitle}` : appTitle;
    return () => {
      document.title = appTitle;
    };
  }, [count]);
  const onAnswer = useCallback(
    (id: string) => {
      setQuestions((previous) => previous?.filter((q) => q.attempt_id !== id));
      signal(answersChanged);
      void reload();
    },
    [reload],
  );
  useEffect(() => {
    const updated = (event: StorageEvent) => {
      if (event.key === answersChanged) void reload();
    };
    const visible = () => {
      if (!document.hidden && !openingRequest.current) void reload();
    };
    window.addEventListener("storage", updated);
    document.addEventListener("visibilitychange", visible);
    return () => {
      window.removeEventListener("storage", updated);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [reload]);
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
      if (!openingRequest.current) await reload();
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
  const answerProject =
    !restored &&
    projects.find(
      (p) => p.id === questionTarget?.project_id && p.role !== "viewer",
    );
  const controlLabel = system?.paused
    ? "Tiếp tục cấp việc"
    : "Tạm dừng cấp việc";
  const logout = async () => {
    try {
      await api("/logout", {});
      signal(sessionChanged);
      setAccount(null);
    } catch (error) {
      setError(String(error));
    }
  };
  return (
    <div className={compact ? "app compact" : "app"}>
      <Sidebar
        identity={identity}
        role={
          admin
            ? "Chủ Factory"
            : project
              ? projectRoles[project.role]
              : "Thành viên"
        }
        system={error ? null : system}
        current={current.id}
        project={project}
        setContext={setContext}
        onLogout={logout}
      />
      <div className="main">
        <header className="topbar">
          <div className="topbar-start">
            <a className="brand" href="#/tasks" aria-label="SWE Agent Factory">
              <img src="/assets/factory.svg" alt="" width="30" height="30" />
            </a>
            <button
              className="icon-button sidebar-toggle"
              aria-controls="project-context"
              aria-expanded={!compact}
              title={toggleLabel}
              aria-label={toggleLabel}
              onClick={() => chooseSidebar(compact ? "expanded" : "compact")}
            >
              <Icon name="sidebar" />
            </button>
            <div className="project-controls">
              <div className="project-picker">
                <Icon name="folder" />
                <select
                  className="topbar-project"
                  title={project?.name}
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
              </div>
              {admin && (
                <button
                  className="icon-button"
                  title="Kết nối dự án"
                  aria-label="Kết nối dự án"
                  onClick={() => setAddProject(true)}
                >
                  <Icon name="plus" />
                </button>
              )}
            </div>
          </div>
          <QuickNavigator
            key={project?.id}
            current={current.id}
            project={error ? undefined : project?.id}
            openTask={(project, task) => {
              setTarget({ project, task });
              location.hash = "/tasks";
            }}
          />
          <div className="topbar-end">
            <span
              className={
                "live-label " +
                (restored || error ? "warning" : system ? "success" : "")
              }
            >
              <i />{" "}
              {restored
                ? "Chỉ đọc"
                : error
                  ? "Chưa cập nhật"
                  : !system
                    ? "Đang tải…"
                    : project?.role === "viewer"
                      ? "Trực tiếp · Chỉ đọc"
                      : "Trực tiếp"}
            </span>
            <div className="heading-actions">
              {project && (
                <button
                  title="Chi tiết dự án"
                  aria-label="Chi tiết dự án"
                  onClick={() => setDetails(project.id)}
                >
                  <Icon name="info" />
                  <span>Chi tiết dự án</span>
                </button>
              )}
              {system && configure && (
                <button
                  title="Cấu hình"
                  aria-label="Cấu hình"
                  onClick={() => setSettingsOpen(true)}
                >
                  <Icon name="settings" />
                  <span>Cấu hình</span>
                </button>
              )}
              {system && admin && current.id !== "help" && (
                <button
                  title={controlLabel}
                  aria-label={controlLabel}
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
                  <Icon name={system.paused ? "play" : "pause"} />
                  <span>{controlLabel}</span>
                </button>
              )}
              <button
                className="icon-button question-bell"
                ref={bell}
                aria-label={
                  count
                    ? `Câu hỏi chờ trả lời · ${count}`
                    : "Câu hỏi chờ trả lời"
                }
                title="Câu hỏi chờ trả lời"
                aria-controls={questionInboxId}
                aria-expanded={inbox}
                onClick={() => setInbox(!inbox)}
                onKeyDown={(event) => {
                  if (event.key === "Escape") setInbox(false);
                }}
              >
                <Icon name="bell" />
                {count > 0 && (
                  <b aria-hidden="true">{count > 99 ? "99+" : count}</b>
                )}
              </button>
            </div>
          </div>
        </header>
        <main className="content">
          {(!project || current.id === "help") && (
            <h1 className="page-heading">{current.title}</h1>
          )}
          <QuestionInbox
            expanded={inbox}
            close={() => {
              setInbox(false);
              bell.current?.focus();
            }}
            questions={questions}
            projects={projects}
            error={questionError}
            open={openQuestion}
            opening={opening}
            retry={reload}
            alerts={alerts}
          />
          {questionFeedback && (
            <div className="banner warning" role="status">
              {questionFeedback}
              <button onClick={() => setQuestionFeedback("")}>
                Đóng thông báo
              </button>
            </div>
          )}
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
          {!restored && system?.runner_online === false && (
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
              context={wide && !compact ? context : null}
              target={project.id === target?.project ? target : null}
              clearTarget={clearTarget}
              system={system}
              onAnswer={onAnswer}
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
                <Icon name="plus" /> Kết nối dự án
              </button>{" "}
              <a className="text-button" href="#/help">
                Xem hướng dẫn
              </a>
            </Empty>
          )}
          <footer className="page-footer">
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
      {questionTarget && (
        <QuestionPlan
          key={questionTarget.attempt_id}
          question={questionTarget}
          project={answerProject || undefined}
          observed={system?.observed_at ?? 0}
          onAnswer={onAnswer}
          close={() => {
            setQuestionTarget(undefined);
            window.requestAnimationFrame(() => {
              if (document.activeElement === document.body)
                bell.current?.focus();
            });
          }}
        />
      )}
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
