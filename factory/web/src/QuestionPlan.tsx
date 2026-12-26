import { useState } from "react";
import { Modal } from "./components";
import { ReadPlan } from "./WorkPlans";
import { AttemptDetail } from "./Views";
import type { PendingQuestion } from "./plans";
import type { Project } from "./types";
import { RepairQuestion } from "./RepairQuestion";

export function QuestionPlan({
  question,
  project,
  observed,
  onAnswer,
  close,
}: {
  question: PendingQuestion;
  project?: Project;
  observed: number;
  onAnswer: (id: string) => void;
  close: () => void;
}) {
  const [attempt, setAttempt] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!project)
    return (
      <Modal title="Câu hỏi không còn khả dụng" close={close}>
        <p className="detail">Bạn không còn quyền trả lời trong dự án này.</p>
      </Modal>
    );
  return (
    <>
      {question.kind && !question.plan_id ? (
        <Modal
          title={
            question.kind === "clarify"
              ? "Agent cần bạn trả lời"
              : "Kẹt sau hai lượt tự sửa"
          }
          close={close}
        >
          <div className="detail">
            <small>
              {project.name} · {question.run_name || "Chạy trực tiếp"}
            </small>
            <RepairQuestion
              clarify={question.kind === "clarify"}
              project={project.id}
              id={question.attempt_id}
              observed={observed}
              inspect={setAttempt}
              onResolved={onAnswer}
              focus
            />
          </div>
        </Modal>
      ) : question.plan_id ? (
        <ReadPlan
          project={project}
          id={question.plan_id}
          questionId={question.attempt_id}
          runLabel={question.run_name || undefined}
          observed={observed}
          onAnswer={onAnswer}
          close={close}
          inspect={setAttempt}
        />
      ) : null}
      {attempt && (
        <AttemptDetail
          key={attempt}
          project={project}
          id={attempt}
          busy={busy}
          error={error}
          close={() => setAttempt("")}
          openPlan={() => setAttempt("")}
          inspect={(next) => setAttempt(next.id)}
          action={async (work) => {
            if (busy) return;
            setBusy(true);
            setError("");
            try {
              await work();
            } catch (error) {
              setError(String(error));
            } finally {
              setBusy(false);
            }
          }}
        />
      )}
    </>
  );
}
