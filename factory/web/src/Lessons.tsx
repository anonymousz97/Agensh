import { useEffect, useState, type FormEvent } from "react";
import { kinds } from "./agents";
import { api } from "./api";
import { date, labels, short } from "./components";
import type { Attempt, Project } from "./types";
import "./lessons.css";

type Lesson = {
  id: string;
  attempt_id: string;
  run_id: string | null;
  head_sha: string;
  revision: string;
  task_title: string;
  kind: string;
  check_index: number;
  observation: string;
  status: "proposed" | "verified" | "retired";
  eligible: boolean;
  created_by: string;
  created_at: number;
  verified_by: string | null;
  verified_at: number | null;
  retired_by: string | null;
  retired_at: number | null;
  uses: number;
  accepted_tasks: number;
  failed_attempts: number;
};
type Use = {
  attempt_id: string;
  created_at: number;
  title: string;
  status: string;
};
type Page<T> = { items: T[]; more: boolean };
type Inspect = { inspect: (id: string) => void };

const path = (id: string) => "/projects/" + id + "/lessons";
const states = {
  proposed: "Chờ xác minh",
  verified: "Đã xác minh",
  retired: "Đã lưu trữ",
};

export function ProposeLesson({
  project,
  item,
  disabled,
}: {
  project: string;
  item: Attempt;
  disabled: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState<Lesson | null>(null);
  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setBusy(true);
    setError("");
    try {
      setSaved(
        await api<Lesson>(path(project), {
          attempt_id: item.id,
          head_sha: item.head_sha,
          check_index: Number(f.get("reference")),
          observation: String(f.get("observation")).trim(),
        }),
      );
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <details className="lesson-draft">
      <summary>Ghi lại bài học từ lượt đã nghiệm thu</summary>
      <p>
        Mô tả một tình huống và kết quả đã quan sát ở commit{" "}
        <code>{short(item.head_sha)}</code>. Bỏ qua bí mật, câu lệnh và nội dung
        log.
      </p>
      {saved ? (
        <div role="status">
          <p>
            <strong>{states[saved.status]}</strong> · {short(saved.id)}. Quản lý
            trong Agents &amp; Models → Bài học.
          </p>
          <button type="button" onClick={() => setSaved(null)}>
            Ghi bài học khác
          </button>
        </div>
      ) : (
        <form className="form" onSubmit={save}>
          <label>
            Lệnh kiểm tra làm bằng chứng
            <select name="reference" required disabled={busy || disabled}>
              {item.checks.map((check, index) => (
                <option
                  key={index}
                  value={index}
                  disabled={
                    check.exit_code !== 0 || check.head_sha !== item.head_sha
                  }
                >
                  Lệnh {index + 1} · {check.command[0]} ·{" "}
                  {short(check.head_sha)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Điều đã kiểm chứng
            <input
              name="observation"
              required
              minLength={10}
              maxLength={500}
              disabled={busy || disabled}
              placeholder="Khi bỏ bộ lọc, danh sách trở lại đủ 12 mục."
            />
          </label>
          <small>Chỉ đưa vào gợi ý cho agent sau khi chủ dự án xác minh.</small>
          {error && (
            <p role="alert" className="error">
              {error}
            </p>
          )}
          <div>
            <button disabled={busy || disabled}>
              {busy ? "Đang lưu…" : "Lưu đề xuất"}
            </button>
          </div>
        </form>
      )}
    </details>
  );
}

function usePage<T>(url: string) {
  const [version, reload] = useState(0);
  const [result, update] = useState<{ url: string; data: Page<T> } | null>(
    null,
  );
  const [loading, wait] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    const abort = new AbortController();
    wait(true);
    setError("");
    api<Page<T>>(url, undefined, "GET", abort.signal)
      .then((data) => {
        if (!abort.signal.aborted) update({ url, data });
      })
      .catch((e) => {
        if (!abort.signal.aborted) setError(String(e));
      })
      .finally(() => {
        if (!abort.signal.aborted) wait(false);
      });
    return () => abort.abort();
  }, [url, version]);
  return {
    page: result?.url === url ? result.data : null,
    loading,
    error,
    refresh: () => reload((v) => v + 1),
  };
}

function Pager({
  offset,
  more,
  move,
}: {
  offset: number;
  more?: boolean;
  move: (n: number) => void;
}) {
  return offset || more ? (
    <div className="page-navigation">
      <button disabled={!offset} onClick={() => move(Math.max(0, offset - 12))}>
        ← Trang trước
      </button>
      <span>Trang {offset / 12 + 1}</span>
      <button disabled={!more} onClick={() => move(offset + 12)}>
        Trang sau →
      </button>
    </div>
  ) : null;
}

function Usage({ url, inspect }: { url: string } & Inspect) {
  const [offset, move] = useState(0);
  const { page, loading, error, refresh } = usePage<Use>(
    url + "/uses?offset=" + offset,
  );
  return (
    <div className="lesson-history">
      {loading && <p role="status">Đang đọc lịch sử…</p>}
      {error && (
        <p role="alert" className="error">
          {error} <button onClick={refresh}>Thử lại</button>
        </p>
      )}
      {page?.items.map((row) => (
        <div key={row.attempt_id}>
          <button
            className="text-button"
            onClick={() => inspect(row.attempt_id)}
          >
            {row.title} · {short(row.attempt_id)}
          </button>
          <small>
            {labels[row.status] ?? row.status} · {date(row.created_at)}
          </small>
        </div>
      ))}
      <Pager offset={offset} more={page?.more} move={move} />
    </div>
  );
}

export default function LessonLibrary({
  project,
  inspect,
  stale,
}: {
  project: Project;
  stale: boolean;
} & Inspect) {
  const [offset, move] = useState(0);
  const [archived, archive] = useState(false);
  const [pending, setPending] = useState("");
  const [expanded, expand] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [failure, setFailure] = useState("");
  const root = path(project.id);
  const { page, loading, error, refresh } = usePage<Lesson>(
    root + "?retired=" + archived + "&offset=" + offset,
  );
  const locked = busy || stale || !!error || loading;

  function reset() {
    setPending("");
    expand("");
    setFailure("");
    setMessage("");
  }

  async function decide(row: Lesson, action: "verify" | "retire") {
    if (locked) return;
    setBusy(true);
    reset();
    try {
      const updated = await api<Lesson>(root + "/" + row.id + "/" + action, {
        revision: row.revision,
        status: row.status,
      });
      setMessage(states[updated.status] + " bài học " + short(row.id) + ".");
      if (action === "retire" && offset && page?.items.length === 1)
        move(offset - 12);
      else refresh();
    } catch (e) {
      setFailure(String(e));
      refresh();
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="lessons" aria-label="Bài học dự án">
      <header>
        <h2>Bài học · {project.name}</h2>
        <div className="lesson-controls">
          <button
            aria-pressed={archived}
            disabled={busy}
            onClick={() => {
              reset();
              move(0);
              archive(!archived);
            }}
          >
            {archived ? "Về danh sách hiện tại" : "Xem đã lưu trữ"}
          </button>
          <button
            disabled={busy || loading}
            onClick={() => {
              reset();
              refresh();
            }}
          >
            Cập nhật
          </button>
        </div>
      </header>
      <p>
        Chọn một lượt đã nghiệm thu để ghi đề xuất. Khi xác minh, bạn cho phép
        gửi tối đa 3 bài học gần nhất tới agent viết mã cùng dự án, loại việc và
        bộ lệnh kiểm tra. Áp dụng cho lượt giao mới ở mọi run phù hợp.
      </p>
      <small>
        Thống kê ghi nhận kết quả sau khi cấp gợi ý. Một việc có thể qua nhiều
        lượt trước khi được nghiệm thu.
      </small>
      {loading && <p role="status">Đang tải bài học…</p>}
      {(error || failure) && (
        <p role="alert" className="error">
          {error || failure}
        </p>
      )}
      {message && <p role="status">{message}</p>}
      {stale && (
        <p role="alert">Dữ liệu dự án đã cũ. Thao tác xác minh đang khóa.</p>
      )}
      {page && !page.items.length && (
        <p>
          {archived
            ? "Chưa lưu trữ bài học nào."
            : "Chưa có bài học đang dùng hoặc chờ xác minh."}
        </p>
      )}
      {page?.items.map((row) => (
        <article key={row.id} aria-label={"Bài học " + short(row.id)}>
          <header>
            <strong
              className={
                row.eligible && row.status === "verified" ? "lesson-active" : ""
              }
            >
              {!row.eligible && row.status !== "retired"
                ? "Tạm dừng · Kiểm tra bằng chứng và quyền"
                : states[row.status]}
            </strong>
            <small>
              {kinds[row.kind] ?? row.kind} · {short(row.id)}
            </small>
          </header>
          <p className="lesson-text">{row.observation}</p>
          <div className="lesson-source">
            <button
              className="text-button"
              onClick={() => inspect(row.attempt_id)}
            >
              Xem nguồn · {row.task_title}
            </button>
            <small>
              {row.run_id ? "Run " + short(row.run_id) : "Ngoài run"} ·{" "}
              <code>{short(row.head_sha)}</code> · Lệnh {row.check_index + 1}
            </small>
          </div>
          <small>
            Đề xuất bởi {row.created_by} · {date(row.created_at)}
            {row.verified_by &&
              " · Xác minh bởi " +
                row.verified_by +
                " · " +
                date(row.verified_at)}
            {row.retired_by &&
              " · Lưu trữ bởi " + row.retired_by + " · " + date(row.retired_at)}
          </small>
          <footer>
            <div>
              {row.uses ? (
                <button
                  className="text-button"
                  aria-expanded={expanded === row.id}
                  onClick={() => expand(expanded === row.id ? "" : row.id)}
                >
                  {row.uses} lượt nhận
                </button>
              ) : (
                "Chưa cấp cho agent"
              )}
              {!!row.uses && (
                <span>
                  {" "}
                  · {row.accepted_tasks} việc đã nghiệm thu ·{" "}
                  {row.failed_attempts} lượt lỗi hoặc bị từ chối
                </span>
              )}
            </div>
            {row.status !== "retired" && (
              <div className="lesson-controls">
                {row.status === "proposed" && (
                  <button
                    className="primary"
                    disabled={locked || !row.eligible}
                    onClick={() => setPending("verify" + row.id)}
                  >
                    Xác minh
                  </button>
                )}
                <button
                  disabled={locked}
                  onClick={() => setPending("retire" + row.id)}
                >
                  Lưu trữ
                </button>
              </div>
            )}
          </footer>
          {pending.endsWith(row.id) && (
            <div className="lesson-confirm">
              <p>
                {pending.startsWith("verify")
                  ? "Đã đối chiếu nguồn và xác nhận nội dung phù hợp để gửi tới agent trong các lượt mới?"
                  : "Ngừng cấp bài học này vĩnh viễn? Gợi ý trong phiên đã khởi chạy vẫn được giữ."}
              </p>
              <div className="lesson-controls">
                <button
                  disabled={locked}
                  onClick={() =>
                    decide(
                      row,
                      pending.startsWith("verify") ? "verify" : "retire",
                    )
                  }
                >
                  {pending.startsWith("verify")
                    ? "Cho phép dùng lại"
                    : "Ngừng cấp bài học"}
                </button>
                <button onClick={() => setPending("")}>Quay lại</button>
              </div>
            </div>
          )}
          {expanded === row.id && (
            <Usage inspect={inspect} url={root + "/" + row.id} />
          )}
        </article>
      ))}
      <Pager
        offset={offset}
        more={page?.more}
        move={(n) => {
          reset();
          move(n);
        }}
      />
    </section>
  );
}
