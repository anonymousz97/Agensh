import { useEffect, useRef, type ReactNode } from "react";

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
  assigned: "Đã giao",
  running: "Đang chạy",
  review: "Chờ nghiệm thu",
  done: "Đã nghiệm thu",
  accepted: "Đã chấp nhận",
  synced: "Đã đồng bộ",
  rejected: "Yêu cầu sửa",
  failed: "Thất bại",
  cancelled: "Đã hủy",
  queued: "Trong hàng đợi",
  draft: "Chưa start",
  starting: "Đang khởi động",
  checking: "Đang kiểm tra",
  paused: "Đã pause",
  pausing: "Đang chờ drain",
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
      <span className="empty-mark">∷</span>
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
export function Modal({
  title,
  close,
  children,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    ref.current?.showModal();
    return () => ref.current?.close();
  }, []);
  return (
    <dialog ref={ref} onCancel={close} aria-labelledby="dialog-title">
      <div className="modal-header">
        <h2 id="dialog-title">{title}</h2>
        <button className="icon-button" onClick={close} aria-label="Đóng">
          ×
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
export function Icon({ name }: { name: string }) {
  const paths: Record<string, ReactNode> = {
    tasks: (
      <>
        <rect x="4" y="3" width="16" height="18" rx="2" />
        <path d="M8 8h8M8 12h8M8 16h5" />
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
