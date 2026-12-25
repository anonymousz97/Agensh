import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Badge, date, labels, short } from "./components";
import type { Attempt, Project } from "./types";
import {
  unavailable,
  type Artifact,
  type Check,
  type Manifest,
} from "./evidence";
import { eventRow } from "./logEvents";
import { TaskLogText, ReadError } from "./TaskLogText";
import {
  combinePages,
  useFollow,
  useLogRead,
  type Events,
  type History,
  type LogAttempt,
} from "./useTaskLogs";
import "./taskLogs.css";

type Props = { project: Project; item: Attempt; onDenied?: () => void };

export function TaskLogs({ project, item, onDenied }: Props) {
  const [denied, deny] = useState(false);
  if (project.role !== "owner") return null;
  if (denied)
    return (
      <p role="alert" className="error">
        Không còn quyền đọc nhật ký. Hãy kiểm tra phiên đăng nhập và quyền chủ
        dự án.
      </p>
    );
  return (
    <HistoryViewer
      key={project.id + ":" + item.task_id + ":" + item.id}
      project={project}
      item={item}
      onDenied={() => {
        deny(true);
        onDenied?.();
      }}
    />
  );
}

function attemptName(row: LogAttempt) {
  return [
    short(row.id),
    date(row.created_at),
    labels[row.status] ?? row.status,
    row.run_name || (row.run_id ? "Run " + short(row.run_id) : "Trực tiếp"),
  ].join(" · ");
}

function HistoryViewer({ project, item, onDenied: deny }: Required<Props>) {
  const task = item.task_id;
  const root = "/projects/" + project.id + "/tasks/" + task + "/logs";
  const opener: LogAttempt = {
    id: item.id,
    status: item.status,
    runtime: item.runtime,
    created_at: item.created_at,
    run_id: item.run_id,
    run_name: item.run_name ?? item.sync_run_name,
  };
  const [selected, select] = useState(opener);
  const history = useLogRead<History>(root, {
    deny,
    valid: (data) => data.task_id === task && Array.isArray(data.items),
    merge: combinePages,
  });
  const rows = history.data?.items ?? [];
  // The opener can be older than every attempt on the first history page.
  const options = [...rows];
  for (const pinned of [opener, selected]) {
    if (!options.some((row) => row.id === pinned.id)) options.push(pinned);
  }
  const current = options.find((row) => row.id === selected.id) ?? selected;
  const run = current.run_name || selected.run_name;
  return (
    <div className="task-logs" role="region" aria-label="Nhật ký công việc">
      <small>
        {project.name} · Task {short(task)}
      </small>
      <h2>{item.task_title || "Chưa có tên công việc"}</h2>
      {run && <p className="muted">Project Run · {run}</p>}
      <div className="log-tools">
        <select
          aria-label="Lượt chạy"
          value={current.id}
          onChange={(e) => select(options[e.target.selectedIndex])}
        >
          {options.map((row) => (
            <option key={row.id} value={row.id}>
              {attemptName(
                row.id === selected.id
                  ? { ...row, status: selected.status }
                  : row,
              )}
            </option>
          ))}
        </select>
        {history.data?.next_cursor && (
          <button
            type="button"
            disabled={history.pending}
            onClick={() => history.load(history.data?.next_cursor ?? "")}
          >
            Tải lượt cũ hơn
          </button>
        )}
      </div>
      <ReadError label="Lịch sử lượt chạy" read={history} />
      {history.data && !rows.length && (
        <p className="warning">Không có lượt nào trong lịch sử.</p>
      )}
      <AttemptLog
        key={current.id}
        project={project.id}
        task={task}
        current={current}
        path={root + "/" + current.id}
        deny={deny}
        onStatus={(status) =>
          select((previous) =>
            previous.id === current.id ? { ...current, status } : previous,
          )
        }
        reloadHistory={() => {
          if (!history.pending) history.load();
        }}
      />
    </div>
  );
}

type Scope = {
  project: string;
  task: string;
  attempt: string;
  deny: () => void;
};

