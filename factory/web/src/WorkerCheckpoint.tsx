import { useState } from "react";
import { api } from "./api";
import { date, short } from "./components";
import { gitLink } from "./PinnedDiff";
import type { Attempt, Project } from "./types";

type Props = {
  project: Project;
  item: Attempt;
  close: () => void;
  inspect: (item: Attempt) => void;
  disabled: boolean;
  action: (work: () => Promise<unknown>) => void;
};

export default function WorkerCheckpoint({
  project,
  item,
  close,
  action,
  disabled,
  inspect,
}: Props) {
  const [key] = useState(() => crypto.randomUUID());
  const point = item.checkpoint;
  if (!point) return null;
  if (!("head_sha" in point)) {
    const reasons: Record<string, string> = {
      unsupported_delivery:
        "Checkpoint chỉ hỗ trợ run local hoặc GitHub khi chưa có hoạt động publish.",
      read_only: "Lượt chỉ đọc không tạo checkpoint viết mã.",
      incomplete_record:
        "Checkpoint thiếu bằng chứng. Đối chiếu nhật ký và phiên gốc trước khi giao lại.",
    };
    return (
      <p className="muted">
        {reasons[point.reason] ??
          "Chưa có checkpoint đủ điều kiện. Chỉ có thể tiếp tục kiểm tra khi worker đã xác nhận phiên hoàn tất và lưu commit sạch."}
      </p>
    );
  }

  const path = "/projects/" + project.id + "/attempts/";
  const next = point.next_id;
  return (
    <section className="worker-checkpoint" aria-label="Checkpoint của worker">
      <h3>Checkpoint của worker</h3>
      <p>
        <code title={point.base_sha}>{short(point.base_sha)}</code> →{" "}
        <code title={point.head_sha}>{short(point.head_sha)}</code>
        {" · "}
        <a
          href={gitLink(project.id, point.base_sha, point.head_sha)}
          onClick={close}
        >
          Xem diff đã lưu
        </a>
      </p>
      <p className="muted">
        Đã lưu lúc {date(point.created_at)} · Generation{" "}
        <code title={point.generation}>{short(point.generation)}</code>
      </p>
      {!!point.inputs.length && (
        <details>
          <summary>Đầu vào đã qua Tester · {point.inputs.length}</summary>
          <ul>
            {point.inputs.map((input) => (
              <li key={input.source_id}>
                <button
                  className="text-button"
                  disabled={disabled}
                  onClick={() =>
                    action(async () =>
                      inspect(await api<Attempt>(path + input.source_id)),
                    )
                  }
                >
                  Lượt {short(input.source_id)} · {short(input.head_sha)}
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}
      <p>
        Đã ghi nhận {point.completed.length}/{point.total} lệnh trên commit này.
        Đây là tiến độ tạm thời.
      </p>
      {!!point.completed.length && (
        <details>
          <summary>Kết quả từng lệnh</summary>
          <ul>
            {point.completed.map((c) => (
              <li key={c.index}>
                Lệnh {c.index + 1} · mã thoát {c.exit_code}
              </li>
            ))}
          </ul>
        </details>
      )}
      {point.state === "unknown" && (
        <p>
          Slot vẫn bị khóa. Quản trị viên cần xác minh tiến trình đã dừng và đối
          soát trên máy worker bằng <code>factory recover</code>.
        </p>
      )}
      {point.state === "restricted" && (
        <p>Chỉ người có quyền giao việc mới có thể yêu cầu tiếp tục.</p>
      )}
      {point.state === "blocked" && (
        <p>
          Chưa thể tiếp tục. Kiểm tra run, ngân sách, quyền và bằng chứng của
          lượt gốc. {point.reason}
        </p>
      )}
      {next ? (
        <button
          className="text-button"
          disabled={disabled}
          onClick={() =>
            action(async () => inspect(await api<Attempt>(path + next)))
          }
        >
          Mở lượt kiểm tra · {short(next)}
        </button>
      ) : (
        point.can_resume &&
        project.role !== "viewer" && (
          <>
            <p>
              Runner sẽ tạo clone mới, chạy lại toàn bộ lệnh và không gọi lại
              Developer.{" "}
              {item.independent_qa &&
                "Khi các lệnh đạt, Tester sẽ kiểm tra độc lập và có thể dùng token."}
            </p>
            {point.delivery === "github" && (
              <p>
                Sau CI, lượt mới tiếp tục theo quy tắc mở PR trên GitHub của
                run.
              </p>
            )}
            <button
              className="primary"
              disabled={disabled}
              onClick={() =>
                action(async () => {
                  inspect(
                    await api<Attempt>(path + item.id + "/resume-checkpoint", {
                      idempotency_key: key,
                      version: point.version,
                      generation: point.generation,
                      base_sha: point.base_sha,
                      head_sha: point.head_sha,
                      run_id: item.run_id,
                    }),
                  );
                })
              }
            >
              Chạy lại toàn bộ kiểm tra
            </button>
          </>
        )
      )}
    </section>
  );
}
