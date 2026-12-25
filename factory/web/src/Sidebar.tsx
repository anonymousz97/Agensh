import { Fragment, useRef, useEffect } from "react";
import { Icon } from "./components";
import { QuickNavigator } from "./QuickNavigator";
import { tabs } from "./navigation";
import type { System } from "./types";

export function Sidebar({
  identity,
  role,
  system,
  current,
  onLogout,
}: {
  identity: string;
  role: string;
  system: System | null;
  current: string;
  onLogout: () => void;
}) {
  const activeLink = useRef<HTMLAnchorElement>(null);
  useEffect(() => {
    const link = activeLink.current;
    const nav = link?.parentElement;
    if (link && nav && nav.scrollWidth > nav.clientWidth) {
      nav.scrollLeft +=
        link.getBoundingClientRect().left -
        nav.getBoundingClientRect().left -
        (nav.clientWidth - link.offsetWidth) / 2;
    }
  }, [current]);
  const health =
    system?.runner_online == null
      ? "Chưa rõ"
      : system.runner_online
        ? "Online"
        : "Offline";
  return (
    <aside className="sidebar" id="sidebar">
      <a className="brand" href="#/tasks" aria-label="SWE Agent Factory">
        <img src="/assets/factory.svg" alt="" width="34" height="34" />
        <span>Factory</span>
      </a>
      <QuickNavigator current={current} />
      <nav aria-label="Điều hướng công xưởng">
        {tabs.map((t) => (
          <Fragment key={t.id}>
            {t.group && <span className="nav-heading">{t.group}</span>}
            <a
              ref={current === t.id ? activeLink : undefined}
              href={`#/${t.id}`}
              aria-label={t.title}
              title={t.title}
              aria-current={current === t.id ? "page" : undefined}
            >
              <Icon name={t.id} />
              <span>{t.title}</span>
            </a>
          </Fragment>
        ))}
      </nav>
      <div className="sidebar-bottom">
        <div className="runner-state" title={"Runner · " + health}>
          <span className={system?.runner_online ? "success" : "warning"}>
            <i />
            <span>Runner</span> {health}
          </span>
          <small>{system?.max_workers ?? "—"} slots</small>
        </div>
        <div className="operator">
          <span className="avatar" aria-hidden="true" title={identity}>
            {identity[0].toUpperCase()}
          </span>
          <div title={identity + " · " + role}>
            <strong>{identity}</strong>
            <small>{role}</small>
          </div>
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
    </aside>
  );
}
