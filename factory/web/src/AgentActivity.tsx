import { useEffect, useLayoutEffect, useRef } from "react";
import { date } from "./components";
import { ActivityChanges, type ActivityScope } from "./ActivityChanges";
import { eventRow } from "./logEvents";
import {
  ArtifactRows,
  isFollowing,
  LogToolbar,
  ReadError,
} from "./TaskLogText";
import {
  useLogEvidence,
  useLogRead,
  type AttemptViewProps,
  type Events,
} from "./useTaskLogs";
import "./activity.css";

const steps = {
  proposed: "Đề xuất",
  pending: "Chờ thực hiện",
  inProgress: "Đang thực hiện",
  completed: "Hoàn thành",
};
const kinds = {
  message: "Thông báo",
  decision: "Quyết định và lý do",
  edit: "Chỉnh sửa file",
  terminal: "Terminal",
  plan: "Kế hoạch",
};
const results = {
  completed: "Hoàn thành",
  failed: "Thất bại",
  declined: "Bị từ chối",
  unknown: "Chưa rõ",
};
type Update = {
  seq: number;
  at: number;
  kind: keyof typeof kinds;
  text: string | null;
  plan: { step: string; status: keyof typeof steps }[] | null;
  program: string | null;
  status: keyof typeof results | null;
  exit_code: number | null;
  output: string | null;
  truncated: boolean;
};
type Activity = ActivityScope & {
  status: string;
  runtime: string;
  state: "missing" | "unavailable" | "available";
  items: Update[];
  truncated: boolean;
  check: {
    kind: "check" | "base-check" | "baseline" | "setup" | "baseline-setup";
    position: number;
    started_at: number;
    output: string | null;
    truncated: boolean;
  } | null;
};

function Plan({ item }: { item: Update }) {
  if (!item.plan?.length && !item.text) return null;
  const tracked = item.plan?.some((step) => step.status !== "proposed");
  return (
    <div className="activity-plan">
      <h3>Kế hoạch mới nhất</h3>
      <small>
        {date(item.at)} ·{" "}
        {tracked ? "Tiến độ do công cụ ghi nhận" : "Đề xuất của agent"}
      </small>
      {item.text && <p>{item.text}</p>}
      <ol>
        {item.plan?.map(({ step, status }, index) => (
          <li key={index}>
            <strong className={status}>{steps[status]}</strong> {step}
          </li>
        ))}
      </ol>
      {item.truncated && <small>Kế hoạch đã được rút gọn.</small>}
    </div>
  );
}

function ActivityEvent({ item }: { item: Update }) {
  const { kind, status, exit_code: code } = item;
  const failed = status === "failed" || (code != null && code !== 0);
  const success = !failed && (status === "completed" || code === 0);
  return (
    <li>
      <div className="activity-line">
        <strong className="log-source">{kinds[kind]}</strong>
        {item.program && <code>{item.program}</code>}
        <small>{date(item.at)}</small>
      </div>
      {item.text && <p>{item.text}</p>}
      {(status || code != null) && (
        <strong className={failed ? "error" : success ? "success" : "muted"}>
          {failed
            ? results.failed
            : success && kind === "terminal"
              ? "Thành công"
              : status && results[status]}
          {code != null && " · Mã thoát " + code}
        </strong>
      )}
      {item.output && (
        <details>
          <summary>Đầu ra đã lọc</summary>
          <pre tabIndex={0}>{item.output}</pre>
        </details>
      )}
      {item.truncated && <small> Nội dung đã được rút gọn.</small>}
    </li>
  );
}

function RunningCheck({ check }: { check: NonNullable<Activity["check"]> }) {
  const name = {
    check: "Kiểm thử",
    "base-check": "Kiểm thử bản gốc",
    baseline: "Kiểm tra baseline",
    setup: "Chuẩn bị môi trường",
    "baseline-setup": "Chuẩn bị môi trường kiểm tra bản gốc",
  }[check.kind];
  return (
    <div className="activity-check">
      <strong>
        {name} {check.position + 1} · Đang chạy
      </strong>
      <small> · Từ {date(check.started_at)}</small>
      {check.output && <pre tabIndex={0}>{check.output}</pre>}
      {check.truncated && <small>Chỉ hiển thị phần cuối đã lọc.</small>}
    </div>
  );
}

type SnapshotProps = { view: AttemptViewProps; refresh?: number };

function Evidence({
  view: { project, task, current, deny },
  refresh,
}: SnapshotProps) {
  const attempt = current.id;
  const read = useLogEvidence(project, attempt, deny, refresh);
  const manifest = read.data;
  const artifacts = [
    ...(manifest?.checks ?? []),
    ...(manifest?.agent ? [manifest.agent] : []),
  ];
  return (
    <>
      <ReadError read={read} label="Kiểm thử và báo cáo" />
      {read.pending && !manifest && (
        <p role="status">Đang tải kết quả kiểm thử…</p>
      )}
      {manifest && !artifacts.length && (
        <p className="muted">Chưa có kết quả kiểm thử hoặc báo cáo.</p>
      )}
      <ArtifactRows
        artifacts={artifacts}
        scope={{ project, task, attempt, deny }}
      />
    </>
  );
}