function ArtifactRow({
  artifact,
  query,
  scope,
}: {
  artifact: Artifact | Check;
  query: string;
  scope: Scope;
}) {
  const [open, toggle] = useState(false);
  const check = "kind" in artifact ? artifact : null;
  const name = check
    ? "log kiểm thử " + check.kind + " " + (check.position + 1)
    : "báo cáo agent";
  const available = artifact.state === "available" && !!artifact.id;
  return (
    <div className="log-artifact">
      <div className="log-tools">
        {available ? (
          <button
            type="button"
            aria-expanded={open}
            onClick={() => toggle(!open)}
          >
            {open ? "Ẩn " : "Xem "}
            {name}
          </button>
        ) : (
          <strong>
            {name} ·{" "}
            {artifact.state === "available"
              ? unavailable.missing
              : unavailable[artifact.state]}
          </strong>
        )}
        {check ? (
          <strong
            className={
              check.trust === "stale"
                ? "warning"
                : check.exit_code === 0
                  ? "success"
                  : "error"
            }
          >
            {check.trust === "stale"
              ? "Lệch SHA"
              : check.exit_code === 0
                ? "Đạt"
                : check.exit_code == null
                  ? "Chưa rõ"
                  : "Lỗi"}{" "}
            · Exit {check.exit_code ?? "—"} · {short(check.head_sha)}
          </strong>
        ) : (
          <span className="warning">Agent tự báo cáo · Chưa xác minh</span>
        )}
        {artifact.captured_at != null && (
          <small>{date(artifact.captured_at)}</small>
        )}
      </div>
      {available && open && (
        <TaskLogText {...scope} artifact={artifact} query={query} />
      )}
    </div>
  );
}

const categories = [
  "Giao việc",
  "Agent",
  "Công cụ",
  "Kiểm thử",
  "Nghiệm thu",
  "Factory",
  "Lỗi",
];

