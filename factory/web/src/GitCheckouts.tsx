import {
  Badge,
  date,
  Empty,
  Panel,
  short,
  focusAttemptTrigger,
} from "./components";
import { PagedList } from "./PagedList";
import { GitHubSummary } from "./GitHubDelivery";
import { gitLink } from "./PinnedDiff";
import type { Checkout, GitData } from "./types";

export function DeliverySummary({ item }: { item: Checkout }) {
  return (
    <>
      <small>
        {item.pull && !item.external && <>PR #{item.pull} · </>}
        {item.stale
          ? "SHA đã đổi"
          : item.total
            ? item.passed + "/" + item.total + " đạt"
            : "Chưa có checks"}
        {item.delivery && !item.external && <> · {item.delivery}</>}
      </small>
      {item.external && <GitHubSummary info={item.external} />}
    </>
  );
}

const states = {
  unavailable: "Chưa xác minh",
  missing: "Thiếu thư mục",
  retired: "Đã thu hồi",
  observed: "Đã ghi nhận",
};

export function GitCheckouts({
  project,
  run,
  git,
  open,
}: {
  project: string;
  run?: string;
  git: GitData;
  open: (id: string) => void;
}) {
  const url =
    "/projects/" +
    project +
    "/git/worktrees?limit=20" +
    (run ? "&run_id=" + run : "");
  return (
    <>
      <div role="region" aria-label="Checkout của worker">
        <Panel
          title="Checkout của worker"
          note={
            "Clone riêng theo lượt · " +
            (run ? "trong run đã chọn" : "toàn dự án") +
            " · Revision tại lần runner quan sát gần nhất"
          }
        >
          <PagedList<Checkout>
            url={url}
            observed={git.observed_at}
            buttons={["Lượt mới hơn", "Lượt cũ hơn"]}
          >
            {(items) =>
              !items.length ? (
                <Empty title="Chưa có checkout trong phạm vi này" />
              ) : (
                <div
                  tabIndex={0}
                  className="table-scroll"
                  role="region"
                  aria-label="Danh sách checkout"
                >
                  <table>
                    <thead>
                      <tr>
                        <th>Công việc</th>
                        <th>Nhánh và SHA</th>
                        <th>Trạng thái</th>
                        <th>Quan sát gần nhất</th>
                      </tr>
                    </thead>
                    <tbody>
                      {items.map((row) => {
                        const seen = row.observation;
                        return (
                          <tr key={row.id}>
                            <td>
                              <small className="mono">
                                TASK {short(row.task_id)} · {short(row.id)}
                              </small>
                              <button
                                className="text-button"
                                onClickCapture={focusAttemptTrigger}
                                onClick={() => open(row.id)}
                                title={
                                  row.sync_run_name ? row.title : undefined
                                }
                              >
                                {row.sync_run_name ?? row.title}
                              </button>
                            </td>
                            <td>
                              <strong>
                                {seen.state === "observed"
                                  ? (seen.branch ?? "Detached HEAD")
                                  : states[seen.state]}
                              </strong>
                              <small className="mono">
                                {short(seen.sha ?? null)}
                              </small>
                              {row.base_sha && row.head_sha && (
                                <a
                                  href={gitLink(
                                    project,
                                    row.base_sha,
                                    row.head_sha,
                                  )}
                                  className="text-button"
                                >
                                  Xem diff bàn giao
                                </a>
                              )}
                            </td>
                            <td>
                              <Badge status={row.status} />
                              <DeliverySummary item={row} />
                            </td>
                            <td>
                              {date(seen.seen_at)}
                              <small>
                                {row.run_id
                                  ? "Run " + short(row.run_id)
                                  : "Trực tiếp"}
                              </small>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )
            }
          </PagedList>
        </Panel>
      </div>
      <details className="worktrees">
        <summary>Worktree của mirror · {git.mirror_worktrees.length}</summary>
        <p>
          Mirror lưu đối tượng Git. Mỗi lượt của worker dùng clone riêng trong
          bảng trên.
        </p>
        <ul>
          {git.mirror_worktrees.map((tree, i) => (
            <li key={i}>
              {tree.kind === "bare"
                ? "Bare repository"
                : (tree.branch ?? "Detached HEAD") + " · " + short(tree.sha)}
            </li>
          ))}
        </ul>
      </details>
    </>
  );
}
