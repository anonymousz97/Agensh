import { AssignmentInfo } from "./AssignmentInfo";
import { CapacityPanel, queueReason, providerWait } from "./CapacityPanel";
import type { Capacity } from "./types";
import { api } from "./api";
import {
  Badge,
  date,
  Empty,
  Panel,
  short,
  focusAttemptTrigger,
} from "./components";
import type { ViewProps } from "./Views";
import type { SessionHistory } from "./useSessionHistory";

function nativeLabels(items: SessionHistory["items"]) {
  // Concurrent provider sessions can share a timestamp prefix. Recheck the
  // loaded history when paging in case even the abbreviated ends coincide.
  const labels = new Map<string, string>();
  const first = new Map<string, string>();
  for (const { native_session: id } of items) {
    if (!id || labels.has(id)) continue;
    const label = id.length > 15 ? `${id.slice(0, 8)}…${id.slice(-6)}` : id;
    const other = first.get(label);
    if (other) {
      labels.set(other, other);
      labels.set(id, id);
    } else {
      first.set(label, id);
      labels.set(id, label);
    }
  }
  return labels;
}

export function SessionsView({
  project,
  system,
  action,
  inspect,
  history,
  capacity,
  run,
}: ViewProps & { history: SessionHistory; capacity: Capacity | null }) {
  const waiting = new Map(capacity?.waiting.map((q) => [q.id, q.reason]));
  const sessions = nativeLabels(history.items);
  return (
    <>
      <CapacityPanel data={capacity} filtered={!!run} open={inspect} />
      <Panel
        title="Sessions & attempts"
        note={`Đã tải ${history.items.length} attempts trong phạm vi ${run ? "run đã chọn" : "dự án"} · Chỉ số phía trên tính toàn phạm vi`}
      >
        {history.error && (
          <div className="banner error" role="alert">
            Không tải được lịch sử Sessions: {history.error.message}
            <button onClick={history.retry} disabled={!!history.pending}>
              {history.error.expired ? "Đọc lại từ đầu" : "Thử lại lịch sử"}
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
          <div
            tabIndex={0}
            className="table-scroll"
            role="region"
            aria-label="Lịch sử thực thi"
          >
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
                        onClickCapture={focusAttemptTrigger}
                        onClick={() => inspect(a)}
                      >
                        {short(a.generation ?? a.id)}
                      </button>
                      <p
                        className="cell-note"
                        title={
                          a.sync_run_name
                            ? (a.task_title ?? undefined)
                            : undefined
                        }
                      >
                        {a.sync_run_name ?? a.task_title ?? short(a.task_id)}
                      </p>
                    </td>
                    <td>
                      {a.agent_profile ? (
                        <AssignmentInfo value={a} />
                      ) : (
                        a.runtime
                      )}
                      {a.native_session && (
                        <p className="cell-note mono" title={a.native_session}>
                          Native: {sessions.get(a.native_session)}
                        </p>
                      )}
                    </td>
                    <td>
                      <Badge status={a.status} />
                      {a.status === "queued" &&
                        (waiting.has(a.id) || a.waiting) && (
                          <p className="cell-note">
                            {waiting.has(a.id) &&
                            waiting.get(a.id) !== a.waiting?.reason
                              ? queueReason(waiting.get(a.id)!)
                              : providerWait(a)}
                          </p>
                        )}
                      {a.recovery && (
                        <p className="cell-note">
                          Tự giao lại {a.recovery.round}/2
                        </p>
                      )}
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
                        <button
                          onClickCapture={focusAttemptTrigger}
                          onClick={() => inspect(a)}
                        >
                          Chi tiết →
                        </button>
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
