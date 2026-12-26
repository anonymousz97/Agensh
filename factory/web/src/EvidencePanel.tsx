import { useRef, useState } from "react";
import { api, ApiError } from "./api";
import { useObserved } from "./useObserved";
import { runtimeName } from "./agents";
import { SessionTrace } from "./SessionTrace";
import { TaskLogs } from "./TaskLogs";
import { date, short } from "./components";
import type { Attempt, Project } from "./types";
import { unavailable, type Artifact, type Manifest } from "./evidence";

function TesterReport({ text }: { text: string }) {
  // The server decision and trusted checks remain separate from this public statement.
  const raw = text.trim().replace(/^```(?:json)?\s*([\s\S]*?)\s*```$/i, "$1");
  try {
    const value = JSON.parse(raw);
    if (
      (value?.verdict === "pass" || value?.verdict === "fail") &&
      typeof value.summary === "string" &&
      Array.isArray(value.evidence) &&
      value.evidence.length > 0 &&
      value.evidence.every((entry: unknown) => typeof entry === "string")
    ) {
      return (
        <section className="tester-report" aria-label="Nhận xét của Tester">
          <strong>{value.summary}</strong>
          <ul>
            {value.evidence.map((entry: string, i: number) => (
              <li key={i}>{entry}</li>
            ))}
          </ul>
          <details>
            <summary>Bản gốc của báo cáo</summary>
            <pre tabIndex={0}>{text}</pre>
          </details>
        </section>
      );
    }
  } catch {
    // Legacy and incomplete reports are still readable as filtered plain text.
  }
  return <pre tabIndex={0}>{text}</pre>;
}

function Excerpt({
  base,
  item,
  canRead,
  deny,
  label,
  tester,
}: {
  tester?: boolean;
  base: string;
  item: Artifact;
  canRead: boolean;
  deny: (value: boolean) => void;
  label: string;
}) {
  const [log, show] = useState<string | null>(null);
  const [error, fail] = useState("");
  const [pending, setPending] = useState(false);
  if (item.state !== "available")
    return <p className="muted">{unavailable[item.state]}</p>;
  if (!canRead) return <p>Chỉ chủ dự án có thể xem nội dung.</p>;
  return (
    <>
      {(item.trust !== "agent" || log !== null) && (
        <small>
          {date(item.captured_at)} · {item.size} B · SHA-256{" "}
          {short(item.digest)}
        </small>
      )}
      <button
        className="text-button"
        disabled={pending}
        onClick={async () => {
          if (log !== null) {
            show(null);
            return;
          }
          setPending(true);
          fail("");
          try {
            const result = await api<{ text: string; digest: string }>(
              base + "/" + item.id,
            );
            if (result.digest !== item.digest) {
              fail("Bằng chứng đã đổi. Vui lòng mở lại.");
              return;
            }
            show(result.text);
          } catch (e) {
            if (e instanceof ApiError && [401, 403].includes(e.status))
              deny(true);
            else fail("Không đọc được trích đoạn. Hãy mở lại để kiểm tra.");
          } finally {
            setPending(false);
          }
        }}
      >
        {pending ? "Đang đọc…" : (log === null ? "Mở " : "Đóng ") + label}
      </button>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {log !== null &&
        (tester ? (
          <TesterReport text={log} />
        ) : (
          <pre tabIndex={0}>{log || "(không có output)"}</pre>
        ))}
    </>
  );
}

export function useEvidence(
  project: Project,
  item: Attempt | null,
  observed: number,
) {
  const [denied, deny] = useState(false);
  const path = item
    ? `/projects/${project.id}/attempts/${item.id}/evidence`
    : "";
  const { data, error } = useObserved<Manifest>(path, observed);
  const manifest =
    data && data.attempt_id === item?.id && data.head_sha === item.head_sha
      ? data
      : undefined;
  const stalePositions = new Set(
    manifest?.checks
      .filter((c) => c.kind === "head" && c.trust === "stale")
      .map((c) => c.position),
  );
  // A newly delivered head can arrive before the next evidence snapshot.
  // Keep the independent log viewer mounted across that transition.
  const allowLogs =
    !denied &&
    project.role === "owner" &&
    data?.can_read === true &&
    data.attempt_id === item?.id;
  return {
    manifest,
    path,
    observed,
    denied,
    deny,
    allowLogs,
    allowed: allowLogs && !!manifest,
    stalePositions,
    error:
      error ||
      (data && !manifest ? "Bằng chứng chưa khớp với lượt hiện tại." : ""),
  };
}

export type Evidence = ReturnType<typeof useEvidence>;

export function AgentReport({
  manifest,
  allowed,
  path,
  deny,
  tester,
}: Evidence & { tester: boolean }) {
  const report = manifest?.agent;
  if (!allowed || report?.state !== "available") return null;
  return (
    <div className="agent-report">
      <small>
        {tester
          ? "Nhận xét của Tester · Đối chiếu với kết quả CI"
          : "Agent tự báo cáo · Chưa xác minh"}
      </small>
      <Excerpt
        key={report.id + ":" + report.digest}
        item={report}
        canRead={allowed}
        deny={deny}
        base={path}
        tester={tester}
        label={tester ? "báo cáo Tester" : "báo cáo agent"}
      />
    </div>
  );
}

