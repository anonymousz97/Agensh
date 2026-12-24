import { useEffect, useRef, useState } from "react";
import { Icon } from "./components";
import { topics, type Step, type Topic } from "./helpContent";
import type { Project, System } from "./types";
import "./help.css";

type Props = {
  project?: Project;
  system: System | null;
  connect?: () => void;
  query?: string;
  tabs: { id: string; title: string }[];
};

function link(topic: string, step?: number) {
  return "#/help?topic=" + topic + (step ? "&step=" + step : "");
}

function normalize(text: string) {
  return text
    .toLowerCase()
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .replaceAll("đ", "d")
    .replaceAll("**", "");
}

// Index the same step text and examples the operator sees. Each result opens its exact step.
const index = topics.map((topic) => ({
  topic,
  general: normalize([topic.title, topic.intro, topic.terms].join(" ")),
  sections: topic.steps.map((step) =>
    normalize(
      [
        step.title,
        step.body,
        step.note,
        step.example?.label,
        step.example?.code,
      ].join(" "),
    ),
  ),
}));

function matches(text: string) {
  const words = normalize(text).trim().split(/\s+/);
  return index.flatMap(({ topic, general, sections }) => {
    const step = sections.findIndex((s) => words.every((w) => s.includes(w)));
    if (
      step === -1 &&
      !words.every(
        (w) => general.includes(w) || sections.some((s) => s.includes(w)),
      )
    )
      return [];
    return [{ topic, step: step + 1 }];
  });
}

function RichText({ text }: { text: string }) {
  return (
    <>
      {text
        .split("**")
        .map((part, i) => (i % 2 ? <strong key={i}>{part}</strong> : part))}
    </>
  );
}

function Command({ label, code }: NonNullable<Step["example"]>) {
  const [feedback, setFeedback] = useState("");
  const snippet = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!feedback) return;
    const timer = window.setTimeout(() => setFeedback(""), 3500);
    return () => window.clearTimeout(timer);
  }, [feedback]);
  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setFeedback("Đã sao chép");
    } catch {
      const selection = window.getSelection();
      if (selection && snippet.current) {
        selection.selectAllChildren(snippet.current);
        setFeedback("Đã chọn nội dung. Nhấn Ctrl+C, ⌘C hoặc chọn Sao chép.");
      } else {
        setFeedback("Hãy chọn và sao chép nội dung bên dưới.");
      }
    }
  }
  return (
    <div className="help-example">
      <div>
        <span>{label}</span>
        <span role="status">{feedback}</span>
        <button aria-label={"Sao chép " + label} onClick={copy}>
          <svg
            width="15"
            height="15"
            viewBox="0 0 24 24"
            stroke="currentColor"
            fill="none"
            strokeWidth="1.8"
            aria-hidden="true"
          >
            <rect x="8" y="8" width="12" height="13" rx="2" />
            <path d="M15 5V3H3v13h2" />
          </svg>
          Sao chép
        </button>
      </div>
      <pre role="region" aria-label={label}>
        <code ref={snippet}>{code}</code>
      </pre>
    </div>
  );
}

function Conditions({
  system,
  project,
  connect,
}: Pick<Props, "system" | "project" | "connect">) {
  if (!system)
    return (
      <p className="banner warning">
        Chưa có dữ liệu vận hành. Bạn vẫn có thể đọc hướng dẫn.
      </p>
    );
  const worker = system.restore_id
    ? "Chỉ đọc"
    : !system.runner_online
      ? "Ngoại tuyến"
      : system.paused
        ? "Tạm dừng cấp việc"
        : "Đang chạy";
  const codex =
    system.codex_available == null
      ? "Chưa xác nhận"
      : system.codex_available
        ? "Đã kết nối"
        : "Chưa sẵn sàng";
  return (
    <>
      <section className="help-conditions" aria-label="Điều kiện chạy">
        <div>
          <Icon name="sessions" />
          <div>
            <small>Worker</small>
            <b>
              {worker} · {system.max_workers} slot
            </b>
          </div>
        </div>
        <div>
          <Icon name="git" />
          <div>
            <small>Repository</small>
            <b>
              {project
                ? project.base_branch +
                  " · " +
                  project.check_count +
                  " lệnh nghiệm thu"
                : "Chưa chọn dự án"}
            </b>
          </div>
        </div>
        <div>
          <Icon name="agents" />
          <div>
            <small>Codex</small>
            <b>{codex}</b>
          </div>
        </div>
      </section>
      {!project && !connect && !system.restore_id ? (
        <p className="help-context">
          Bạn cần chủ dự án cấp quyền để xem repo và giao việc.
        </p>
      ) : project?.role === "viewer" && !system.restore_id ? (
        <p className="help-context">
          Bạn đang có quyền Chỉ xem. Liên hệ chủ dự án nếu cần giao việc.
        </p>
      ) : project && !project.check_count ? (
        <p className="help-context">
          Chủ dự án cần thêm lệnh nghiệm thu trong Cấu hình trước khi tạo run.
        </p>
      ) : null}
    </>
  );
}

