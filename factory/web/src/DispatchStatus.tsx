import { date, short } from "./components";
import type { DispatchCommand } from "./types";

const states = {
  pending: "Chờ cấp slot",
  accepted: "Đã cấp slot",
  running: "Đang thực thi",
  succeeded: "Đã chạy xong",
  failed: "Thất bại",
  unknown: "Cần đối soát",
  cancelled: "Đã hủy",
};

export function DispatchStatus({ command: c }: { command: DispatchCommand }) {
  const expired =
    c.state === "running" &&
    !!c.lease_until &&
    c.lease_until <= Date.now() / 1000;
  const cancelling =
    c.cancel_requested && ["accepted", "pending", "running"].includes(c.state);
  return (
    <section className="dispatch-status" aria-label="Lệnh giao việc">
      <header>
        <strong>Lệnh {short(c.id)}</strong>
        <span>
          {cancelling
            ? "Đang yêu cầu hủy"
            : expired
              ? "Lease đã hết hạn"
              : states[c.state]}
        </span>
      </header>
      <p>
        {c.actor ?? "Chưa rõ người giao"} · Phiên bản {c.version ?? "—"} · Slot{" "}
        {c.slot ?? "—"}
      </p>
      <small>
        Gửi {date(c.requested_at)} · Nhận {date(c.received_at)}
        {c.ended_at
          ? " · Kết thúc " + date(c.ended_at)
          : c.lease_until
            ? " · Hạn lease " + date(c.lease_until)
            : ""}
      </small>
    </section>
  );
}
