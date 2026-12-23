import { api } from "./api";
import { Badge, date, Empty, Metric, Panel, short } from "./components";
import type { ViewProps } from "./Views";
import type { SessionHistory } from "./useSessionHistory";

export function SessionsView({
  project,
  data,
  system,
  action,
  inspect,
  history,
  run,
}: ViewProps & { history: SessionHistory }) {
  return (
    <>
      <div className="metrics">
        <Metric
          label="Đang chạy · đã tải"
          value={
            history.loaded
              ? history.items.filter((a) => a.status === "running").length
              : "—"
          }
          note={`Giới hạn toàn host: ${system?.max_workers ?? "—"}`}
        />
        <Metric
          label="Đã bắt đầu · đã tải"
          value={
            history.loaded
              ? history.items.filter((a) => a.started_at).length
              : "—"
          }
          note="Mỗi attempt là một generation cục bộ"
        />
        <Metric
          label="Hàng đợi · đã tải"
          value={
            history.loaded
              ? history.items.filter((a) => a.status === "queued").length
              : "—"
          }
          note={
            system?.paused
              ? "Đang tạm ngừng cấp việc"
              : "Runner nhận việc theo capacity"
          }
        />
        <Metric
          label="Runner"
          value={system?.runner_online ? "Online" : "Offline"}
          note="Heartbeat có hiệu lực trong 15 giây"
        />
      </div>
      <Panel
        title="Sessions & attempts"
        note={`Đã tải ${history.items.length} attempts trong phạm vi ${run ? "run đã chọn" : "dự án"} · Chỉ số session chỉ tính các dòng đã tải`}
      >
        {history.error && (
          <div className="banner error" role="alert">
            Không tải được lịch sử Sessions: {history.error.message}
            <button onClick={history.retry} disabled={!!history.pending}>
              Thử lại lịch sử
            </button>
          </div>
        )}
        {history.pending && (
          <p role="status">
            {history.pending === "more"
              ? "Đang tải thêm lịch sử…"
              : "Đang làm mới lịch sử…"}
          </p>
        )}
        {!history.items.length ? (
          history.loaded && !history.pending ? (
            <Empty title="Chưa có session">
              Giao một task từ tab Giao việc để tạo attempt.
            </Empty>
          ) : null
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Session / task</th>
                  <th>Runtime</th>
                  <th>Trạng thái</th>
                  <th>Bắt đầu</th>
                  <th>Điều khiển</th>
                </tr>
              </thead>
              <tbody>
                {history.items.map((a) => (
                  <tr key={a.id} data-attempt-id={a.id}>
                    <td>
                      <button
                        className="text-button mono"
                        onClick={() => inspect(a)}
                      >
                        {short(a.generation ?? a.id)}
                      </button>
                      <p className="cell-note">
                        {data.tasks.find((t) => t.id === a.task_id)?.title ??
                          short(a.task_id)}
                      </p>
                    </td>
                    <td>
                      {a.runtime}
                      {a.native_session && (
                        <p className="cell-note mono">
                          Native: {short(a.native_session)}
                        </p>
                      )}
                    </td>
                    <td>
                      <Badge status={a.status} />
                      {a.status === "running" &&
                        (!system?.runner_online ||
                          (a.heartbeat_at &&
                            Date.now() / 1000 - a.heartbeat_at > 15)) && (
                          <p className="warning">Telemetry stale</p>
                        )}
                    </td>
                    <td>{date(a.started_at)}</td>
                    <td>
                      {project.role !== "viewer" &&
                      ["queued", "running"].includes(a.status) ? (
                        <button
                          disabled={a.cancel_requested}
                          onClick={() =>
                            action(() =>
                              api(
                                `/projects/${project.id}/attempts/${a.id}/cancel`,
                                {},
                              ),
                            )
                          }
                        >
                          {a.cancel_requested
                            ? "Đang yêu cầu hủy…"
                            : "Yêu cầu hủy"}
                        </button>
                      ) : (
                        <button onClick={() => inspect(a)}>Chi tiết →</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {history.loaded && (
          <div className="row-actions">
            {history.nextCursor ? (
              <button onClick={history.loadMore} disabled={!!history.pending}>
                Tải thêm lịch sử
              </button>
            ) : (
              <p role="status">Đã tải hết lịch sử trong phạm vi này.</p>
            )}
          </div>
        )}
      </Panel>
    </>
  );
}
