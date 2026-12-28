import { useState } from "react";
import { GoalMetrics } from "./GoalMetrics";
import {
  Badge,
  date,
  Empty,
  labels,
  Metric,
  Panel,
  short,
  focusAttemptTrigger,
} from "./components";
import { PagedList } from "./PagedList";
import type { Event, GitHubEvidence, Repair } from "./types";
import { GitHubSummary } from "./GitHubDelivery";
import { repairLabel } from "./RepairQuestion";
import type { ViewProps } from "./Views";

type Item = {
  id: string;
  title: string;
  sync_run_name?: string | null;
  attempt_id: string | null;
  attempt_count: number;
  head_sha: string | null;
  status: string;
  repair?: Repair | null;
  pull: number | null;
  delivery: string | null;
  external?: GitHubEvidence | null;
  reviewer: string | null;
  checks: { passed: number; total: number; stale: number };
  blocked_by: { id: string; title: string | null }[];
};
const stages: Record<string, string> = {
  ...labels,
  unverified: "Thiếu bằng chứng",
  accepting: "Đang tích hợp",
  merged: "Đã merge",
  included: "Đã tích hợp cùng kế hoạch",
};

function lead(value: number | null) {
  if (value === null) return "Chưa đủ dữ liệu";
  if (value < 60) return Math.round(value) + " giây";
  if (value < 3600) return Math.round(value / 60) + " phút";
  return (
    (value / 3600).toLocaleString("vi-VN", { maximumFractionDigits: 1 }) +
    " giờ"
  );
}

