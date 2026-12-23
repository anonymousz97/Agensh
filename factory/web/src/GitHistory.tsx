import { useEffect, useState } from "react";
import { DeliverySummary } from "./GitCheckouts";
import { api } from "./api";
import { date, Empty, Panel, short } from "./components";
import { gitLink } from "./PinnedDiff";
import type { Branch, GitData } from "./types";
import type { ViewProps } from "./Views";

type Kind = "branch" | "commit";

function useGitPage(
  project: string,
  initial: GitData,
  kind: Kind,
  filter = "",
) {
  const [selection, set] = useState({ filter, trail: [] as string[] });
  useEffect(() => set({ filter, trail: [] }), [filter]);
  const trail = selection.filter === filter ? selection.trail : [];
  const cursor = trail.at(-1);
  const query = new URLSearchParams();
  if (cursor) query.set(kind + "_cursor", cursor);
  if (filter) query.set("search", filter);
  const url = query.size ? "/projects/" + project + "/git?" + query : "";
  const [loaded, load] = useState<{
    url: string;
    data?: GitData;
    error?: string;
  } | null>(null);
  useEffect(() => {
    if (!url) return;
    let current = true;
    const timer = window.setTimeout(
      () => {
        api<GitData>(url)
          .then((data) => {
            if (data.snapshot !== initial.snapshot)
              throw new Error("Mirror đã thay đổi. Đang chờ cập nhật…");
            if (current) load({ url, data });
          })
          .catch((e) => {
            if (current) load({ url, error: String(e) });
          });
      },
      filter && !cursor ? 200 : 0,
    );
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [url, initial.observed_at, initial.snapshot, filter, cursor]);
  const data = !url ? initial : loaded?.url === url ? loaded.data : null;
  const error = url === loaded?.url ? loaded.error : null;
  const next =
    kind === "branch" ? data?.next_branch_cursor : data?.next_commit_cursor;
  return {
    data,
    error,
    nav: (back: string, forward: string) =>
      trail.length > 0 || next ? (
        <div className="page-navigation">
          <button
            disabled={!trail.length}
            onClick={() => set({ filter, trail: trail.slice(0, -1) })}
          >
            {back}
          </button>
          <span>{trail.length + 1}</span>
          <button
            disabled={!next}
            onClick={() => next && set({ filter, trail: [...trail, next] })}
          >
            {forward}
          </button>
        </div>
      ) : null,
  };
}

function Graph({ data, project }: { data: GitData; project: string }) {
  const pending: string[] = [];
  const positions = new Map<string, { column: number; index: number }>();
  data.commits.forEach((c, index) => {
    let column = pending.indexOf(c.sha);
    if (column < 0) column = pending.push(c.sha) - 1;
    positions.set(c.sha, { column, index });
    pending.splice(column, 1, ...c.parents.filter((p) => !pending.includes(p)));
  });
  const layout = Array.from(positions.values()).every((p) => p.column < 5);
  const x = (n: number) => n * 16 + 6;
  const y = (n: number) => n * 56 + 27;
  return (
    <div
      className={"commits" + (layout ? "" : " list-only")}
      tabIndex={0}
      key={data.commits[0]?.sha}
    >
      {layout && (
        <svg
          className="graph-lines"
          width="84"
          height={data.commits.length * 56}
          aria-hidden="true"
        >
          {data.commits.flatMap((c, i) => {
            const col = positions.get(c.sha)!.column;
            return c.parents.map((sha) => {
              const end = positions.get(sha);
              if (!end) return null;
              const mid = (y(i) + y(end.index)) / 2;
              return (
                <path
                  key={c.sha + sha}
                  d={`M${x(col)} ${y(i)} C${x(col)} ${mid} ${x(end.column)} ${mid} ${x(end.column)} ${y(end.index)}`}
                />
              );
            });
          })}
          {data.commits.map((c, i) => (
            <circle
              key={c.sha}
              cx={x(positions.get(c.sha)!.column)}
              cy={y(i)}
              r={c.parents.length > 1 ? 6 : 4}
            />
          ))}
        </svg>
      )}
      {data.commits.map((c) => (
        <div className="commit" key={c.sha}>
          <strong>
            <a
              title={c.subject}
              href={gitLink(project, c.parents[0] ?? data.base_sha, c.sha)}
            >
              {c.subject || short(c.sha)}
            </a>
          </strong>
          <small>
            <code>{short(c.sha)}</code> · {date(c.timestamp)}
            {c.parents.map((p) => (
              <a
                key={p}
                href={gitLink(project, p, c.sha)}
                aria-label={
                  "So sánh " + short(c.sha) + " với parent " + short(p)
                }
              >
                {" "}
                ↖ {short(p)}
              </a>
            ))}
          </small>
        </div>
      ))}
    </div>
  );
}

export function GitHistory({
  initial,
  open,
  project,
  action,
}: { initial: GitData; open: (id: string) => void } & Pick<
  ViewProps,
  "project" | "action"
>) {
  const [search, find] = useState("");
  const list = useGitPage(project.id, initial, "branch", search.trim());
  const tree = useGitPage(project.id, initial, "commit");
  const [base, setBase] = useState<Branch>({
    name: project.base_branch,
    sha: initial.base_sha,
    ahead: 0,
    behind: 0,
  });
  const [head, setHead] = useState<Branch | null>(null);
  const branches = list.data?.branches ?? [];
  const items = new Map(
    [base, ...(head ? [head] : []), ...branches].map((b) => [b.name, b]),
  );
  const options = Array.from(items.values()).map((b) => (
    <option key={b.name} value={b.name}>
      {b.name} · {short(b.sha)}
    </option>
  ));
  return (
    <>
      <div className="git-layout">
        <Panel title="Branches" note="↑ Đi trước · ↓ Đi sau nhánh gốc">
          <div className="branch-filter">
            <input
              type="search"
              maxLength={200}
              value={search}
              onChange={(e) => find(e.target.value)}
              aria-label="Tìm nhánh"
              placeholder="Tìm nhánh…"
            />
          </div>
          {list.error ? (
            <p className="banner error" role="alert">
              {list.error}
            </p>
          ) : !list.data ? (
            <p role="status">Đang đọc nhánh…</p>
          ) : !branches.length ? (
            <Empty title="Không có nhánh phù hợp" />
          ) : (
            <ul className="branches" tabIndex={0} key={branches[0].name}>
              {branches.map((b) => (
                <li key={b.name}>
                  <div>
                    <span className="branch-symbol">⑂</span>
                    <strong>
                      <a href={gitLink(project.id, base.sha, b.sha)}>
                        {b.name}
                      </a>
                    </strong>
                    <small className="mono">{short(b.sha)}</small>
                    {b.attempt && (
                      <>
                        <button
                          className="text-button"
                          onClick={() => b.attempt && open(b.attempt.id)}
                        >
                          Xem lượt {short(b.attempt.id)}
                        </button>
                        <DeliverySummary item={b.attempt} />
                      </>
                    )}
                  </div>
                  <span>
                    ↑{b.ahead} ↓{b.behind}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {list.nav("Nhánh trước", "Nhánh sau")}
        </Panel>
        <div role="region" aria-label="Lịch sử commit">
          <Panel
            title="Commit tree"
            note="Mở commit để so với parent đầu tiên hoặc chọn SHA của parent khác"
          >
            {tree.error ? (
              <p role="alert" className="banner error">
                {tree.error}
              </p>
            ) : !tree.data ? (
              <p role="status">Đang đọc commit…</p>
            ) : !tree.data.commits.length ? (
              <Empty title="Chưa có commit" />
            ) : (
              <Graph project={project.id} data={tree.data} />
            )}
            {tree.nav("Commit mới hơn", "Commit cũ hơn")}
          </Panel>
        </div>
      </div>
      <Panel
        title="So sánh hai nhánh"
        note="Các nhánh ở trang hiện tại và hai nhánh đã chọn. Diff ghim theo SHA."
      >
        <div className="compare">
          <label>
            Base
            <select
              value={base.name}
              onChange={(e) => setBase(items.get(e.target.value)!)}
            >
              {options}
            </select>
          </label>
          <span>→</span>
          <label>
            Head
            <select
              value={head?.name ?? ""}
              onChange={(e) => setHead(items.get(e.target.value) ?? null)}
            >
              <option value="">Chọn branch…</option>
              {options}
            </select>
          </label>
          <button
            disabled={!head}
            onClick={() => {
              if (head) location.hash = gitLink(project.id, base.sha, head.sha);
            }}
          >
            Xem diff
          </button>
          {project.role !== "viewer" && (
            <button
              disabled={!head}
              onClick={() =>
                head &&
                action(() =>
                  api("/projects/" + project.id + "/conflicts", {
                    base: base.name,
                    head: head.name,
                    expected_base: base.sha,
                    expected_head: head.sha,
                  }),
                )
              }
            >
              Kiểm tra conflict
            </button>
          )}
        </div>
      </Panel>
    </>
  );
}
