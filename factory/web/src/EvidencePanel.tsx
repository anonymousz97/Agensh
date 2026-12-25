import { useEffect, useState } from "react";
import { api } from "./api";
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
      <small>
        {date(item.captured_at)} · {item.size} B · SHA-256 {short(item.digest)}
      </small>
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

export function EvidencePanel({
  project,
  item,
}: {
  project: Project;
  item: Attempt;
}) {
  const path = "/projects/" + project.id + "/attempts/" + item.id + "/evidence";
  const [manifest, setManifest] = useState<Manifest | null>(null);
  const [error, fail] = useState("");
  useEffect(() => {
    let active = true;
    let timer: number;
    async function read() {
      try {
        const data = await api<Manifest>(path);
        if (active) {
          setManifest(data);
          fail("");
        }
      } catch (e) {
        if (active) {
          fail(String(e));
          setManifest(null);
        }
      }
      if (active) timer = window.setTimeout(read, 10000);
    }
    void read();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [path, item.status, item.checks.length, project.role]);
  const allowed = manifest?.can_read === true && project.role === "owner";
  return (
    <section aria-label="Bằng chứng kiểm thử">
      <h3>Bằng chứng kiểm thử</h3>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {!manifest && !error && <small role="status">Đang tải bằng chứng…</small>}
      {manifest?.archive && (
        <p className="muted">
          {manifest.archive.events} sự kiện{" "}
          {item.runtime === "codex" ? "Codex exec" : "ACP"} ·{" "}
          {manifest.archive.closed_at
            ? "Đóng lúc " + date(manifest.archive.closed_at)
            : "Chưa xác nhận kết thúc"}
        </p>
      )}
      {manifest?.checks.length === 0 && (
        <p className="muted">Chưa có kết quả kiểm chứng.</p>
      )}
      {manifest?.checks.map((c) => {
        const name = c.kind + " " + (c.position + 1);
        const cmd = item.checks[c.position]?.command.join(" ");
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
            <Excerpt
              item={c}
              canRead={allowed}
              base={path}
              label={"log " + name}
            />
          </div>
        );
      })}
      {manifest?.agent && (
        <div className="check">
          <strong>Agent tự báo cáo · Chưa xác minh</strong>
          <Excerpt
            key={manifest.agent.id}
            item={manifest.agent}
            canRead={allowed}
            base={path}
            label="báo cáo agent"
          />
        </div>
      )}
      {allowed && (
        <small>
          Nội dung được lọc và giới hạn 4.000 ký tự cuối. Nhật ký gốc chỉ lưu
          trên máy runner.
        </small>
      )}
    </section>
  );
}
