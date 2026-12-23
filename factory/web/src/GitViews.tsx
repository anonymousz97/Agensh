import { useState } from "react";
import { api } from "./api";
import { Badge, date, Empty, Panel, short } from "./components";
import type { ViewProps } from "./Views";
import { PinnedDiff } from "./PinnedDiff";
import { SourceSync } from "./SourceSync";

export function GitView({ project, data, action, inspect, run }: ViewProps) {
  const [base, setBase] = useState(project.base_branch);
  const [head, setHead] = useState("");
  const [patch, setPatch] = useState("");
  const g = data.git;
  if (!g)
    return (
      <Empty title="Git chưa khả dụng">Kiểm tra mirror và kết nối API.</Empty>
    );
  const active: string[] = [];
  const positions = new Map<string, number>();
  g.commits.forEach((c) => {
    let lane = active.indexOf(c.sha);
    if (lane < 0) {
      lane = active.length;
      active.push(c.sha);
    }
    positions.set(c.sha, lane);
    active.splice(lane, 1, ...c.parents.filter((p) => !active.includes(p)));
  });
  return (
    <>
      <div className="git-summary">
        <span className="mono">BASE / {project.base_branch}</span>
        <strong>{short(g.base_sha)}</strong>
        <span>
          Mirror riêng · {g.branches.length} branches · {date(g.observed_at)}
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
      <div className="git-layout">
        <Panel title="Branches" note="Ahead / behind so với base">
          <ul className="branches">
            {g.branches.map((b) => (
              <li key={b.name}>
                <div>
                  <span className="branch-symbol">⑂</span>
                  <strong>{b.name}</strong>
                  <small className="mono">{short(b.sha)}</small>
                </div>
                <span>
                  ↑{b.ahead} ↓{b.behind}
                </span>
              </li>
            ))}
          </ul>
        </Panel>
        <Panel
          title="Commit tree"
          note="Tối đa 80 commits, cạnh nối theo parent SHA"
        >
          <div className="commits">
            <svg
              className="graph-lines"
              width="100"
              height={g.commits.length * 56}
              aria-hidden="true"
            >
              {g.commits.flatMap((c, i) =>
                c.parents.map((p) => {
                  const target = g.commits.findIndex((x) => x.sha === p);
                  if (target < 0) return null;
                  return (
                    <path
                      key={c.sha + p}
                      d={`M ${(positions.get(c.sha) ?? 0) * 18 + 12} ${i * 56 + 26} C ${(positions.get(c.sha) ?? 0) * 18 + 12} ${(i + 1) * 56 + 26}, ${(positions.get(p) ?? 0) * 18 + 12} ${(target - 1) * 56 + 26}, ${(positions.get(p) ?? 0) * 18 + 12} ${target * 56 + 26}`}
                    />
                  );
                }),
              )}
              {g.commits.map((c, i) => (
                <circle
                  key={c.sha}
                  cx={(positions.get(c.sha) ?? 0) * 18 + 12}
                  cy={i * 56 + 26}
                  r="4"
                />
              ))}
            </svg>
            {g.commits.map((c) => (
              <div className="commit" key={c.sha}>
                <strong>{c.subject}</strong>
                <small>
                  <code>{short(c.sha)}</code> · {date(c.timestamp)} ·{" "}
                  {c.parents.length} parent(s)
                </small>
              </div>
            ))}
          </div>
        </Panel>
      </div>
      <Panel
        title="So sánh revision"
        note="Diff và merge check chỉ chạy trên mirror riêng"
      >
        <div className="compare">
          <label>
            Base
            <select value={base} onChange={(e) => setBase(e.target.value)}>
              {g.branches.map((b) => (
                <option key={b.name}>{b.name}</option>
              ))}
            </select>
          </label>
          <span>→</span>
          <label>
            Head
            <select value={head} onChange={(e) => setHead(e.target.value)}>
              <option value="">Chọn branch…</option>
              {g.branches.map((b) => (
                <option key={b.name}>{b.name}</option>
              ))}
            </select>
          </label>
          <button
            disabled={!head}
            onClick={() =>
              action(async () => {
                const d = await api<{ patch: string }>(
                  `/projects/${project.id}/diff?base=${encodeURIComponent(base)}&head=${encodeURIComponent(head)}`,
                );
                setPatch(d.patch || "(Không có thay đổi)");
              })
            }
          >
            Xem diff
          </button>
          {project.role !== "viewer" && (
            <button
              disabled={!head}
              onClick={() =>
                action(() =>
                  api(`/projects/${project.id}/conflicts`, { base, head }),
                )
              }
            >
              Kiểm tra conflict
            </button>
          )}
        </div>
        {patch && (
          <pre className="diff" tabIndex={0}>
            {patch}
          </pre>
        )}
      </Panel>
      <details className="worktrees">
        <summary>Worktree inventory của mirror</summary>
        <pre tabIndex={0}>{g.worktrees}</pre>
        <p>
          Workspace của attempts được liệt kê trong tab Sessions; branch không
          đồng nghĩa linked worktree.
        </p>
      </details>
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
