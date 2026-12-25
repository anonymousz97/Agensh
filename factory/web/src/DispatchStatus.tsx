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
      <span>
        Người giao · <strong>{c.actor ?? "Chưa rõ"}</strong>
      </span>
      <span>
        Lệnh ·{" "}
        <strong>
          {cancelling
            ? "Đang yêu cầu hủy"
            : expired
              ? "Lease đã hết hạn"
              : states[c.state]}
        </strong>
      </span>
      <span>Slot {c.slot ?? "—"}</span>
    </section>
  );
}