export function EvidencePanel({
  project,
  item,
  showAttemptError = true,
  evidence: {
    manifest,
    error,
    path,
    observed,
    allowed,
    allowLogs,
    denied,
    deny,
  },
}: {
  project: Project;
  item: Attempt;
  evidence: Evidence;
  showAttemptError?: boolean;
}) {
  const [expanded, expand] = useState<"logs" | "activity" | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  return (
    <section aria-label="Bằng chứng kiểm thử" id="attempt-tests" tabIndex={-1}>
      <h3>Bằng chứng kiểm thử</h3>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {!manifest && !error && <small role="status">Đang tải bằng chứng…</small>}
      {manifest?.checks.length === 0 && (
        <p className="muted">Chưa có kết quả kiểm chứng.</p>
      )}
      {manifest?.checks.map((c) => {
        const name = c.kind + " " + (c.position + 1);
        const cmd =
          c.kind === "head" && item.checks[c.position]?.command?.join(" ");
        return (
          <div className="check" key={c.id ?? name}>
            <strong
              className={
                c.trust === "stale"
                  ? "warning"
                  : c.exit_code === 0
                    ? "success"
                    : "error"
              }
            >
              {c.trust === "stale"
                ? "LỆCH SHA"
                : c.exit_code === 0
                  ? "PASS"
                  : "FAIL"}{" "}
              · {name} · {c.source}
            </strong>
            <small className="mono">
              SHA {short(c.head_sha)} · Exit {c.exit_code} {cmd && "· " + cmd}
            </small>
          </div>
        );
      })}
      <h3 id="attempt-logs" tabIndex={-1}>
        Logs
      </h3>
      {allowLogs && (
        <div
          className="inline-logs"
          onClickCapture={(event) => {
            // Keep Escape scoped to this viewer after a pointer click in WebKit.
            if (event.target instanceof Element)
              event.target.closest("button")?.focus({ preventScroll: true });
          }}
          onKeyDown={(event) => {
            if (expanded && event.key === "Escape") {
              event.preventDefault();
              expand(null);
              trigger.current?.focus();
            }
          }}
        >
          <div className="log-tools">
            {(["logs", "activity"] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                hidden={!!expanded && expanded !== mode}
                aria-expanded={expanded === mode}
                onClick={(event) => {
                  trigger.current = event.currentTarget;
                  expand(expanded ? null : mode);
                }}
              >
                {expanded === mode
                  ? "Thu gọn nhật ký công việc"
                  : mode === "logs"
                    ? "Xem nhật ký công việc"
                    : "Xem hoạt động"}
              </button>
            ))}
          </div>
          {expanded && (
            <TaskLogs
              project={project}
              item={item}
              initialActivity={expanded === "activity"}
              onDenied={() => deny(true)}
            />
          )}
        </div>
      )}
      {denied && (
        <p role="alert" className="error">
          Không còn quyền đọc nhật ký.
        </p>
      )}
      {showAttemptError && item.error && (
        <p role="alert" className="error">
          {item.error}
        </p>
      )}
      {item.telemetry_error && (
        <p className="warning">Thiếu dữ liệu đo · {item.telemetry_error}</p>
      )}
      {error && <p className="warning">Chưa tải được danh sách log.</p>}
      {!manifest && !error && <small>Đang tải danh sách log…</small>}
      {manifest && !manifest.agent && !manifest.checks.length && (
        <p className="muted">Chưa có log kiểm thử.</p>
      )}
      {manifest?.archive && (
        <p className="muted">
          {manifest.archive.events} sự kiện{" "}
          {item.runtime === "agensh" ? "ACP" : runtimeName(item.runtime)} ·{" "}
          {manifest.archive.closed_at
            ? "Đóng lúc " + date(manifest.archive.closed_at)
            : "Chưa xác nhận kết thúc"}
        </p>
      )}
      {manifest?.agent &&
        (!allowed || manifest.agent.state !== "available") && (
          <div className="check">
            <strong>Báo cáo agent</strong>
            <Excerpt
              item={manifest.agent}
              canRead={allowed}
              deny={deny}
              base={path}
              tester={item.flow?.kind === "qa"}
              label={
                item.flow?.kind === "qa" ? "báo cáo Tester" : "báo cáo agent"
              }
            />
          </div>
        )}
      {manifest?.checks.map((c) => {
        const name = c.kind + " " + (c.position + 1);
        return (
          <div
            className="check log-row"
            key={name + ":" + c.id + ":" + c.digest + ":" + allowed}
          >
            <strong>
              {name} · {short(c.head_sha)}
            </strong>
            <Excerpt
              item={c}
              canRead={allowed}
              deny={deny}
              base={path}
              label={"log " + name}
            />
          </div>
        );
      })}
      {allowed && (
        <small>
          Nội dung được lọc và giới hạn 4.000 ký tự cuối. Nhật ký gốc chỉ lưu
          trên máy runner.
        </small>
      )}
      {["agensh", "codex", "antigravity"].includes(item.runtime) &&
        item.generation &&
        path && (
          <SessionTrace
            key={item.generation}
            observed={observed}
            project={project.id}
            attempt={item.id}
            runtime={item.runtime}
          />
        )}
    </section>
  );
}
