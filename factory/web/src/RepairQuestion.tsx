import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { short } from "./components";
import type { Repair } from "./types";
import { useObserved } from "./useObserved";

export function repairLabel(repair: Repair, status?: string, waiting = false) {
  if (repair.continued) return "Tiếp tục theo chỉ dẫn";
  if (waiting) return "Kẹt sau hai lượt tự sửa";
  if (status === "queued") return `Chờ tự sửa ${repair.round}/2`;
  if (status === "running") return `Đang tự sửa ${repair.round}/2`;
  return `Tự sửa ${repair.round}/2`;
}

type Details = {
  title: string;
  can_reverify?: boolean;
  question: string;
  head_sha: string | null;
  blocked: string | null;
  failures: { position: number; exit_code: number; excerpt: string }[];
};

export function RecheckChoice({
  radio = false,
  checked,
  disabled,
  change,
}: {
  radio?: boolean;
  checked: boolean;
  disabled: boolean;
  change: (value: boolean) => void;
}) {
  return (
    <label className="form-check">
      <input
        type={radio ? "radio" : "checkbox"}
        name="qa-response"
        required={radio}
        checked={checked}
        disabled={disabled}
        onChange={(event) => change(event.target.checked)}
      />
      <span>
        Chỉ yêu cầu Tester kiểm tra lại cùng commit
        <small>
          Ghi bằng chứng bổ sung ở trên. Một phiên chỉ đọc mới sẽ kiểm tra lại
          và hỏi bạn nếu vẫn còn lỗi. Lượt này dùng token.
        </small>
      </span>
    </label>
  );
}

export function RepairQuestion({
  project,
  id,
  observed = 0,
  focus = false,
  clarify = false,
  inspect,
  onResolved,
}: {
  project: string;
  id: string;
  observed?: number;
  focus?: boolean;
  clarify?: boolean;
  inspect?: (id: string) => void;
  onResolved: (id: string) => void;
}) {
  const path = `/projects/${project}/attempts/${id}`;
  const endpoint = path + (clarify ? "/question" : "/repair-question");
  const { data, error, reload } = useObserved<Details>(endpoint, observed);
  const [answer, write] = useState("");
  const [testerOnly, recheck] = useState("");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState("");
  const [failure, setFailure] = useState("");
  const replying = useRef(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const ready = !!data && !data.blocked;
  useEffect(() => {
    if (focus && ready) input.current?.focus();
  }, [focus, ready]);

  async function submit(close: boolean) {
    if (replying.current || (!close && (!ready || !answer.trim()))) return;
    replying.current = true;
    setBusy(true);
    setFailure("");
    try {
      if (close) await api(path + "/cancel", {});
      else
        await api(endpoint, {
          attempt_id: id,
          answer: answer.trim(),
          ...(data?.can_reverify && testerOnly === id
            ? { reverify: true }
            : {}),
        });
      setSent(
        close
          ? "Đã đóng câu hỏi."
          : "Đã lưu chỉ dẫn và xếp hàng lượt tiếp theo.",
      );
      onResolved(id);
    } catch (e) {
      setFailure(String(e));
      reload();
    } finally {
      replying.current = false;
      setBusy(false);
    }
  }

  if (sent) return <p role="status">{sent}</p>;
  if (error)
    return (
      <p className="banner warning" role="status">
        Câu hỏi có thể đã được xử lý hoặc bạn không còn quyền mở. {error}{" "}
        <button onClick={() => reload()}>Tải lại</button>
      </p>
    );
  if (!data) return <p role="status">Đang tải câu hỏi…</p>;
  return (
    <form
      className="form plan-question"
      onSubmit={(event) => {
        event.preventDefault();
        void submit(false);
      }}
    >
      <h3>{data.title}</h3>
      <p>{data.question}</p>
      <div className="plan-actions">
        {data.head_sha && (
          <span>
            Bản đã kiểm tra ·{" "}
            <code title={data.head_sha}>{short(data.head_sha)}</code>
          </span>
        )}
        {inspect && (
          <button
            type="button"
            className="text-button"
            onClick={() => inspect(id)}
          >
            {clarify ? "Xem lượt agent" : "Xem lượt kiểm thử"}
          </button>
        )}
      </div>
      {!clarify && (
        <small>Trích đoạn đã lọc từ dữ liệu kiểm thử không tin cậy.</small>
      )}
      {data.failures.map((check) => (
        <details key={check.position} className="plan-conversation">
          <summary>
            Kiểm tra {check.position} · mã thoát {check.exit_code}
          </summary>
          <pre className="repair-excerpt">
            {check.excerpt || "Không có trích đoạn."}
          </pre>
        </details>
      ))}
      {data.blocked ? (
        <p className="banner warning" role="status">
          {clarify ? "Chưa thể tiếp tục." : "Chưa thể tiếp tục lượt sửa."}{" "}
          {data.blocked}{" "}
          <button type="button" onClick={() => reload()}>
            Kiểm tra lại điều kiện
          </button>
        </p>
      ) : (
        <>
          <label>
            Câu trả lời
            <textarea
              ref={input}
              rows={3}
              maxLength={3000}
              required
              value={answer}
              onChange={(event) => write(event.target.value)}
            />
          </label>
          {data.can_reverify && (
            <RecheckChoice
              checked={testerOnly === id}
              disabled={busy}
              change={(checked) => recheck(checked ? id : "")}
            />
          )}
          <small>
            {data.can_reverify
              ? "Bỏ chọn để giao một lượt sửa theo chỉ dẫn trên cùng commit."
              : clarify
                ? "Factory sẽ mở lượt mới kèm câu trả lời. Các thay đổi dở dang chưa lưu sẽ không được chuyển tiếp. Lượt mới sử dụng token."
                : "Lượt tiếp theo dùng bản đã ghim và tính token như một lượt agent."}
          </small>
        </>
      )}
      {failure && (
        <p className="error" role="alert">
          {failure}
        </p>
      )}
      <div className="plan-actions">
        {!data.blocked && (
          <button className="primary" disabled={busy || !answer.trim()}>
            Trả lời và tiếp tục
          </button>
        )}
        <button type="button" disabled={busy} onClick={() => void submit(true)}>
          Đóng câu hỏi
        </button>
      </div>
    </form>
  );
}
