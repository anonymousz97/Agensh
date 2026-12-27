import { useObserved } from "./useObserved";
import { useState, useRef } from "react";
import { api } from "./api";
import {
  date,
  Badge,
  Panel,
  Empty,
  Metric,
  short,
  labels,
  focusAttemptTrigger,
} from "./components";
import { gitLink } from "./PinnedDiff";
import { PagedList } from "./PagedList";
import type { ViewProps } from "./Views";
import type { Conflict, ConflictSummary } from "./types";

const outcomes: Record<string, string> = {
  open: "Cần xử lý",
  resolved: "Đã xử lý",
  confirmed: "Conflict xác nhận",
  overlap: "Trùng file",
  clean: "Merge sạch",
  stale: "Đổi nhánh khi chạy",
  git_error: "Lỗi Git",
  queued: "Trong hàng đợi",
  running: "Đang chạy",
};

type Actions = Pick<ViewProps, "project" | "action"> & {
  info: ConflictSummary;
  root: string;
  queued: (job: Conflict) => void;
};

function CheckRequest({ project, action, root, info, queued }: Actions) {
  const [search, find] = useState("");
  const [base, choose] = useState({
    name: project.base_branch,
    sha: info.base_sha,
  });
  const [head, select] = useState({ name: "", sha: "" });
  const query = search.trim();
  const pending = useRef("");
  const { data, error } = useObserved<ConflictSummary>(
    query ? root + "/summary?search=" + encodeURIComponent(query) : "",
    info.observed_at,
    200,
  );
  const snapshot = query ? data : info;
  const refs = new Map(Object.entries(snapshot?.refs ?? {}));
  if (base.sha && !refs.has(base.name)) refs.set(base.name, base.sha);
  if (head.name && !refs.has(head.name)) refs.set(head.name, head.sha);
  const drift =
    base.sha !== refs.get(base.name) ||
    (head.name && head.sha !== refs.get(head.name));
  const options = Array.from(refs.entries()).map(([name, sha]) => (
    <option key={name} value={name}>
      {name} · {short(sha)}
    </option>
  ));
  return (
    <Panel
      title="Kiểm tra tích hợp"
      note="Kiểm tra hai commit trong kho tạm của runner. Không thay đổi checkout."
    >
      <form
        className="compare"
        onSubmit={(event) => {
          event.preventDefault();
          action(async () => {
            pending.current ||= crypto.randomUUID();
            const job = await api<Conflict>(root, {
              base: base.name,
              head: head.name,
              expected_base: base.sha,
              expected_head: head.sha,
              idempotency_key: pending.current,
            });
            pending.current = "";
            queued(job);
          });
        }}
      >
        <label>
          Tìm nhánh
          <input
            aria-label="Tìm nhánh để kiểm tra"
            placeholder="Tên nhánh"
            maxLength={200}
            value={search}
            onChange={(e) => find(e.target.value)}
          />
        </label>
        <label>
          Base
          <select
            value={base.name}
            onChange={(e) => {
              pending.current = "";
              choose({ name: e.target.value, sha: refs.get(e.target.value)! });
            }}
          >
            {options}
          </select>
        </label>
        <span>→</span>
        <label>
          Head
          <select
            required
            value={head.name}
            onChange={(e) => {
              pending.current = "";
              select({
                name: e.target.value,
                sha: refs.get(e.target.value) ?? "",
              });
            }}
          >
            <option value="">Chọn branch…</option>
            {options}
          </select>
        </label>
        <button
          className="primary"
          disabled={
            !head.sha || !base.sha || !!drift || !snapshot?.refs || !!error
          }
        >
          Kiểm tra hai revision
        </button>
      </form>
      {snapshot && snapshot.matching > 60 && (
        <p className="footnote">
          Hiển thị 60/{snapshot.matching} nhánh, tìm theo tên để thu hẹp.
        </p>
      )}
      {error && (
        <div role="alert" className="banner error">
          {error}
        </div>
      )}
      {drift && (
        <div className="banner">
          SHA đã thay đổi sau khi chọn.
          <button
            onClick={() => {
              pending.current = "";
              choose({ name: project.base_branch, sha: info.base_sha });
              select({ name: "", sha: "" });
              find("");
            }}
          >
            Chọn lại
          </button>
        </div>
      )}
    </Panel>
  );
}