function Guide({
  topic,
  tabs,
  project,
  system,
  connect,
}: Props & { topic: Topic }) {
  const next = topics.find((t) => t.id === topic.next);
  const repoId =
    project && /^[a-f0-9]{32}$/.test(project.id) ? project.id : "PROJECT_ID";
  const showRepo = topic.id === "start" || topic.id === "projects";
  return (
    <article className="help-article" aria-labelledby="help-title">
      <header>
        <h2 id="help-title" tabIndex={-1}>
          {topic.title}
        </h2>
        <p>{topic.intro}</p>
        {showRepo && system?.repository_root && (
          <p className="help-root">
            Thư mục repo được phép <code>{system.repository_root}</code>
          </p>
        )}
        {topic.id === "start" && project?.require_pr && (
          <p className="help-context">
            Dự án đang chọn bắt buộc PR. Hãy dùng dự án nội bộ riêng cho bài thử
            hoặc xem <a href={link("review")}>quy trình PR Gitea</a>.
          </p>
        )}
        <div className="help-actions">
          {connect && showRepo && (
            <button className="primary" onClick={connect}>
              Kết nối dự án
            </button>
          )}
          {project &&
            topic.tools?.map((id) => (
              <a key={id} href={"#/" + id}>
                Mở {tabs.find((t) => t.id === id)?.title}
                <span aria-hidden="true"> ↗</span>
              </a>
            ))}
        </div>
      </header>
      <ol>
        {topic.steps.map((item, i) => (
          <li key={item.title} tabIndex={-1} id={"help-step-" + (i + 1)}>
            <h3>{item.title}</h3>
            <p>
              <RichText text={item.body} />
            </p>
            {item.example && (
              <Command
                label={item.example.label}
                code={item.example.code.replaceAll("PROJECT_ID", repoId)}
              />
            )}
            {item.note && (
              <p className="help-note">
                <RichText text={item.note} />
              </p>
            )}
          </li>
        ))}
      </ol>
      {next && (
        <footer>
          <a href={link(next.id)}>Tiếp theo · {next.title} →</a>
          <button className="text-button" onClick={() => window.scrollTo(0, 0)}>
            Lên đầu trang ↑
          </button>
        </footer>
      )}
    </article>
  );
}

export default function HelpView(props: Props) {
  const params = new URLSearchParams(props.query);
  const active = topics.find((t) => t.id === params.get("topic")) ?? topics[0];
  const step = Number(params.get("step"));
  const [query, setQuery] = useState("");
  const search = useRef<HTMLInputElement>(null);
  const resultsArea = useRef<HTMLElement>(null);
  const previous = useRef(props.query);
  const searching = !!query.trim();
  const results = searching ? matches(query) : [];
  useEffect(() => {
    const changed = previous.current !== props.query;
    if (searching) {
      // A history action may change the destination while results replace the article.
      if (changed) setQuery("");
      else {
        const list = resultsArea.current;
        if (list && list.getBoundingClientRect().top < 0)
          list.scrollIntoView({ block: "start" });
      }
      return;
    }
    previous.current = props.query;
    // A manual clear keeps keyboard focus in search. Reopening a result refocuses its step.
    if (!changed && document.activeElement === search.current) return;
    const target = document.getElementById("help-step-" + step);
    if (target) {
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: "start" });
    } else if (changed) {
      document.getElementById("help-title")?.focus({ preventScroll: true });
      window.scrollTo(0, 0);
    }
  }, [props.query, step, searching]);
  function clear() {
    setQuery("");
    search.current?.focus();
  }
  return (
    <div className="help">
      <Conditions {...props} />
      <div className="help-layout">
        <div className="help-index">
          <div className="help-search">
            <svg
              width="17"
              height="17"
              viewBox="0 0 24 24"
              aria-hidden="true"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.8"
            >
              <circle cx="10" cy="10" r="7" />
              <path d="m15 15 6 6" />
            </svg>
            <input
              ref={search}
              type="search"
              aria-label="Tìm trong hướng dẫn"
              placeholder="Tìm trong hướng dẫn"
              maxLength={120}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Escape") clear();
              }}
            />
            {query && (
              <button aria-label="Xóa tìm kiếm" onClick={clear}>
                ×
              </button>
            )}
          </div>
          <nav aria-label="Chủ đề Help">
            {topics.map((topic, i) => (
              <a
                key={topic.id}
                href={link(topic.id)}
                aria-current={
                  !searching && topic === active ? "page" : undefined
                }
                onClick={() => setQuery("")}
              >
                <span aria-hidden="true">{String(i + 1).padStart(2, "0")}</span>
                {topic.title}
              </a>
            ))}
          </nav>
          <select
            className="help-picker"
            aria-label="Chọn chủ đề Help"
            value={active.id}
            onChange={(event) => {
              setQuery("");
              location.hash = link(event.target.value);
            }}
          >
            {topics.map((topic, i) => (
              <option key={topic.id} value={topic.id}>
                {i + 1}. {topic.title}
              </option>
            ))}
          </select>
        </div>
        {searching ? (
          <section
            ref={resultsArea}
            className="help-results"
            aria-label="Kết quả tìm kiếm"
          >
            <div role="status">
              <h2>
                {results.length
                  ? results.length + " chủ đề phù hợp"
                  : "Không tìm thấy chủ đề"}
              </h2>
            </div>
            {!results.length && (
              <p>
                Thử “đăng nhập”, “ngân sách” hoặc “PR”. Có thể gõ không dấu.
              </p>
            )}
            {results.map(({ topic, step }) => {
              const section = topic.steps[step - 1];
              return (
                <a
                  key={topic.id}
                  href={link(topic.id, step)}
                  onClick={() => setQuery("")}
                >
                  <strong>
                    {topic.title}
                    {section && " · " + section.title} →
                  </strong>
                  <p>
                    <RichText text={section?.body ?? topic.intro} />
                  </p>
                </a>
              );
            })}
          </section>
        ) : (
          <Guide
            key={active.id + (props.project?.id ?? "")}
            topic={active}
            {...props}
          />
        )}
      </div>
    </div>
  );
}
