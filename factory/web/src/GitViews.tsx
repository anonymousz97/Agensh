import { useState } from "react";
import { api } from "./api";
import { Badge, date, Empty, Panel, short } from "./components";
import type { ViewProps } from "./Views";
import type { Attempt } from "./types";
import { GitCheckouts } from "./GitCheckouts";
import { GitHistory } from "./GitHistory";
import { PinnedDiff } from "./PinnedDiff";
import { SourceSync } from "./SourceSync";

export function GitView({ project, data, action, inspect, run }: ViewProps) {
  const open = (id: string) =>
    action(async () =>
      inspect(
        await api<Attempt>("/projects/" + project.id + "/attempts/" + id),
      ),
    );
  const g = data.git;
  if (!g)
    return (
      <Empty title="Git chưa khả dụng">Kiểm tra mirror và kết nối API.</Empty>
    );
  return (
    <>
      <div className="git-summary">
        <span className="mono">BASE / {project.base_branch}</span>
        <strong>{short(g.base_sha)}</strong>
        <span>
          Mirror riêng · {g.branch_count} branches · {date(g.observed_at)}
        </span>
      </div>
      <PinnedDiff project={project.id} />
      <SourceSync
        run={run}
        project={project}
        action={action}
        inspect={inspect}
        observedAt={g.observed_at}
      />
      <GitHistory
        key={g.snapshot}
        initial={g}
        open={open}
        project={project}
        action={action}
      />
      <GitCheckouts project={project.id} run={run?.id} open={open} git={g} />
    </>
  );
}

export function ConflictsView({ project, data, action }: ViewProps) {
  const branches = data.git?.branches ?? [];
  const [base, setBase] = useState(project.base_branch);
  const [head, setHead] = useState("");
  return (
    <>
      {project.role !== "viewer" && (
        <Panel
          title="Kiểm tra tích hợp"
          note="Merge-tree trên hai commit cụ thể; không thay đổi checkout nguồn"
        >
          <form
            className="compare"
            onSubmit={(e) => {
              e.preventDefault();
              action(() =>
                api(`/projects/${project.id}/conflicts`, { base, head }),
              );
            }}
          >
            <label>
              Base
              <select value={base} onChange={(e) => setBase(e.target.value)}>
                {branches.map((b) => (
                  <option key={b.name}>{b.name}</option>
                ))}
              </select>
            </label>
            <span>→</span>
            <label>
              Head
              <select
                required
                value={head}
                onChange={(e) => setHead(e.target.value)}
              >
                <option value="">Chọn branch…</option>
                {branches.map((b) => (
                  <option key={b.name}>{b.name}</option>
                ))}
              </select>
            </label>
            <button className="primary" disabled={!head}>
              Kiểm tra hai revision
            </button>
          </form>
        </Panel>
      )}
      <Panel
        title="Conflict queue"
        note="Kết quả cũ được đánh dấu stale khi branch đổi"
      >
        {!data.conflicts.length ? (
          <Empty title="Chưa có merge check">
            Chọn hai branch để kiểm tra. Chưa kiểm tra không có nghĩa không có
            conflict.
          </Empty>
        ) : (
          <div className="conflict-list">
            {data.conflicts.map((c) => (
              <article key={c.id}>
                <div className="conflict-top">
                  <Badge status={c.status} />
                  {c.stale && (
                    <span className="warning">STALE · cần kiểm tra lại</span>
                  )}
                  <time>{date(c.checked_at)}</time>
                </div>
                <h3>
                  {c.base_ref} ← {c.head_ref}
                </h3>
                <p className="mono">
                  {short(c.base_sha)} / {short(c.head_sha)} · owner:{" "}
                  {c.owner ?? "chưa gán"}
                </p>
                {c.files.length > 0 && (
                  <ul>
                    {c.files.map((f) => (
                      <li key={f}>
                        <code>{f}</code>
                      </li>
                    ))}
                  </ul>
                )}
                {c.error && <p className="error">{c.error}</p>}
                {project.role !== "viewer" && (
                  <button
                    onClick={() =>
                      action(() =>
                        api(`/projects/${project.id}/conflicts`, {
                          base: c.base_ref,
                          head: c.head_ref,
                        }),
                      )
                    }
                  >
                    Kiểm tra lại
                  </button>
                )}
              </article>
            ))}
          </div>
        )}
      </Panel>
    </>
  );
}