function Entry({
  row,
  info,
  root,
  action,
  project,
  queued,
}: Actions & { row: Conflict }) {
  const [owner, setOwner] = useState(row.owner ?? "");
  const [repair, change] = useState("");
  const pending = useRef("");
  const fixed = row.resolution;
  const working = row.status === "running" || row.status === "queued";
  const operate = project.role !== "viewer" && !working && !fixed;
  const url = root + "/" + row.id;
  const canAssign = operate && project.role === "owner";
  return (
    <article>
      <div className="conflict-top">
        {["overlap", "stale"].includes(row.status) ? (
          <span className="badge review">{outcomes[row.status]}</span>
        ) : (
          <Badge status={row.status} />
        )}
        {fixed && <span className="badge done">Đã xử lý</span>}
        {row.stale === null ? (
          <span>Chưa đối chiếu được nhánh</span>
        ) : (
          row.stale && !fixed && <strong>Nhánh đã đổi</strong>
        )}
        <time>{date(row.checked_at ?? row.created_at)}</time>
      </div>
      <h3>
        {row.base_ref} ← {row.head_ref}
      </h3>
      <p className="mono">
        <a href={gitLink(project.id, row.base_sha, row.head_sha)}>
          {short(row.base_sha)} / {short(row.head_sha)} · Xem diff
        </a>
        {row.recheck_of && " · Kiểm tra lại " + short(row.recheck_of)} · Mã{" "}
        {short(row.id)}
      </p>
      <p>Phụ trách · {row.owner ?? "Chưa giao"}</p>
      {row.status === "overlap" && (
        <p>
          Hai nhánh sửa cùng file nhưng Git đã ghép thử thành công. Cần xem tác
          động của thay đổi.
        </p>
      )}
      {row.files.length > 0 && (
        <details open={row.files.length <= 6}>
          <summary>
            {row.path_count} file ·{" "}
            {row.status === "overlap" ? "Trùng đường dẫn" : "Chưa ghép được"}
          </summary>
          <ul>
            {row.files.map((file, i) => (
              <li key={i}>
                <code>{file}</code>
              </li>
            ))}
          </ul>
          {row.path_count > row.files.length && (
            <p>Hiển thị {row.files.length} file đầu tiên.</p>
          )}
        </details>
      )}
      {row.error && <p className="error">{row.error}</p>}
      {fixed && (
        <div className="resolution">
          <strong>
            {short(fixed.head_sha)} · {date(fixed.checked_at)}
          </strong>{" "}
          <a href={gitLink(project.id, fixed.base_sha, fixed.head_sha)}>
            Xem diff đã kiểm tra lại
          </a>
          {fixed.stale !== false && (
            <p>
              {fixed.stale
                ? "Nhánh đã đổi sau lần xử lý này."
                : "Chưa xác minh được nhánh hiện tại."}
            </p>
          )}
        </div>
      )}
      {canAssign && (
        <div className="conflict-actions">
          <select
            aria-label="Phân công xử lý"
            value={owner}
            onChange={(e) => setOwner(e.target.value)}
          >
            {!info.owners.includes(owner) && (
              <option value={owner}>{owner || "Chọn người xử lý"}</option>
            )}
            {info.owners.map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
          <button
            disabled={!owner || owner === row.owner}
            onClick={() =>
              action(() =>
                api(
                  url + "/owner",
                  { username: owner, version: row.version },
                  "PUT",
                ),
              )
            }
          >
            Giao xử lý
          </button>
        </div>
      )}
      {operate && (
        <div className="conflict-actions">
          <input
            aria-label="Nhánh sửa thay thế"
            placeholder="Dùng head hiện tại"
            maxLength={200}
            value={repair}
            onChange={(e) => {
              pending.current = "";
              change(e.target.value);
            }}
          />
          <button
            disabled={!info.refs}
            onClick={() =>
              action(async () => {
                const name = repair.trim();
                pending.current ||= crypto.randomUUID();
                queued(
                  await api<Conflict>(url + "/recheck", {
                    version: row.version,
                    idempotency_key: pending.current,
                    replacement_head: name || null,
                    expected_base: info.refs?.[row.base_ref] ?? null,
                    expected_head: info.refs?.[name || row.head_ref] ?? null,
                  }),
                );
                pending.current = "";
              })
            }
          >
            Kiểm tra lại
          </button>
        </div>
      )}
    </article>
  );
}

type Claim = {
  id: string;
  task_id: string;
  attempt_id: string;
  title: string;
  actor: string;
  owner: string | null;
  at: number;
  version: number;
  when_rejected: string;
  status: string;
  active: boolean;
};

type MergeAttempt = {
  id: string;
  attempt_id: string;
  title: string;
  at: number;
  inputs: string[];
  files: string[];
  path_count: number;
  step_status: string;
};

function MergeHistory({
  root,
  info,
  inspect,
}: Pick<Actions, "root" | "info"> & Pick<ViewProps, "inspect">) {
  if (!info.merge_attempts) return null;
  return (
    <div role="region" aria-label="Ghép nhiều nhánh">
      <Panel
        title="Ghép nhiều nhánh"
        note={`${info.merge_attempts} lần ghép có xung đột từ ba nhánh trở lên. Trạng thái hiển thị là của bước tích hợp hiện tại.`}
      >
        <PagedList<MergeAttempt>
          url={root + "/merges?limit=20"}
          observed={info.observed_at}
        >
          {(items) => (
            <div className="conflict-list">
              {items.map((item) => (
                <article key={item.id}>
                  <div className="conflict-top">
                    <Badge status={item.step_status} />
                    <strong>{item.title}</strong>
                    <time>{date(item.at)}</time>
                  </div>
                  <details>
                    <summary>
                      {item.inputs.length} nhánh · {item.path_count} tệp xung
                      đột
                    </summary>
                    <ul aria-label="Commit của từng nhánh">
                      {item.inputs.map((sha) => (
                        <li key={sha}>
                          <code>{sha}</code>
                        </li>
                      ))}
                    </ul>
                    <ul aria-label="Tệp xung đột">
                      {item.files.map((file, index) => (
                        <li key={index}>{file}</li>
                      ))}
                    </ul>
                    {item.files.length < item.path_count && (
                      <p>
                        Đã lưu {item.files.length} trên {item.path_count} đường
                        dẫn.
                      </p>
                    )}
                  </details>
                  <div className="conflict-actions">
                    <button
                      onClickCapture={focusAttemptTrigger}
                      onClick={() => inspect(item.attempt_id)}
                    >
                      Xem lần ghép {short(item.attempt_id)}
                    </button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </PagedList>
      </Panel>
    </div>
  );
}

export function ConflictsView({ project, data, action, inspect }: ViewProps) {
  const [status, filter] = useState("");
  const [owner, assign] = useState("");
  const [recent, show] = useState("");
  const info = data.conflicts;
  if (!info)
    return (
      <Empty title="Chưa có dữ liệu conflict">Kiểm tra kết nối API.</Empty>
    );
  const root = "/projects/" + project.id + "/conflicts";
  const queued = (job: Conflict) => {
    filter("");
    assign("");
    show(job.id);
  };
  const props = { project, info, root, action, queued };
  const params = new URLSearchParams({ limit: "25" });
  if (status) params.set("status", status);
  if (owner) params.set("owner", owner);
  return (
    <>
      <div className="metrics">
        <Metric
          label="Cần xử lý"
          value={info.open}
          note="Conflict, trùng file hoặc lỗi kiểm tra"
        />
        <Metric
          label="Đã xử lý"
          value={info.resolved}
          note="Đã kiểm tra bản sửa mới"
        />
        <Metric
          label="Đang kiểm tra"
          value={(info.counts.queued ?? 0) + (info.counts.running ?? 0)}
          note="Gồm cả yêu cầu đang chờ"
        />
        <Metric
          label="Tranh chấp giao việc"
          value={info.claims}
          note="Lệnh bị từ chối do trùng task"
        />
      </div>
      {!info.refs ? (
        <p className="banner" role="status">
          Mirror chưa khả dụng. Lịch sử chỉ phản ánh lần kiểm tra đã ghi.
        </p>
      ) : (
        project.role !== "viewer" && <CheckRequest {...props} />
      )}
      {recent && (
        <p className="banner" role="status">
          Đã nhận yêu cầu {short(recent)}. Theo dõi kết quả trong hàng đợi.
        </p>
      )}
      <MergeHistory root={root} info={info} inspect={inspect} />
      <Panel title="Hàng đợi Git" note="Lịch sử kiểm tra trên toàn dự án">
        <div className="conflict-actions conflict-filters">
          <select
            aria-label="Lọc kết quả Git"
            value={status}
            onChange={(e) => filter(e.target.value)}
          >
            <option value="">Tất cả kết quả</option>
            {Object.entries(outcomes).map(([key, name]) => (
              <option key={key} value={key}>
                {name}
              </option>
            ))}
          </select>
          {info.owners.length > 0 && (
            <select
              aria-label="Lọc theo người phụ trách"
              value={owner}
              onChange={(e) => assign(e.target.value)}
            >
              <option value="">Tất cả người phụ trách</option>
              {owner && !info.owners.includes(owner) && (
                <option>{owner}</option>
              )}
              {info.owners.map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          )}
        </div>
        <PagedList<Conflict>
          key={recent}
          url={root + "/page?" + params}
          observed={info.observed_at}
        >
          {(items) =>
            items.length ? (
              <div
                className="conflict-list"
                role="region"
                aria-label="Kết quả kiểm tra Git"
              >
                {items.map((row) => (
                  <Entry
                    key={row.id + ":" + row.version}
                    row={row}
                    {...props}
                  />
                ))}
              </div>
            ) : (
              <Empty title="Chưa có kết quả phù hợp">
                Chọn hai nhánh để kiểm tra hoặc thay đổi bộ lọc.
              </Empty>
            )
          }
        </PagedList>
      </Panel>
      <div role="region" aria-label="Tranh chấp giao việc">
        <Panel
          title="Tranh chấp giao việc"
          note="Một lệnh khác đã giữ task khi nhận yêu cầu. Lịch sử vẫn còn sau khi task được giải phóng."
        >
          <PagedList<Claim>
            url={root + "/claims?limit=20"}
            observed={info.observed_at}
          >
            {(items) =>
              items.length ? (
                <div className="conflict-list">
                  {items.map((item) => (
                    <article key={item.id}>
                      <div className="conflict-top">
                        <Badge status={item.status} />
                        <strong>
                          {item.active ? "Đang giữ task" : "Đã giải phóng"}
                        </strong>
                        <time>{date(item.at)}</time>
                      </div>
                      <h3>{item.title}</h3>
                      <p>
                        Lệnh của {item.actor} bị từ chối ở phiên bản{" "}
                        {item.version}. Lệnh của {item.owner ?? "chưa rõ"} đang
                        ở trạng thái{" "}
                        {labels[item.when_rejected] ?? item.when_rejected} khi
                        đó.
                      </p>
                      <button
                        onClickCapture={focusAttemptTrigger}
                        onClick={() => inspect(item.attempt_id)}
                      >
                        Xem lần chạy {short(item.attempt_id)} →
                      </button>
                    </article>
                  ))}
                </div>
              ) : (
                <Empty title="Chưa phát hiện tranh chấp giao việc" />
              )
            }
          </PagedList>
        </Panel>
      </div>
    </>
  );
}