function AttemptLog({
  project,
  task,
  current,
  path,
  deny,
  reloadHistory,
  onStatus,
}: {
  project: string;
  task: string;
  current: LogAttempt;
  path: string;
  deny: () => void;
  reloadHistory: () => void;
  onStatus: (status: string) => void;
}) {
  const attempt = current.id;
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("");
  const query = search.trim().toLowerCase();
  const events = useLogRead<Events>(path, {
    deny,
    valid: (page) =>
      page.task_id === task &&
      page.attempt_id === attempt &&
      Array.isArray(page.items),
    merge: combinePages,
  });
  const evidence = useLogRead<Manifest>(
    "/projects/" + project + "/attempts/" + attempt + "/evidence",
    {
      deny,
      valid: (manifest) => {
        if (manifest.can_read !== true) {
          deny();
          return false;
        }
        return (
          manifest.attempt_id === attempt && Array.isArray(manifest.checks)
        );
      },
    },
  );
  const data = events.data;
  const status = data?.status ?? current.status;
  const running = ["running", "queued", "accepting", "checking"].includes(
    status,
  );
  const { paused, toggle } = useFollow(running, events.pending, events.load);
  const previousStatus = useRef(status);
  useEffect(() => {
    if (!data) return;
    onStatus(status);
    if (previousStatus.current !== status) {
      previousStatus.current = status;
      evidence.load();
    }
  }, [data?.status]);
  const rows = useMemo(() => data?.items.map(eventRow) ?? [], [data]);
  const shown = rows.filter(
    (row) =>
      (!filter || (filter === "Lỗi" ? row.failed : row.category === filter)) &&
      row.search.includes(query),
  );
  const viewport = useRef<HTMLDivElement>(null);
  const anchor = useRef<{ node: HTMLElement; top: number } | null>(null);
  // Keep the same event at the same reading position when a poll prepends rows.
  function remember() {
    const area = viewport.current;
    const node = area?.querySelector<HTMLElement>(".log-event");
    anchor.current =
      area && node && area.scrollTop >= node.offsetTop
        ? { node, top: node.offsetTop }
        : null;
  }
  useLayoutEffect(() => {
    const saved = anchor.current;
    if (viewport.current && saved?.node.isConnected) {
      viewport.current.scrollTop += saved.node.offsetTop - saved.top;
    }
    remember();
  }, [data, evidence.data]);
  useLayoutEffect(() => {
    if (viewport.current) viewport.current.scrollTop = 0;
    anchor.current = null;
  }, [query, filter]);
  const manifest = evidence.data;
  const items: (Artifact | Check)[] = [
    ...(manifest?.agent ? [manifest.agent] : []),
    ...(manifest?.checks ?? []),
  ];
  const artifacts = items.filter(
    (item) =>
      !filter ||
      ("kind" in item
        ? filter === "Kiểm thử" ||
          (filter === "Lỗi" && (item.exit_code !== 0 || item.trust === "stale"))
        : filter === "Agent"),
  );
  return (
    <>
      <div className="log-tools">
        <strong className="mono">{short(attempt)}</strong>
        <Badge status={status} />
        <small className="log-observed">
          {data ? "Cập nhật · " + date(data.observed_at) : "Chưa cập nhật"}
        </small>
        {running && (
          <button type="button" onClick={toggle}>
            {paused ? "Tiếp tục theo dõi" : "Tạm dừng theo dõi"}
          </button>
        )}
        <button
          type="button"
          disabled={events.pending || evidence.pending}
          onClick={() => {
            events.load();
            evidence.load();
            reloadHistory();
          }}
        >
          Làm mới
        </button>
      </div>
      <div className="log-tools">
        <input
          type="search"
          autoCorrect="off"
          autoCapitalize="off"
          placeholder="Tìm trong nhật ký"
          aria-label="Tìm trong nhật ký"
          autoComplete="off"
          spellCheck={false}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select
          aria-label="Lọc nguồn nhật ký"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        >
          <option value="">Tất cả nguồn</option>
          {categories.map((name) => (
            <option key={name}>{name}</option>
          ))}
        </select>
      </div>
      <small>
        Chỉ tìm trong sự kiện đã tải và nội dung đang mở · Mới nhất trước
      </small>
      <ReadError read={events} label="Sự kiện" />
      <ReadError read={evidence} label="Danh sách báo cáo và kiểm thử" />
      <div
        ref={viewport}
        onScroll={remember}
        tabIndex={0}
        role="region"
        aria-label="Nội dung nhật ký"
        className="log-viewport"
      >
        {data?.error && <p className="error">Lỗi lượt chạy · {data.error}</p>}
        {data?.telemetry_error && (
          <p className="warning">Thiếu dữ liệu đo · {data.telemetry_error}</p>
        )}
        {manifest &&
          !manifest.archive &&
          ["agensh", "codex"].includes(current.runtime) &&
          !data?.telemetry_error && (
            <p className="warning">Chưa có dữ liệu đo của phiên agent.</p>
          )}
        {evidence.pending && !manifest && (
          <p role="status">Đang tải danh sách bằng chứng…</p>
        )}
        {manifest &&
          !manifest.checks.length &&
          (!filter || filter === "Kiểm thử") && (
            <p className="muted">Chưa có log kiểm thử.</p>
          )}
        {artifacts.map((artifact) => (
          <ArtifactRow
            key={
              artifact.id +
              ":" +
              artifact.digest +
              ":" +
              ("kind" in artifact ? artifact.kind + artifact.position : "agent")
            }
            artifact={artifact}
            scope={{ project, task, attempt, deny }}
            query={query}
          />
        ))}
        {events.pending && !data && <p role="status">Đang tải sự kiện…</p>}
        {data && (
          <div className="log-count" role="status">
            {!rows.length
              ? "Chưa ghi nhận sự kiện cho lượt này."
              : !shown.length
                ? "Không có sự kiện phù hợp."
                : shown.length + " / " + rows.length + " sự kiện"}
          </div>
        )}
        {shown.map((row) => (
          <div key={row.id} className="log-event">
            <div>
              <small>{row.time}</small>{" "}
              <strong className={row.failed ? "error" : "log-source"}>
                {row.category}
              </strong>
            </div>
            <div>
              <strong>{row.title}</strong>
              {row.details && " · " + row.details}
              {row.reason && <p>{row.reason}</p>}
              {row.kind !== row.title && (
                <small className="mono">{row.kind}</small>
              )}
            </div>
          </div>
        ))}
        {data?.next_cursor && (
          <button
            type="button"
            disabled={events.pending}
            onClick={() => events.load(data.next_cursor!)}
          >
            Xem sự kiện cũ hơn
          </button>
        )}
      </div>
    </>
  );
}
