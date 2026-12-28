import type { ReactNode } from "react";
import type { Data, Project, Progress, RunRecord } from "./types";
import { Icon, labels, short } from "./components";

function Preview({
  name,
  tab,
  title,
  children,
}: {
  name: string;
  tab: string;
  title: string;
  children: ReactNode;
}) {
  return (
    <a href={"#/" + tab} title={name} className="desk-window">
      <div className="window-bar">
        <span className="window-dots" aria-hidden="true">
          <i />
          <i />
          <i />
        </span>
        <span>{title}</span>
        <Icon name="arrow" />
      </div>
      <div className="window-pane">{children}</div>
    </a>
  );
}

export function DeskPreviews({
  project,
  run,
  data,
  progress,
  mirror,
}: {
  project: Project;
  run?: RunRecord | null;
  data: Data;
  progress?: Progress | null;
  mirror?: string | null;
}) {
  const latest = data.tasks
    .flatMap((t) =>
      t.delivery
        ? [{ title: t.delivery.sync_run_name || t.title, attempt: t.delivery }]
        : [],
    )
    .sort((a, b) => b.attempt.created_at - a.attempt.created_at);
  // Git and the backlog are project-wide. Sessions follow the selected run.
  const changed = latest.find(
    ({ attempt }) =>
      attempt.base_sha &&
      attempt.head_sha &&
      attempt.base_sha !== attempt.head_sha,
  );
  const sessions = run
    ? latest.filter(({ attempt }) => attempt.run_id === run.id)
    : latest;
  const percent = progress?.total
    ? Math.round((progress.accepted * 100) / progress.total)
    : null;
  return (
    <section className="desk-previews" aria-label="Cửa sổ xem nhanh">
      <h2>
        <Icon name="window" />
        Xem nhanh
      </h2>
      <div className="window-grid">
        <Preview
          name="Mở báo cáo tiến độ"
          tab="progress"
          title={run ? "Nghiệm thu · run đã chọn" : "Nghiệm thu"}
        >
          <div className="window-overview">
            <svg viewBox="0 0 42 42" aria-hidden="true">
              <circle cx="21" cy="21" r="17" />
              {percent != null && percent > 0 && (
                <circle
                  className="window-completed"
                  cx="21"
                  cy="21"
                  r="17"
                  pathLength="100"
                  strokeDasharray={String(percent) + " 100"}
                  transform="rotate(-90 21 21)"
                />
              )}
            </svg>
            <div>
              <b>
                {progress ? progress.accepted + " / " + progress.total : "—"} đã
                nghiệm thu
              </b>
              <small>
                {progress
                  ? "+" + progress.accepted_24h + " trong 24 giờ"
                  : "Chưa có số liệu"}
              </small>
            </div>
          </div>
        </Preview>
        <Preview name="Xem nhánh và các commit" tab="git" title="Nhánh Git">
          <div className="preview-tree">
            <svg viewBox="0 0 28 56" aria-hidden="true">
              <path d="M6 1v54M6 17c0 14 15 5 15 18v8" />
              <circle cx="6" cy="15" r="3.5" />
              <circle cx="21" cy="42" r="3.5" />
            </svg>
            <span title={project.base_branch}>{project.base_branch}</span>
            <code>{short(mirror ?? null)}</code>
            <span>{changed?.title || "Chưa có bản sửa trên trang"}</span>
            <code>{short(changed?.attempt.head_sha ?? null)}</code>
          </div>
        </Preview>
        <Preview
          name="Mở lịch sử thực thi"
          tab="sessions"
          title={run ? "Lượt chạy · run đã chọn" : "Lượt chạy trên trang"}
        >
          <div className="preview-terminal">
            {sessions.length ? (
              sessions.slice(0, 2).map(({ title, attempt }) => (
                <div key={attempt.id}>
                  <span aria-hidden="true">›</span>
                  <span title={title}>{title}</span>
                  <small>{labels[attempt.status] ?? attempt.status}</small>
                </div>
              ))
            ) : (
              <div>
                <span aria-hidden="true">›</span>
                <span>Chưa có lượt chạy trên trang</span>
              </div>
            )}
          </div>
        </Preview>
      </div>
    </section>
  );
}