function FactoryHistory({
  view: { path, task, current, deny },
  refresh,
}: SnapshotProps) {
  const read = useLogRead<Events>(path, {
    deny,
    refresh,
    valid: (page) =>
      page.task_id === task &&
      page.attempt_id === current.id &&
      page.run_id === current.run_id &&
      Array.isArray(page.items),
  });
  const data = read.data;
  return (
    <>
      <h3>Lịch sử Factory</h3>
      <ReadError read={read} label="Sự kiện" />
      {read.pending && !data && <p role="status">Đang tải sự kiện…</p>}
      {data?.error && <p className="error">Lỗi lượt chạy · {data.error}</p>}
      {data && !data.items.length && <p>Chưa ghi nhận sự kiện cho lượt này.</p>}
      <ol className="activity-events">
        {data?.items
          .slice(0, 12)
          .map(eventRow)
          .map((row) => (
            <li key={row.id}>
              <div className="activity-line">
                <strong className={row.failed ? "error" : "log-source"}>
                  {row.title}
                </strong>
                <small>{row.time}</small>
              </div>
              {row.details}
              {row.reason && <p>{row.reason}</p>}
            </li>
          ))}
      </ol>
      {data && (data.next_cursor || data.items.length > 12) && (
        <p>Xem thêm sự kiện trong Nhật ký.</p>
      )}
    </>
  );
}

function Timeline({ data, view }: { data?: Activity; view: AttemptViewProps }) {
  const items = data?.items ?? [];
  const plan = items.find((item) => item.kind === "plan");
  const events = items.filter((item) => item.kind !== "plan");
  const viewport = useRef<HTMLDivElement>(null);
  const anchor = useRef<{ node: HTMLElement; top: number } | null>(null);
  function remember() {
    const area = viewport.current;
    anchor.current = null;
    if (!area || area.scrollTop === 0) return;
    for (const node of area.querySelectorAll<HTMLElement>(
      ".activity-events > li",
    )) {
      if (node.offsetTop + node.offsetHeight > area.scrollTop) {
        if (node.offsetTop <= area.scrollTop)
          anchor.current = { node, top: node.offsetTop };
        break;
      }
    }
  }
  useLayoutEffect(() => {
    const saved = anchor.current;
    if (saved?.node.isConnected && viewport.current)
      viewport.current.scrollTop += saved.node.offsetTop - saved.top;
    remember();
  }, [data]);

  return (
    <div
      className="activity-stream"
      ref={viewport}
      onScroll={remember}
      tabIndex={0}
      role="region"
      aria-label="Diễn biến"
    >
      {plan && <Plan item={plan} />}
      {data?.check && <RunningCheck check={data.check} />}
      <Evidence view={view} refresh={data?.observed_at} />
      {data && !items.length && (
        <p className="muted">
          {data.state === "unavailable"
            ? "Không đọc được hoạt động công khai của agent."
            : "Chưa có hoạt động công khai của agent cho lượt này."}
        </p>
      )}
      {events.length ? (
        <>
          <h3>Diễn biến · Mới nhất trước</h3>
          <ol className="activity-events">
            {events.map((item) => (
              <ActivityEvent key={item.seq} item={item} />
            ))}
          </ol>
        </>
      ) : (
        <FactoryHistory view={view} refresh={data?.observed_at} />
      )}
      {data?.truncated && (
        <p className="warning">
          Hoạt động đã được rút gọn. Xem lịch sử kỹ thuật trong Nhật ký.
        </p>
      )}
    </div>
  );
}

export function AgentActivity(view: AttemptViewProps) {
  const { current, path, task, project, deny, onStatus, reloadHistory } = view;
  const root = path + "/activity";
  function matches(value: ActivityScope) {
    return (
      value.project_id === project &&
      value.task_id === task &&
      value.attempt_id === current.id &&
      value.run_id === current.run_id
    );
  }
  const read = useLogRead<Activity>(root, {
    deny,
    valid: (value) => matches(value) && Array.isArray(value.items),
  });
  const data = read.data;
  const status = data?.status ?? current.status;
  useEffect(() => {
    if (data) onStatus(data.status);
  }, [data?.status]);
  return (
    <>
      <LogToolbar current={current} read={read} refresh={reloadHistory} />
      <ReadError read={read} label="Hoạt động" />
      <small>
        Kế hoạch và thông báo do agent tự báo cáo. Hoạt động không phải bằng
        chứng nghiệm thu.
      </small>
      {read.pending && !data && <p role="status">Đang tải hoạt động…</p>}
      {(data || read.error) && (
        <div className="activity-layout">
          <Timeline view={view} data={data} />
          <ActivityChanges
            root={root + "/changes"}
            matches={matches}
            deny={deny}
            refresh={data?.observed_at}
            running={isFollowing(status)}
          />
        </div>
      )}
    </>
  );
}
