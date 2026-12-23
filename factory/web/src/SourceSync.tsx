import { useEffect, useState } from "react";
import { api } from "./api";
import { Badge, date, short } from "./components";
import type { Attempt, Project } from "./types";
import type { ViewProps } from "./Views";

type Preview = {
  integrated: boolean;
  source_sha: string;
  base_sha: string;
  observed_at: number;
  latest: Attempt | null;
};

export function SourceSync({
  project,
  run,
  action,
  inspect,
  observedAt,
}: {
  project: Project;
  run: ViewProps["run"];
  action: ViewProps["action"];
  inspect: ViewProps["inspect"];
  observedAt: number;
}) {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  useEffect(() => {
    let current = true;
    api<Preview>("/projects/" + project.id + "/source")
      .then((value) => {
        if (current) {
          setPreview(value);
          setError("");
        }
      })
      .catch((reason) => {
        if (current) setError(String(reason));
      });
    return () => {
      current = false;
    };
  }, [project.id, observedAt]);
  const latest = preview?.latest;
  const pending =
    latest &&
    ["queued", "running", "review", "unknown", "accepting"].includes(
      latest.status,
    );
  return (
    <section className="source-sync panel" aria-label="Đồng bộ nguồn">
      <div className="panel-header">
        <div>
          <h2>Đồng bộ nguồn</h2>
          <p>
            Nhánh {project.base_branch} · Chỉ nhập commit đã lưu. Duyệt sau khi
            kiểm tra.
          </p>
        </div>
        {preview &&
          (preview.integrated ? (
            <Badge status="synced" />
          ) : project.require_pr && !run ? (
            <span>Chọn run Gitea để đồng bộ.</span>
          ) : project.role === "viewer" ? (
            <span>Có cập nhật nguồn</span>
          ) : (
            <button
              className="primary"
              disabled={
                submitting ||
                !!pending ||
                !!error ||
                !project.check_count ||
                (!!run &&
                  ["blocked", "stopping", "stopped", "failed"].includes(
                    run.state,
                  ))
              }
              onClick={() => {
                action(async () => {
                  setSubmitting(true);
                  try {
                    const row = await api<Attempt>(
                      "/projects/" + project.id + "/sync",
                      {
                        run_id: run?.id ?? null,
                        base_sha: preview.base_sha,
                        source_sha: preview.source_sha,
                        idempotency_key: crypto.randomUUID(),
                      },
                    );
                    setPreview({ ...preview, latest: row });
                  } finally {
                    setSubmitting(false);
                  }
                });
              }}
            >
              {submitting ? "Đang gửi…" : "Đồng bộ và kiểm tra"}
            </button>
          ))}
      </div>
      {error && (
        <p className="banner error" role="alert">
          {error}
        </p>
      )}
      {preview ? (
        <div className="source-info">
          <span>
            Nguồn{" "}
            <code title={preview.source_sha}>{short(preview.source_sha)}</code>{" "}
            → mirror{" "}
            <code title={preview.base_sha}>{short(preview.base_sha)}</code>
          </span>
          <time>{date(preview.observed_at)}</time>
          {run && (
            <span>
              {run.delivery === "gitea" ? "PR Gitea" : "Mirror"} · {run.name}
            </span>
          )}
          {!project.check_count && <span>Cần cấu hình lệnh kiểm tra</span>}
          {latest && (
            <>
              <Badge status={latest.status} />
              <button onClick={() => inspect(latest)}>Xem lượt đồng bộ</button>
            </>
          )}
        </div>
      ) : (
        !error && <p role="status">Đang đọc nhánh nguồn…</p>
      )}
    </section>
  );
}
