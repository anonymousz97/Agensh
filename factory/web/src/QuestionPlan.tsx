import { useState } from "react";
import { Modal } from "./components";
import { ReadPlan } from "./WorkPlans";
import { AttemptDetail } from "./Views";
import type { PendingQuestion } from "./plans";
import type { Project } from "./types";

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
      <ReadPlan
        project={project}
        id={question.plan_id}
        questionId={question.attempt_id}
        runLabel={question.run_name}
        observed={observed}
        onAnswer={onAnswer}
        close={close}
        inspect={setAttempt}
      />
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
