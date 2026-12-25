import { useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Artifact } from "./evidence";
import { useLogRead } from "./useTaskLogs";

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