export function ProgressView({
  data,
  run,
  project,
  system,
  inspect,
  openPlan,
}: ViewProps) {
  const [filter, setFilter] = useState("");
  const p = data.progress;
  if (!p) return <p>Chưa có dữ liệu tiến độ.</p>;
  const root = "/projects/" + project.id + "/";
  const scope = run ? "&run_id=" + run.id : "";
  const pipeline =
    root +
    "progress/page?limit=25" +
    scope +
    (filter ? "&status=" + filter : "");
  const count = (status: string) => p.counts[status] ?? 0;
  return (
    <>
      <div className="metrics">
        <Metric
          label="Đã nghiệm thu"
          value={p.accepted + " / " + p.total}
          note={
            run
              ? "Mỗi task đã giao trong run tính một lần"
              : "Toàn bộ công việc của dự án"
          }
        />
        <Metric
          label="Cần chú ý"
          value={
            count("blocked") +
            count("unknown") +
            count("unverified") +
            count("failed")
          }
          note="Bị chặn, thất bại hoặc thiếu xác nhận"
        />
        <Metric
          label="Đạt trong 24 giờ"
          value={p.accepted_24h}
          note={"Tính đến " + date(p.observed_at)}
        />
        <Metric
          label="Thời gian trung bình"
          value={lead(p.mean_lead_seconds)}
          note="Từ tạo task tới nghiệm thu, toàn kỳ"
        />
      </div>
      {(!system?.runner_online || p.coverage === "partial") && (
        <p className="banner" role="status">
          Dữ liệu chưa đầy đủ.{" "}
          {!system?.runner_online ? "Runner mất kết nối. " : ""}
          {p.coverage === "partial"
            ? "Có task bị chặn hoặc chưa đối soát. "
            : ""}
          Số liệu dựa trên bản ghi tại Factory.
        </p>
      )}
      <GoalMetrics
        project={project}
        run={run}
        observed={p.observed_at}
        inspect={inspect}
        openPlan={openPlan}
      />
      <div role="region" aria-label="Tiến độ công việc">
        <Panel
          title="Tiến độ công việc"
          note={
            count("running") +
            " đang chạy · " +
            count("review") +
            " chờ nghiệm thu · " +
            count("assigned") +
            " đã giao" +
            (count("staged") ? " · " + count("staged") + " đã ghép tạm" : "")
          }
          action={
            <select
              aria-label="Lọc tiến độ"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            >
              <option value="">Mọi trạng thái</option>
              {Array.from(
                new Set([
                  ...Object.keys(p.counts),
                  ...(filter ? [filter] : []),
                ]),
              )
                .sort()
                .map((s) => (
                  <option key={s} value={s}>
                    {stages[s] ?? s} ({count(s)})
                  </option>
                ))}
            </select>
          }
        >
          <PagedList<Item>
            url={pipeline}
            observed={p.observed_at}
            buttons={["Nhóm trước", "Nhóm sau"]}
          >
            {(items) =>
              !items.length ? (
                <Empty title="Không có task trong phạm vi này" />
              ) : (
                <div
                  className="table-scroll"
                  role="region"
                  aria-label="Bảng tiến độ"
                  tabIndex={0}
                >
                  <table>
                    <thead>
                      <tr>
                        <th>Công việc</th>
                        <th>Trạng thái</th>
                        <th>Kiểm tra</th>
                        <th>Bàn giao</th>
                      </tr>
                    </thead>
                    <tbody>
                      {items.map((item) => {
                        const id = item.attempt_id;
                        return (
                          <tr key={item.id}>
                            <td>
                              <small className="mono">
                                {short(item.id)} · {item.attempt_count} lượt
                              </small>
                              {id ? (
                                <button
                                  className="text-button"
                                  onClickCapture={focusAttemptTrigger}
                                  onClick={() => inspect(id)}
                                  title={
                                    item.sync_run_name ? item.title : undefined
                                  }
                                >
                                  {item.sync_run_name ?? item.title}
                                </button>
                              ) : (
                                <strong>{item.title}</strong>
                              )}
                            </td>
                            <td>
                              {item.status === "unverified" ? (
                                <span className="badge blocked">
                                  Thiếu bằng chứng
                                </span>
                              ) : (
                                <Badge status={item.status} />
                              )}
                              {item.repair && (
                                <small>
                                  {repairLabel(
                                    item.repair,
                                    item.status,
                                    item.status === "question" &&
                                      !!item.head_sha,
                                  )}
                                </small>
                              )}
                              {item.blocked_by.map((t) => (
                                <small key={t.id}>
                                  Đợi {t.title ?? short(t.id)}
                                </small>
                              ))}
                            </td>
                            <td>
                              {item.checks.total
                                ? item.checks.passed +
                                  "/" +
                                  item.checks.total +
                                  " đạt"
                                : "Chưa có kết quả"}
                              {item.checks.stale > 0 && (
                                <small>
                                  {item.checks.stale} check lệch SHA
                                </small>
                              )}
                            </td>
                            <td>
                              {id ? (
                                <button
                                  className="text-button mono"
                                  onClickCapture={focusAttemptTrigger}
                                  onClick={() => inspect(id)}
                                >
                                  {item.pull && !item.external
                                    ? "PR #" + item.pull
                                    : "Lượt " + short(id)}{" "}
                                  · {short(item.head_sha)}
                                </button>
                              ) : (
                                "Chưa giao"
                              )}
                              {item.external && (
                                <GitHubSummary info={item.external} />
                              )}
                              {item.delivery && !item.external && (
                                <small>
                                  {stages[item.delivery] ?? item.delivery}
                                </small>
                              )}
                              {item.reviewer && (
                                <small>Duyệt bởi {item.reviewer}</small>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )
            }
          </PagedList>
        </Panel>
      </div>
      <Panel
        title="Dòng thời gian sản xuất"
        note="Sự kiện và quyết định có lưu vết · 50 sự kiện mỗi trang"
      >
        <PagedList<Event>
          url={root + "events/page?limit=50" + scope}
          observed={p.observed_at}
        >
          {(items) =>
            !items.length ? (
              <Empty title="Chưa có hoạt động">
                Các lệnh, session và quyết định nghiệm thu sẽ xuất hiện ở đây.
              </Empty>
            ) : (
              <ol className="timeline">
                {items.map((event) => (
                  <li key={event.id}>
                    <div className="timeline-dot" />
                    <div>
                      <strong>{event.kind.replaceAll(".", " / ")}</strong>
                      <p>
                        {event.actor}{" "}
                        {event.attempt_id && (
                          <button
                            className="text-button mono"
                            onClickCapture={focusAttemptTrigger}
                            onClick={() =>
                              event.attempt_id && inspect(event.attempt_id)
                            }
                          >
                            · Xem lượt {short(event.attempt_id)}
                          </button>
                        )}
                      </p>
                      <small>
                        {Object.entries(event.detail)
                          .map(([k, v]) => k + " · " + String(v))
                          .join(" · ")}
                      </small>
                    </div>
                    <time>{date(event.created_at)}</time>
                  </li>
                ))}
              </ol>
            )
          }
        </PagedList>
      </Panel>
    </>
  );
}
