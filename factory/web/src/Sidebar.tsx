import { useRef, useEffect } from "react";
import { Appearance } from "./Appearance";
import { Icon, initial } from "./components";
import { tabs } from "./navigation";
import type { Project, System } from "./types";

export function Sidebar({
  identity,
  role,
  system,
  project,
  current,
  onLogout,
  setContext,
}: {
  identity: string;
  role: string;
  system: System | null;
  project?: Project;
  current: string;
  onLogout: () => void;
  setContext: (node: HTMLDivElement | null) => void;
}) {
  const activeLink = useRef<HTMLAnchorElement>(null);
  useEffect(() => {
    const link = activeLink.current;
    const nav = link?.parentElement;
    if (!link || !nav) return;
    if (nav.scrollWidth > nav.clientWidth)
      nav.scrollLeft +=
        link.getBoundingClientRect().left -
        nav.getBoundingClientRect().left -
        (nav.clientWidth - link.offsetWidth) / 2;
    if (nav.scrollHeight > nav.clientHeight)
      nav.scrollTop +=
        link.getBoundingClientRect().top -
        nav.getBoundingClientRect().top -
        (nav.clientHeight - link.offsetHeight) / 2;
  }, [current]);
  const health =
    system?.runner_online == null
      ? "Chưa rõ"
      : system.runner_online
        ? "Đã kết nối"
        : "Ngoại tuyến";
  const tones = ["sand", "jade", "clay"];
  return (
    <aside className="sidebar" id="sidebar">
      <div className="rail">
        <nav aria-label="Điều hướng công xưởng">
          {tabs.map((t) => (
            <a
              key={t.id}
              ref={current === t.id ? activeLink : undefined}
              href={"#/" + t.id}
              aria-label={t.title}
              title={t.title}
              data-group={t.group}
              aria-current={current === t.id ? "page" : undefined}
            >
              <Icon name={t.id} />
              <span>{t.title}</span>
            </a>
          ))}
        </nav>
        <div className="rail-tools">
          <Appearance />
          <button
            className="icon-button"
            onClick={onLogout}
            aria-label="Đăng xuất"
            title={"Đăng xuất · " + identity}
          >
            <Icon name="logout" />
          </button>
        </div>
      </div>
      <div className="project-context" id="project-context">
        <div className="context-project">
          <div
            className={
              "project-stamp " +
              tones[(project?.name.codePointAt(0) ?? 0) % tones.length]
            }
            aria-hidden="true"
          >
            {initial(project?.name ?? "Agensh")}
          </div>
          <div>
            <strong title={project?.name}>{project?.name ?? "Agensh"}</strong>
            <small title={project?.base_branch}>
              {project ? (
                <>
                  <Icon name="git" />
                  {project.base_branch}
                </>
              ) : (
                "Factory"
              )}
            </small>
          </div>
        </div>
        <div className="context-body" ref={setContext} />
        {current === "help" && (
          <p className="context-note">
            Tra cứu quy trình và phím tắt trong Help.
          </p>
        )}
        <div className="sidebar-bottom">
          <div className="runner-state">
            <span className={system?.runner_online ? "success" : "warning"}>
              <i />
              Runner · {health}
            </span>
            <small title="Số slot tối đa của runner">
              {system?.max_workers ?? "—"} slot
            </small>
          </div>
          <div className="operator">
            <span className="avatar" aria-hidden="true">
              {initial(identity)}
            </span>
            <div title={identity + " · " + role}>
              <strong>{identity}</strong>
              <small>{role}</small>
            </div>
          </div>
        </div>
      </div>
    </aside>
  );
}
