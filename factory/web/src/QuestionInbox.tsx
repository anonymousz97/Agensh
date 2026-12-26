import { useEffect, useRef } from "react";
import type { Project } from "./types";
import { date, Icon } from "./components";
import type { PendingQuestion } from "./plans";
import type { useQuestionAlerts } from "./useQuestionAlerts";
import "./questions.css";

export const questionInboxId = "pending-question-inbox";

export function QuestionInbox({
  expanded,
  close,
  questions,
  projects,
  error,
  open,
  opening,
  retry,
  alerts,
}: {
  expanded: boolean;
  close: () => void;
  questions?: PendingQuestion[];
  projects: Project[];
  error: string;
  open: (q: PendingQuestion) => void;
  opening: boolean;
  retry: () => void;
  alerts: ReturnType<typeof useQuestionAlerts>;
}) {
  const { notice, enabled, supported, asking, message, toggle, dismiss } =
    alerts;
  const inbox = useRef<HTMLElement>(null);
  useEffect(() => {
    if (expanded) inbox.current?.scrollIntoView({ block: "nearest" });
  }, [expanded]);
  return (
    <>
      <div className="question-notice" role="status">
        {notice && (
          <>
            <Icon name="bell" />
            <span>Có câu hỏi mới cần bạn trả lời.</span>
            <button disabled={opening} onClick={() => open(notice)}>
              Mở câu hỏi
            </button>
            <button
              className="icon-button"
              aria-label="Ẩn thông báo mới"
              onClick={dismiss}
            >
              <Icon name="close" />
            </button>
          </>
        )}
      </div>
      <section
        id={questionInboxId}
        ref={inbox}
        className="question-inbox"
        aria-labelledby="question-inbox-title"
        hidden={!expanded}
        onKeyDown={(event) => {
          if (event.key === "Escape") close();
        }}
      >
        <header>
          <h2 id="question-inbox-title">Câu hỏi chờ trả lời</h2>
          <button
            className="icon-button"
            aria-label="Đóng danh sách câu hỏi"
            onClick={close}
          >
            <Icon name="close" />
          </button>
        </header>
        {error ? (
          <div className="banner warning" role="status">
            {error} <button onClick={retry}>Thử lại</button>
          </div>
        ) : !questions ? (
          <p role="status">Đang tải câu hỏi…</p>
        ) : questions.length === 0 ? (
          <p>Không có câu hỏi nào đang chờ bạn trả lời.</p>
        ) : (
          <ul>
            {questions.map((q) => (
              <li key={q.attempt_id}>
                <button disabled={opening} onClick={() => open(q)}>
                  <strong>
                    {q.kind === "clarify"
                      ? "Agent · "
                      : q.kind === "repair"
                        ? q.step
                          ? `Bước ${q.step} · Kẹt kiểm thử · `
                          : "Kẹt kiểm thử · "
                        : q.step
                          ? `Bước ${q.step} · `
                          : "Planner · "}
                    {q.title}
                  </strong>
                  <small>
                    {projects.find((p) => p.id === q.project_id)?.name} ·{" "}
                    {q.run_name || "Chạy trực tiếp"} ·{" "}
                    <time dateTime={new Date(q.asked_at * 1000).toISOString()}>
                      {date(q.asked_at)}
                    </time>
                  </small>
                </button>
              </li>
            ))}
          </ul>
        )}
        <footer>
          <label>
            <input
              type="checkbox"
              checked={enabled}
              disabled={asking || (!supported && !enabled)}
              onChange={() => void toggle()}
            />{" "}
            Thông báo trình duyệt trên máy này
          </label>
          <small role="status">
            {message ||
              (supported
                ? "Hiện thông báo kín đáo khi Factory ở nền."
                : "Trình duyệt này chỉ hỗ trợ thông báo trong Factory.")}
          </small>
        </footer>
      </section>
    </>
  );
}
