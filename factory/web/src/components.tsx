import {
  useId,
  useLayoutEffect,
  useRef,
  type MouseEvent,
  type ReactNode,
} from "react";

export function unavailableSection(name: string) {
  return {
    default: () => (
      <p role="alert" className="error">
        Không tải được {name}.{" "}
        <button type="button" onClick={() => location.reload()}>
          Tải lại trang
        </button>
      </p>
    ),
  };
}

const initials =
  typeof Intl.Segmenter === "function" ? new Intl.Segmenter("vi") : null;
export function initial(name: string) {
  const text = name.trim().normalize();
  return (
    initials?.segment(text).containing(0)?.segment ??
    Array.from(text)[0] ??
    "A"
  ).toUpperCase();
}

export const number = (value: number) =>
  new Intl.NumberFormat("en", {
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(value);
export const date = (value: number | null) =>
  value ? new Date(value * 1000).toLocaleString("vi-VN") : "Chưa có";
export const short = (value: string | null) =>
  value ? value.slice(0, 8) : "—";
export const labels: Record<string, string> = {
  backlog: "Backlog",
  question: "Chờ trả lời",
  planned: "Đã lập kế hoạch",
  tested: "Đã qua kiểm thử",
  tester_pending: "Chờ Tester",
  staged: "Đã ghép tạm",
  planning: "Đang phân tích",
  completed: "Đã hoàn tất",
  discarded: "Đã bỏ qua",
  assigned: "Đã giao",
  running: "Đang chạy",
  review: "Chờ nghiệm thu",
  done: "Đã nghiệm thu",
  unverified: "Thiếu bằng chứng",
  accepted: "Đã chấp nhận",
  accepting: "Đang tích hợp",
  synced: "Đã đồng bộ",
  rejected: "Yêu cầu sửa",
  failed: "Thất bại",
  cancelled: "Đã hủy",
  queued: "Trong hàng đợi",
  draft: "Chưa start",
  starting: "Đang khởi động",
  checking: "Đang kiểm tra",
  paused: "Đã pause",
  pausing: "Đang tạm dừng",
  stopped: "Đã dừng",
  stopping: "Đang dừng",
  blocked: "Bị chặn",
  unknown: "Chưa rõ",
  confirmed: "Conflict xác nhận",
  clean: "Merge sạch",
  git_error: "Lỗi Git",
};
export function Badge({ status }: { status: string }) {
  return (
    <span className={`badge ${status}`}>
      <i />
      {labels[status] ?? status}
    </span>
  );
}
export function Empty({
  title,
  children,
}: {
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="empty">
      <Icon name="tray" />
      <h3>{title}</h3>
      <p>{children}</p>
    </div>
  );
}
export function Metric({
  label,
  value,
  note,
}: {
  label: string;
  value: ReactNode;
  note: string;
}) {
  return (
    <div className="metric">
      <span>{label}</span>
      <strong>{value}</strong>
      <small>{note}</small>
    </div>
  );
}
// WebKit does not focus clicked buttons. Give showModal() a return target.
export function focusAttemptTrigger(event: MouseEvent<HTMLButtonElement>) {
  event.currentTarget.focus({ preventScroll: true });
}

export function Modal({
  title,
  navigation,
  close,
  children,
}: {
  title: string;
  navigation?: ReactNode;
  close: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const heading = useId();
  useLayoutEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  return (
    <dialog ref={ref} onCancel={close} aria-labelledby={heading}>
      <div className="modal-header">
        <h2 id={heading}>{title}</h2>
        {navigation}
        <button className="icon-button" onClick={close} aria-label="Đóng">
          <Icon name="close" />
        </button>
      </div>
      {children}
    </dialog>
  );
}
export function Panel({
  title,
  note,
  action,
  children,
}: {
  title: string;
  note?: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="panel">
      <div className="panel-header">
        <div>
          <h2>{title}</h2>
          {note && <p>{note}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}
const paths: Record<string, ReactNode> = {
  appearance: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path fill="currentColor" d="M12 3a9 9 0 010 18z" />
    </>
  ),
  board: (
    <>
      <rect x="3" y="4" width="18" height="16" rx="3" />
      <path d="M9 4v16M15 4v16" />
    </>
  ),
  list: <path d="M4 6h.1m4 0H20M4 12h.1m4 0H20M4 18h.1m4 0H20" />,
  link: (
    <path d="M10 13.8a4.8 4.8 0 0 1 0-6.8l3.2-3.2a4.8 4.8 0 1 1 6.8 6.8l-1.8 1.8M14 10.2a4.8 4.8 0 0 1 0 6.8l-3.2 3.2A4.8 4.8 0 1 1 4 13.4l1.8-1.8" />
  ),
  arrow: <path d="M7 17 17 7M7 7h10v10" />,
  window: (
    <>
      <rect x="3" y="4" width="18" height="16" rx="3" />
      <path d="M3 9h18m-15-2.5h.1m2.4 0h.1" />
    </>
  ),
  close: <path d="M6 6l12 12M6 18 18 6" />,
  tray: <path d="M3 13l3-8h12l3 8v6H3zm0 0h6l1 3h4l1-3h6" />,
  sidebar: (
    <>
      <rect x="2.5" y="4" width="19" height="16" rx="3" />
      <path d="M9 4v16M5.5 8h.5m-.5 3h.5m-.5 3h.5" />
    </>
  ),
  search: (
    <>
      <circle cx="10" cy="10" r="7" />
      <path d="m15 15 6 6" />
    </>
  ),
  folder: (
    <path d="M2 7Q2 5 4 5h5l2 2h9q2 0 2 2v9q0 2-2 2H4q-2 0-2-2Zm0 3h20" />
  ),
  logout: (
    <path d="M11 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h6m-1-8h11m-5-5 5 5-5 5" />
  ),
  plus: <path d="M5 12h14M12 5v14" />,
  refresh: <path d="M20 11a8 8 0 1 0-2 7M20 5v6h-6" />,
  info: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 8h.01M11 11h1v5m-1 0h2" />
    </>
  ),
  settings: (
    <>
      <circle cx="8" cy="7" r="3" />
      <circle cx="16" cy="17" r="3" />
      <path d="M3 7h2m6 0h10M3 17h10m6 0h2" />
    </>
  ),
  check: <path d="m4 12 5 5L20 6" />,
  pause: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M10 9v6m4-6v6" />
    </>
  ),
  play: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="m10 8 6 4-6 4z" />
    </>
  ),
  tasks: (
    <>
      <path d="m3 6 1.5 1.5L7 4m4 2h10M3 12l1.5 1.5L7 10m4 2h10M3 18l1.5 1.5L7 16m4 2h10" />
    </>
  ),
  progress: (
    <>
      <path d="M4 19V5M4 19h17M8 15l4-5 4 2 5-8" />
    </>
  ),
  git: (
    <>
      <circle cx="7" cy="5" r="3" />
      <circle cx="7" cy="19" r="3" />
      <circle cx="18" cy="7" r="3" />
      <path d="M7 8v8m11-6c0 5-11 1-11 6" />
    </>
  ),
  sessions: (
    <>
      <rect x="3" y="4" width="18" height="15" rx="2" />
      <path d="m7 9 3 3-3 3m6 0h4" />
    </>
  ),
  usage: (
    <>
      <path d="M4 20h16M6 16v-5m6 5V4m6 12V8" />
    </>
  ),
  agents: (
    <>
      <rect x="4" y="7" width="16" height="13" rx="3" />
      <path d="M12 7V3m-2 0h4M9 12v2m6-2v2m-5 3h4M2 12v3m20-3v3" />
    </>
  ),
  bell: (
    <path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9m-8 12a2.3 2.3 0 0 0 4 0" />
  ),
  help: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M9 9a3 3 0 1 1 4.4 2.65c-1.1.6-1.4 1-1.4 2.35M12 17h.01" />
    </>
  ),
  conflicts: (
    <>
      <path d="m12 3 10 18H2L12 3zm0 6v5m0 3v1" />
    </>
  ),
};

export function Icon({ name }: { name: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      width="19"
      height="19"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {paths[name] ?? paths.tasks}
    </svg>
  );
}
