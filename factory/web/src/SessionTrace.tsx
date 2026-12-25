import { useEffect, useState } from "react";
import { api } from "./api";
import { optimizationNotice } from "./agents";
import { date } from "./components";

type Trace = {
  state: "idle" | "running" | "stopped" | "unknown";
  coverage: "partial" | "unknown" | "observed";
  turn_count: number | null;
  event_count: number | null;
  last_event_at: number | null;
  activity_at: number | null;
  stop_reason: string | null;
  turns: {
    number: number;
    started_at: number;
    ended_at: number | null;
    tool_calls: number;
    stop: string | null;
  }[];
  events: {
    id: string;
    event: string;
    turn?: number;
    seq?: number;
    status?: string;
    stop?: string;
    at: number;
  }[];
};
const status = {
  idle: "Đang chờ",
  running: "Đang xử lý",
  stopped: "Đã kết thúc",
  unknown: "Chưa rõ trạng thái",
};
const coverage = {
  partial: "Thiếu sự kiện",
  unknown: "Chưa có số đo",
  observed: "Đã ghi nhận",
};
export function SessionTrace({
  project,
  attempt,
  direct,
}: {
  project: string;
  direct: boolean;
  attempt: string;
}) {
  const [data, setData] = useState<Trace | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true,
      timer: number;
    async function read() {
      if (!document.hidden) {
        try {
          const next = await api<Trace>(
            "/projects/" + project + "/attempts/" + attempt + "/session",
          );
          if (alive) {
            setData(next);
            setError("");
          }
        } catch (e) {
          if (alive) {
            setData(null);
            setError(String(e));
          }
        }
      }
      if (alive) timer = window.setTimeout(read, 4000);
    }
    void read();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [project, attempt]);
  return (
    <section aria-label="Diễn biến phiên" className="session-trace">
      <h3>Diễn biến phiên</h3>
      {direct && (
        <p className="muted">
          Codex exec · Thời gian do worker ghi nhận khi đọc sự kiện.
        </p>
      )}
      {error ? (
        <p role="alert" className="error">
          {error}
        </p>
      ) : !data ? (
        <p>Đang tải…</p>
      ) : (
        <>
          <p>
            {status[data.state]} · {coverage[data.coverage]}
            {data.stop_reason && " · " + data.stop_reason}
          </p>
          <p>
            Hoạt động cuối · {date(data.activity_at)}
            <br />
            Sự kiện cuối · {date(data.last_event_at)}
          </p>
          {data.turns.length > 0 && (
            <details>
              <summary>
                {data.turn_count} turn · tối đa 50 turn gần nhất
              </summary>
              <ol aria-label="Các turn gần đây" tabIndex={0}>
                {data.turns.map((t) => (
                  <li key={t.number}>
                    Turn {t.number} · {date(t.started_at)} → {date(t.ended_at)}{" "}
                    · {t.tool_calls} lần dùng công cụ · {t.stop ?? "Đang mở"}
                  </li>
                ))}
              </ol>
            </details>
          )}
          {data.events.length > 0 && (
            <details>
              <summary>
                {data.event_count} sự kiện · tối đa 100 sự kiện gần nhất
              </summary>
              <ol aria-label="Sự kiện gần đây" tabIndex={0}>
                {data.events.map((event) => (
                  <li key={event.id}>
                    #{event.seq ?? "?"} · {date(event.at)} · {event.event}{" "}
                    {event.status &&
                    event.event.endsWith(".optimization.warning")
                      ? optimizationNotice(event.status)
                      : (event.status ?? event.stop)}
                  </li>
                ))}
              </ol>
            </details>
          )}
        </>
      )}
    </section>
  );
}
