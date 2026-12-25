import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { unavailable, type Artifact, type Check } from "./evidence";
import { Badge, date, short } from "./components";
import { useFollow, useLogRead, type LogAttempt } from "./useTaskLogs";

type CheckText = {
  task_id: string;
  attempt_id: string;
  artifact_id: string;
  scope: "filtered" | "excerpt";
  text: string;
};
type Report = Artifact & { text: string };

export function ReadError({
  label,
  read,
}: {
  label: string;
  read: { error: string; retry: () => void };
}) {
  if (!read.error) return null;
  return (
    <div role="alert" className="error">
      {label} · {read.error}{" "}
      <button type="button" onClick={read.retry}>
        Thử lại
      </button>
    </div>
  );
}

// Keep a single mark even for a megabyte of repetitive output.
function SearchableText({ text, query }: { text: string; query: string }) {
  const box = useRef<HTMLPreElement>(null);
  const [index, select] = useState(0);
  const matches = useMemo(() => {
    const hits: number[] = [];
    if (query) {
      const content = text.toLowerCase();
      let pos = content.indexOf(query);
      while (pos !== -1) {
        hits.push(pos);
        pos = content.indexOf(query, pos + query.length);
      }
    }
    return hits;
  }, [text, query]);
  const at = matches[index];
  useLayoutEffect(() => {
    const area = box.current;
    const mark = area?.querySelector("mark");
    if (area && mark) {
      area.scrollTop = mark.offsetTop - area.clientHeight / 3;
      if (index > 0) mark.scrollIntoView({ block: "nearest" });
    }
  }, [at, index]);
  return (
    <>
      {query && (
        <div className="log-tools">
          <small role="status">
            {matches.length
              ? index + 1 + " / " + matches.length + " kết quả"
              : "Không khớp nội dung"}
          </small>
          {matches.length > 1 && (
            <>
              <button
                type="button"
                aria-label="Kết quả trước"
                onClick={() =>
                  select((index + matches.length - 1) % matches.length)
                }
              >
                ↑
              </button>
              <button
                type="button"
                aria-label="Kết quả tiếp theo"
                onClick={() => select((index + 1) % matches.length)}
              >
                ↓
              </button>
            </>
          )}
        </div>
      )}
      {(!query || matches.length > 0) && (
        <pre ref={box} tabIndex={0}>
          {at === undefined ? (
            text || "(không có nội dung)"
          ) : (
            <>
              {text.slice(0, at)}
              <mark>{text.slice(at, at + query.length)}</mark>
              {text.slice(at + query.length)}
            </>
          )}
        </pre>
      )}
    </>
  );
}

export function TaskLogText({
  project,
  task,
  attempt,
  artifact,
  query,
  deny,
}: {
  project: string;
  task: string;
  attempt: string;
  artifact: Artifact;
  query: string;
  deny: () => void;
}) {
  const report = artifact.trust === "agent";
  const path =
    "/projects/" +
    project +
    (report
      ? "/attempts/" + attempt + "/evidence/"
      : "/tasks/" + task + "/logs/" + attempt + "/checks/") +
    artifact.id;
  const read = useLogRead<CheckText | Report>(path, {
    deny,
    valid: (result) =>
      typeof result.text === "string" &&
      (report
        ? "digest" in result &&
          result.digest === artifact.digest &&
          result.id === artifact.id &&
          result.state === "available"
        : "artifact_id" in result &&
          result.artifact_id === artifact.id &&
          result.task_id === task &&
          result.attempt_id === attempt &&
          ["excerpt", "filtered"].includes(result.scope)),
  });
  const content = read.data;
  if (read.error) return <ReadError label="Nội dung" read={read} />;
  if (!content) return <small role="status">Đang đọc…</small>;
  return (
    <>
      <small>
        {"scope" in content && content.scope === "filtered"
          ? "Nội dung mở rộng đã lọc · Chỉ trích đoạn đã lưu là bằng chứng."
          : "Trích đoạn đã lọc · Tối đa 4.000 ký tự cuối."}
      </small>
      <SearchableText key={query} text={content.text} query={query} />
    </>
  );
}

type Scope = {
  project: string;
  task: string;
  attempt: string;
  deny: () => void;
};

export function ArtifactRows({
  artifacts,
  scope,
  query = "",
}: {
  artifacts: (Artifact | Check)[];
  scope: Scope;
  query?: string;
}) {
  return artifacts.map((artifact) => (
    <ArtifactRow
      key={[
        artifact.id,
        artifact.digest,
        "kind" in artifact ? artifact.kind + artifact.position : "agent",
      ].join(":")}
      artifact={artifact}
      scope={scope}
      query={query}
    />
  ));
}

function ArtifactRow({
  artifact,
  query,
  scope,
}: {
  artifact: Artifact | Check;
  query: string;
  scope: Scope;
}) {
  const [open, toggle] = useState(false);
  const check = "kind" in artifact ? artifact : null;
  const name = check
    ? "log kiểm thử " + check.kind + " " + (check.position + 1)
    : "báo cáo agent";
  const available = artifact.state === "available" && !!artifact.id;
  return (
    <div className="log-artifact">
      <div className="log-tools">
        {available ? (
          <button
            type="button"
            aria-expanded={open}
            onClick={() => toggle(!open)}
          >
            {open ? "Ẩn " : "Xem "}
            {name}
          </button>
        ) : (
          <strong>
            {name} ·{" "}
            {artifact.state === "available"
              ? unavailable.missing
              : unavailable[artifact.state]}
          </strong>
        )}
        {check ? (
          <strong
            className={
              check.trust === "stale"
                ? "warning"
                : check.exit_code === 0
                  ? "success"
                  : "error"
            }
          >
            {check.trust === "stale"
              ? "Lệch SHA"
              : check.exit_code === 0
                ? "Đạt"
                : check.exit_code == null
                  ? "Chưa rõ"
                  : "Lỗi"}{" "}
            · Exit {check.exit_code ?? "—"} · {short(check.head_sha)}
          </strong>
        ) : (
          <span className="warning">Agent tự báo cáo · Chưa xác minh</span>
        )}
        {artifact.captured_at != null && (
          <small>{date(artifact.captured_at)}</small>
        )}
      </div>
      {available && open && (
        <TaskLogText {...scope} artifact={artifact} query={query} />
      )}
    </div>
  );
}

export function LogToolbar({
  current,
  read,
  refresh,
  disabled,
}: {
  current: LogAttempt;
  read: {
    pending: boolean;
    data?: { status: string; observed_at: number };
    load: () => void;
  };
  refresh: () => void;
  disabled?: boolean;
}) {
  const { data, pending, load } = read;
  const status = data?.status ?? current.status;
  const running = isFollowing(status);
  const { paused, toggle } = useFollow(running, pending, load);
  return (
    <div className="log-tools">
      <strong className="mono">{short(current.id)}</strong>
      <Badge status={status} />
      <small className="log-observed">
        {data ? "Cập nhật · " + date(data.observed_at) : "Chưa cập nhật"}
      </small>
      {running && (
        <button type="button" onClick={toggle}>
          {paused ? "Tiếp tục theo dõi" : "Tạm dừng theo dõi"}
        </button>
      )}
      <button
        type="button"
        disabled={pending || disabled}
        onClick={() => {
          load();
          refresh();
        }}
      >
        Làm mới
      </button>
    </div>
  );
}

export function isFollowing(status: string) {
  return ["running", "queued", "accepting", "checking"].includes(status);
}
