import { Icon } from "./components";
import type { Project, System } from "./types";
export function Sidebar({
  identity,
  projects,
  selected,
  system,
  tabs,
  current,
  onSelect,
  onAdd,
  onLogout,
}: {
  identity: string;
  projects: Project[];
  selected: string;
  system: System | null;
  tabs: { id: string; title: string }[];
  current: string;
  onSelect: (id: string) => void;
  onAdd?: () => void;
  onLogout: () => void;
}) {
  return (
    <aside className="sidebar">
      <a className="brand" href="#/tasks">
        <div className="brand-mark">
          F<span>▰</span>
        </div>
        <span>
          SWE AGENT<b>FACTORY</b>
        </span>
      </a>
      <div className="workspace-label">
        WORKSPACE <span>LOCAL</span>
      </div>
      <label className="project-selector">
        <span>Dự án hiện tại</span>
        <select
          value={selected}
          onChange={(e) => onSelect(e.target.value)}
          aria-label="Dự án hiện tại"
        >
          {!projects.length && <option value="">Chưa có dự án</option>}
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      </label>
      {onAdd && (
        <button className="sidebar-add" onClick={onAdd}>
          ＋ Kết nối dự án
        </button>
      )}
      <span className="nav-heading">DÂY CHUYỀN SẢN XUẤT</span>
      <nav aria-label="Điều hướng công xưởng">
        {tabs.map((t) => (
          <a
            key={t.id}
            href={`#/${t.id}`}
            aria-label={t.title}
            title={t.title}
            aria-current={current === t.id ? "page" : undefined}
          >
            <Icon name={t.id} />
            <span>{t.title}</span>
          </a>
        ))}
      </nav>
      <div className="sidebar-bottom">
        <div
          className={`runner-state ${system?.runner_online ? "online" : ""}`}
        >
          <i />
          <span>Runner {system?.runner_online ? "online" : "offline"}</span>
        </div>
        <p>{system?.max_workers ?? "—"} slots · trusted local mode</p>
        <div className="operator">
          <span className="avatar">{identity[0].toUpperCase()}</span>
          <div>
            <strong>{identity}</strong>
            <small>
              {onAdd
                ? "Factory owner"
                : (projects.find((p) => p.id === selected)?.role ??
                  "Thành viên")}
            </small>
          </div>
          <button onClick={onLogout} aria-label="Đăng xuất">
            ↪
          </button>
        </div>
      </div>
    </aside>
  );
}
