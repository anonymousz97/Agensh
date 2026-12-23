import { Metric, date, short } from "./components";
import type { Capacity, Slot } from "./types";

const reasons: Record<string, string> = {
  cancelling: "Đang hủy",
  factory_paused: "Xưởng đã tạm dừng",
  recovery: "Chờ đối soát tiến trình",
  host_capacity: "Host đã đầy slot",
  project_capacity: "Dự án đã đầy slot",
  run_inactive: "Run chưa sẵn sàng",
  run_capacity: "Run đã đầy slot",
  project_budget: "Chờ ngân sách dự án",
  factory_budget: "Chờ ngân sách toàn xưởng",
  run_budget: "Chờ ngân sách run",
  next_turn: "Chờ đến lượt",
  offline: "Chờ kết nối worker",
};
export const queueReason = (code: string) => reasons[code] ?? code;

function LiveSlot({ slot, open }: { slot: Slot; open: (id: string) => void }) {
  const r = slot.resources;
  const health = {
    unknown: "Chờ đối soát",
    stale: "Heartbeat quá hạn",
    active: "Đang chạy",
  }[slot.health];
  return (
    <li className="worker-slot">
      <button className="text-button" onClick={() => open(slot.id)}>
        Slot {slot.number ?? "—"} · {short(slot.generation)}
      </button>
      <span>{health}</span>
      {r ? (
        <>
          <span>
            CPU{" "}
            {r.cpu_percent.toLocaleString("vi-VN", {
              maximumFractionDigits: 1,
            })}
            % · RAM{" "}
            {(r.rss_bytes / 1048576).toLocaleString("vi-VN", {
              maximumFractionDigits: 1,
            })}{" "}
            MiB
          </span>
          <small>
            {r.source} · {r.processes} tiến trình · {date(slot.sampled_at)}
          </small>
        </>
      ) : (
        <span>Chưa có số đo CPU/RAM</span>
      )}
      <small>Lease đến {date(slot.lease_until)}</small>
    </li>
  );
}

export function CapacityPanel({
  data,
  filtered,
  open,
}: {
  data: Capacity | null;
  filtered: boolean;
  open: (id: string) => void;
}) {
  const counts = data?.counts;
  const scope = filtered ? "run" : "dự án";
  const groups = new Map<string, number>();
  for (const { reason } of data?.waiting ?? [])
    groups.set(reason, (groups.get(reason) ?? 0) + 1);
  return (
    <>
      <div className="metrics">
        <Metric
          label={"Đang chạy · toàn " + scope}
          value={counts?.running ?? "—"}
          note={
            data
              ? data.project_active +
                " / " +
                data.project_limit +
                " slot dự án · Host " +
                data.host_limit
              : "Đang lấy hạn mức"
          }
        />
        <Metric
          label="Số generation"
          value={counts?.generations ?? "—"}
          note="Một lần kết nối lại vẫn cùng generation"
        />
        <Metric
          label="Hàng đợi"
          value={counts?.queued ?? "—"}
          note={
            counts
              ? counts.unknown + " lượt cần đối soát"
              : "Chưa có trạng thái"
          }
        />
        <Metric
          label="Runner"
          value={data ? (data.online ? "Online" : "Offline") : "—"}
          note={"Heartbeat · " + date(data?.heartbeat_at ?? null)}
        />
      </div>
      <section className="panel" aria-label="Năng lực worker">
        <div className="panel-header">
          <div>
            <h2>Năng lực worker</h2>
            {data && (
              <p>
                {data.counts.attempts} lượt trong {scope} ·{" "}
                {date(data.observed_at)} · CPU tính theo lõi, RAM theo RSS
              </p>
            )}
          </div>
        </div>
        {data ? (
          <>
            <ul className="worker-slots">
              {data.slots.map((s) => (
                <LiveSlot slot={s} key={s.id} open={open} />
              ))}
              {!data.slots.length && (
                <li>Không có slot đang sử dụng trong {scope}.</li>
              )}
            </ul>
            {!!groups.size && (
              <p className="queue-reasons">
                {data.truncated ? "50 lượt cũ nhất · " : ""}
                {Array.from(
                  groups,
                  ([code, count]) =>
                    count + " " + queueReason(code).toLowerCase(),
                ).join(" · ")}
              </p>
            )}
          </>
        ) : (
          <p className="queue-reasons">Chưa có dữ liệu từ worker.</p>
        )}
      </section>
    </>
  );
}
