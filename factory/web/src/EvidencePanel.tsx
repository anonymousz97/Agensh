import { useState } from "react";
import { api } from "./api";
import { useObserved } from "./useObserved";
import { SessionTrace } from "./SessionTrace";
import { date, short } from "./components";
import type { Attempt, Project } from "./types";

type Artifact = {
  id: string | null;
  state: "expired" | "missing" | "corrupt" | "available";
  size: number | null;
  digest: string | null;
  captured_at: number | null;
  trust: "agent" | "runner" | "stale";
};
type Check = Artifact & {
  kind: "base" | "head";
  position: number;
  head_sha: string | null;
  source: string;
  exit_code: number;
};
type Manifest = {
  attempt_id: string;
  head_sha: string | null;
  can_read: boolean;
  checks: Check[];
  agent: Artifact | null;
  archive: { events: number; closed_at: number | null } | null;
};
const unavailable = {
  missing: "Chưa có trích đoạn",
  expired: "Đã hết hạn lưu",
  corrupt: "Dữ liệu không khớp checksum",
};

function Excerpt({
  base,
  item,
  canRead,
  label,
}: {
  base: string;
  item: Artifact;
  canRead: boolean;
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
            if (result.digest !== item.digest)
              throw new Error("Bằng chứng đã đổi. Vui lòng mở lại.");
            show(result.text);
          } catch (e) {
            fail(String(e));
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
      {log !== null && <pre tabIndex={0}>{log || "(không có output)"}</pre>}
    </>
  );
}

export function useEvidence(
  project: Project,
  item: Attempt | null,
  observed: number,
) {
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
  return {
    manifest,
    path,
    observed,
    allowed: manifest?.can_read === true && project.role === "owner",
    stalePositions,
    error:
      error ||
      (data && !manifest ? "Bằng chứng chưa khớp với lượt hiện tại." : ""),
  };
}

export type Evidence = ReturnType<typeof useEvidence>;

export function AgentReport({ manifest, allowed, path }: Evidence) {
  const report = manifest?.agent;
  if (!allowed || report?.state !== "available") return null;
  return (
    <div className="agent-report">
      <small>Agent tự báo cáo · Chưa xác minh</small>
      <Excerpt
        key={report.id + ":" + report.digest}
        item={report}
        canRead={allowed}
        base={path}
        label="báo cáo agent"
      />
    </div>
  );
}

export function EvidencePanel({
  project,
  item,
  evidence: { manifest, error, path, observed, allowed },
}: {
  project: Project;
  item: Attempt;
  evidence: Evidence;
}) {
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
      {item.error && (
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
          {item.runtime === "codex" ? "Codex exec" : "ACP"} ·{" "}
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
              base={path}
              label="báo cáo agent"
            />
          </div>
        )}
      {manifest?.checks.map((c) => {
        const name = c.kind + " " + (c.position + 1);
        return (
          <div
            className="check log-row"
            key={name + ":" + c.id + ":" + c.digest}
          >
            <strong>
              {name} · {short(c.head_sha)}
            </strong>
            <Excerpt
              item={c}
              canRead={allowed}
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
      {(item.runtime === "agensh" || item.runtime === "codex") &&
        item.generation &&
        path && (
          <SessionTrace
            key={item.generation}
            observed={observed}
            project={project.id}
            attempt={item.id}
            direct={item.runtime === "codex"}
          />
        )}
    </section>
  );
}
