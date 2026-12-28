import { Metric, date, short, focusAttemptTrigger } from "./components";
import type { Attempt, Capacity, Slot } from "./types";

const reasons: Record<string, string> = {
  cancelling: "Đang hủy",
  factory_paused: "Xưởng đã tạm dừng",
  recovery: "Chờ đối soát tiến trình",
  host_capacity: "Host đã đầy slot",
  project_capacity: "Dự án đã đầy slot",
  role_capacity: "Vai trò đã đủ số lượt song song",
  run_inactive: "Run chưa sẵn sàng",
  harness_unavailable: "Chờ kết nối công cụ của agent",
  provider_check: "Đang kiểm tra hạn mức",
  model_unavailable: "Chờ model đã chọn khả dụng",
  quota_exhausted: "Chờ cấp lại quota",
  quota_unknown: "Chưa xác nhận quota của nhà cung cấp",
  model_unknown: "Chưa xác định được model",
  pool_paused: "Quỹ đang tạm dừng",
  pool_metering: "Chờ chủ dự án đối soát token",
  pool_capacity: "Quỹ đã đủ số lượt song song",
  pool_budget: "Quỹ không đủ token giữ chỗ",
  run_capacity: "Run đã đầy slot",
  project_budget: "Chờ ngân sách dự án",
  factory_budget: "Chờ ngân sách toàn xưởng",
  run_budget: "Chờ ngân sách run",
  next_turn: "Chờ đến lượt",
  offline: "Chờ kết nối worker",
};
export const queueReason = (code: string) => reasons[code] ?? code;

export function providerWait(item: Attempt) {
  if (item.status !== "queued" || !item.waiting) return null;
  const { reason, reset_at } = item.waiting;
  return (
    queueReason(reason) +
    (reset_at && reset_at * 1000 > Date.now()
      ? " · Dự kiến " + date(reset_at)
      : "")
  );
}

function LiveSlot({ slot, open }: { slot: Slot; open: (id: string) => void }) {
  const r = slot.resources;
  const health = {
    unknown: "Chờ đối soát",
    stale: "Heartbeat quá hạn",
    active: "Đang chạy",
  }[slot.health];
  return (
    <li className="worker-slot">
      <button
        className="text-button"
        onClickCapture={focusAttemptTrigger}
        onClick={() => open(slot.id)}
      >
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
  const sessions = data?.sessions;
  const sessionsNote =
    sessions?.open == null
      ? "Chưa rõ số phiên đang mở"
      : sessions.open + " phiên đang mở";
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
          label="Phiên agent đã ghi nhận"
          value={sessions?.observed ?? "—"}
          note={
            sessions?.missing_identity
              ? sessionsNote +
                " · " +
                sessions.missing_identity +
                " lượt thiếu ID"
              : sessionsNote
          }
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
                {data.counts.generations} generation · {date(data.observed_at)}{" "}
                · CPU tính theo lõi, RAM theo RSS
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
                <li className="worker-slot">
                  Không có slot đang sử dụng trong {scope}.
                </li>
              )}
            </ul>
            {data.containers.length > 0 && (
              <>
                <div className="panel-header">
                  <div>
                    <h2>Dịch vụ của run</h2>
                    <p>
                      CPU và RAM của container được đo riêng với tiến trình
                      worker.
                    </p>
                  </div>
                </div>
                <ul className="worker-slots" aria-label="Dịch vụ của run">
                  {data.containers.map(
                    ({ run_id, service, health, resources, sampled_at }) => (
                      <li className="worker-slot" key={run_id}>
                        <strong>
                          {service} · {short(run_id)}
                        </strong>
                        <span>
                          {
                            {
                              healthy: "Hoạt động",
                              unhealthy: "Lỗi dịch vụ",
                              missing: "Không tìm thấy container",
                              unknown: "Chưa xác minh",
                            }[health]
                          }
                        </span>
                        {resources ? (
                          <span>
                            {resources.cpu_percent}% CPU ·{" "}
                            {(resources.memory_bytes / 2 ** 20).toFixed(1)} MiB
                            RAM
                          </span>
                        ) : (
                          <span>Chưa có số đo CPU/RAM</span>
                        )}
                        <small>
                          {resources?.source ?? "Docker"} · {date(sampled_at)}
                        </small>
                      </li>
                    ),
                  )}
                </ul>
              </>
            )}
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
