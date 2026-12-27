import { useEffect, useRef, useState } from "react";
import { Badge, short } from "./components";
import { GoalEstimate } from "./GoalEstimate";
import { roleNames } from "./agents";
import {
  canAssign,
  combined,
  integrationInputs,
  pendingExchange,
  type Plan,
  type PlanItem,
  type Step,
  type PlanAction,
} from "./plans";
import type { Project } from "./types";
import { RecheckChoice, RepairQuestion, repairLabel } from "./RepairQuestion";

type Props = {
  plan: Plan;
  project: Project;
  act: PlanAction;
  busy: boolean;
  inspect: (id: string) => void;
  questionId?: string;
  onRepairResolved: (id: string) => void;
  observed: number;
};

function Conversation({
  item,
  available,
  busy,
  act,
  questionId,
}: {
  item: PlanItem;
  available: boolean;
  busy: boolean;
  act: PlanAction;
  questionId?: string;
}) {
  const [draft, write] = useState<{ id: string; value: string }>();
  const field = useRef<HTMLTextAreaElement>(null);
  const [choice, choose] = useState<{
    id: string;
    action: "repair" | "reverify";
  }>();
  const focused = useRef(false);
  const history = item.dialogue.filter((m) => m.answer);
  const question = pendingExchange(item);
  const answer = draft?.id === question?.attempt_id ? (draft?.value ?? "") : "";
  const explicit = item.can_route_repair && item.phase === "qa";
  const action =
    choice?.id === question?.attempt_id ? choice?.action : undefined;
  const reverify = item.can_reverify && action === "reverify";
  const granted = item.can_route_repair && action === "repair";
  const mayResume =
    available && !busy && !!answer.trim() && (!explicit || granted || reverify);
  const unsent =
    draft &&
    draft.id !== question?.attempt_id &&
    !history.some(
      (m) => m.attempt_id === draft.id && m.answer === draft.value.trim(),
    );
  const targeted =
    available && !!questionId && question?.attempt_id === questionId;
  useEffect(() => {
    if (targeted && !focused.current) {
      field.current?.focus();
      focused.current = true;
    }
  }, [targeted]);
  return (
    <>
      {!!history.length && (
        <details className="plan-conversation">
          <summary>Trao đổi trước đó ({history.length})</summary>
          {history.map((message) => (
            <div key={message.attempt_id}>
              <p>{message.question}</p>
              <p>
                <b>{message.answered_by}</b> · {message.answer}
              </p>
            </div>
          ))}
        </details>
      )}
      {unsent && (
        <details className="plan-conversation">
          <summary>Bản nháp chưa gửi của câu hỏi trước</summary>
          <p>{draft.value}</p>
        </details>
      )}
      {question && question.kind !== "repair" && (
        <form
          className="form plan-question"
          onSubmit={(event) => {
            event.preventDefault();
            if (mayResume)
              void act("answers", {
                attempt_id: question.attempt_id,
                answer: answer.trim(),
                ...(granted ? { repair_integration: true } : {}),
                ...(reverify ? { reverify: true } : {}),
              });
          }}
        >
          <h4>
            {item.position
              ? "Bước " + item.position + " · " + item.title
              : "Planner hỏi bạn"}
          </h4>
          <p>{question.question}</p>
          {(available || answer) && (
            <>
              <label>
                Câu trả lời
                <textarea
                  ref={field}
                  rows={3}
                  maxLength={3000}
                  required
                  readOnly={!available}
                  value={answer}
                  onChange={(e) =>
                    write({ id: question.attempt_id, value: e.target.value })
                  }
                />
              </label>
              <small>
                {item.can_route_repair || item.can_reverify
                  ? explicit
                    ? "Chọn cách tiếp tục trên bản ghép đã kiểm tra. Bạn vẫn duyệt kết quả cuối."
                    : "Factory sẽ dùng đúng commit mà Tester đã kiểm tra. Bạn vẫn duyệt kết quả cuối."
                  : "Factory sẽ mở lượt mới trên cùng run, kèm các câu trả lời đã lưu. Thay đổi dở dang trong bản sao cũ không được chuyển sang."}
              </small>
              {item.can_reverify && (
                <RecheckChoice
                  radio={explicit}
                  checked={!!reverify}
                  disabled={!available || busy}
                  change={(checked) =>
                    choose(
                      checked
                        ? { id: question.attempt_id, action: "reverify" }
                        : undefined,
                    )
                  }
                />
              )}
              {item.can_reverify && !explicit && (
                <small>
                  Bỏ chọn để giao một lượt sửa theo chỉ dẫn trên cùng commit.
                </small>
              )}
              {item.can_route_repair && (
                <label className="form-check">
                  <input
                    type={explicit && item.can_reverify ? "radio" : "checkbox"}
                    name="qa-response"
                    required={explicit}
                    checked={!!granted}
                    disabled={!available || busy}
                    onChange={(e) =>
                      choose(
                        e.target.checked
                          ? { id: question.attempt_id, action: "repair" }
                          : undefined,
                      )
                    }
                  />
                  <span>
                    Cho phép Developer của nhánh đã qua kiểm thử sửa lỗi trên
                    bản ghép
                    <small>
                      {explicit
                        ? "Tester vẫn chỉ đọc và sẽ kiểm tra lại bản sửa."
                        : "Bỏ chọn để tiếp tục với agent chỉ đọc."}
                    </small>
                  </span>
                </label>
              )}
              <button className="primary" disabled={!mayResume}>
                Trả lời và tiếp tục
              </button>
            </>
          )}
        </form>
      )}
    </>
  );
}

function WorkStep({
  step,
  n,
  compact = false,
}: {
  step: Step;
  n: number;
  compact?: boolean;
}) {
  const scope = (
    <>
      <p>{step.description}</p>
      <p>
        <b>Nghiệm thu</b> · {step.criteria}
      </p>
    </>
  );
  return (
    <>
      <h4>
        {n}. {step.title}
      </h4>
      <small>
        {step.role ? roleNames[step.role] : "Theo vai trò"} ·{" "}
        {step.depends_on.length
          ? "Sau bước " + step.depends_on.join(", ")
          : "Có thể chạy độc lập"}
      </small>
      {compact ? (
        <details className="plan-conversation">
          <summary>Phạm vi và nghiệm thu</summary>
          {scope}
        </details>
      ) : (
        scope
      )}
    </>
  );
}

function Editor({ plan, busy, act }: Props) {
  const [editing, edit] = useState(false);
  const [confirm, ask] = useState(false);
  const [steps, set] = useState(plan.steps);
  const [routeFix, setRouteFix] = useState(true);
  const inputs = integrationInputs(plan.workflow, steps);
  const last = steps[steps.length - 1];
  const parents =
    plan.workflow === "integrated"
      ? [steps.length - 1]
      : (last?.depends_on ?? []);
  const canRoute =
    plan.delivery === "local" &&
    combined(plan.workflow) &&
    !inputs.length &&
    plan.repair_readers?.includes(last?.role ?? "") &&
    parents.some((n) => steps[n - 1]?.role === "developer");
  const total = steps.length + Number(inputs.length > 0);
  const [summary, setSummary] = useState(plan.summary ?? "");
  function update(i: number, change: Partial<Step>) {
    set(steps.map((s, j) => (i === j ? { ...s, ...change } : s)));
  }
  function remove(n: number) {
    const prior = steps[n - 1].depends_on;
    set(
      steps
        .filter((_, i) => i !== n - 1)
        .map((step) => ({
          ...step,
          depends_on: [
            ...new Set(
              step.depends_on
                .flatMap((p) => (p === n ? prior : [p]))
                .map((p) => (p > n ? p - 1 : p)),
            ),
          ].sort((a, b) => a - b),
        })),
    );
  }
  const invalid =
    steps.some(
      (s) => !(s.title.trim() && s.description.trim() && s.criteria.trim()),
    ) || !summary.trim();
  const duplicate =
    new Set(steps.map((s) => s.title.trim().toLowerCase().replace(/\s+/g, " ")))
      .size !== steps.length;
  return (
    <div className="plan-review form">
      <div className="plan-actions">
        <h3>Đề xuất · {total} công việc</h3>
        <button type="button" onClick={() => edit(!editing)}>
          {editing ? "Xem trước" : "Chỉnh sửa"}
        </button>
      </div>
      {editing ? (
        <label>
          Nhận xét về repo
          <textarea
            value={summary}
            maxLength={2000}
            required
            rows={3}
            onChange={(e) => setSummary(e.target.value)}
          />
        </label>
      ) : (
        <p>{summary}</p>
      )}
      <ol className="plan-steps">
        {steps.map((step, i) => (
          <li key={i}>
            {editing ? (
              <fieldset disabled={busy} className="plan-editor">
                <legend>Bước {i + 1}</legend>
                <div className="plan-line">
                  <label>
                    Tên công việc
                    <input
                      required
                      value={step.title}
                      maxLength={180}
                      onChange={(e) => update(i, { title: e.target.value })}
                    />
                  </label>
                  <label>
                    Vai trò
                    <select
                      value={step.role ?? ""}
                      onChange={(e) =>
                        update(i, { role: e.target.value || null })
                      }
                    >
                      <option value="">Theo quy tắc</option>
                      {Object.entries(roleNames)
                        .filter(
                          ([key]) => key !== "default" && key !== "planner",
                        )
                        .map(([key, value]) => (
                          <option key={key} value={key}>
                            {value}
                          </option>
                        ))}
                    </select>
                  </label>
                </div>
                <label>
                  Phạm vi
                  <textarea
                    rows={3}
                    value={step.description}
                    required
                    maxLength={2000}
                    onChange={(e) => update(i, { description: e.target.value })}
                  />
                </label>
                <label>
                  Tiêu chí nghiệm thu
                  <textarea
                    rows={2}
                    value={step.criteria}
                    required
                    maxLength={1500}
                    onChange={(e) => update(i, { criteria: e.target.value })}
                  />
                </label>
                {i > 0 && (
                  <fieldset className="plan-deps">
                    <legend>
                      {combined(plan.workflow)
                        ? "Phụ thuộc vào các bước"
                        : "Chờ nghiệm thu các bước"}
                    </legend>
                    {steps.slice(0, i).map((prev, j) => (
                      <label className="form-check" key={j}>
                        <input
                          type="checkbox"
                          checked={step.depends_on.includes(j + 1)}
                          onChange={(e) =>
                            update(i, {
                              depends_on: e.target.checked
                                ? [...step.depends_on, j + 1].sort(
                                    (a, b) => a - b,
                                  )
                                : step.depends_on.filter((p) => p !== j + 1),
                            })
                          }
                        />
                        {j + 1}. {prev.title}
                      </label>
                    ))}
                  </fieldset>
                )}
                <button
                  type="button"
                  className="text-button"
                  disabled={steps.length <= 1}
                  onClick={() => remove(i + 1)}
                >
                  Bỏ bước {i + 1}
                </button>
              </fieldset>
            ) : (
              <WorkStep n={i + 1} step={step} />
            )}
          </li>
        ))}
      </ol>
      {editing && steps.length < 20 && (
        <button
          type="button"
          onClick={() =>
            set([
              ...steps,
              {
                title: "",
                description: "",
                criteria: "",
                role: null,
                depends_on: [],
              },
            ])
          }
        >
          Thêm bước
        </button>
      )}
      {duplicate && (
        <p className="error" role="alert">
          Mỗi bước cần tên riêng.
        </p>
      )}
      {inputs.length > 0 && (
        <div className="plan-conversation">
          <strong>
            Thêm bước {total} · Tích hợp các bước {inputs.join(", ")}
          </strong>
          <p>
            Developer rà soát bản ghép và chỉ sửa lỗi tích hợp nếu có. Tester
            kiểm tra lại toàn bộ mục tiêu. Hai lượt này dùng thêm token và đã
            tính trong số việc bạn duyệt.
          </p>
        </div>
      )}
      <small>
        {plan.workflow === "parallel" ? (
          <>
            {steps.filter((s) => !s.depends_on.length).length} việc sẵn sàng vào
            hàng đợi. Các bước độc lập có thể chạy song song. Bước phụ thuộc
            nhận đúng các bản đã qua Tester. Bạn nghiệm thu bản ghép cuối một
            lần.
          </>
        ) : plan.workflow === "integrated" ? (
          "Factory tự giao theo thứ tự đã duyệt. Sau khi Tester xác nhận, bước tiếp theo nhận code đã ghép tạm. Bạn chỉ nghiệm thu bản cuối."
        ) : (
          <>
            {steps.filter((s) => !s.depends_on.length).length} việc có thể vào
            hàng đợi ngay. Factory tự giao phần còn lại sau khi các bước phụ
            thuộc được nghiệm thu.
          </>
        )}{" "}
        Mỗi lượt agent
        {plan.workflow && plan.workflow !== "manual"
          ? ", kể cả Tester,"
          : ""}{" "}
        sẽ sử dụng token.
      </small>
      {canRoute && (
        <label className="form-check">
          <input
            type="checkbox"
            checked={routeFix}
            disabled={busy}
            onChange={(e) => setRouteFix(e.target.checked)}
          />
          <span>
            Cho phép Developer sửa lỗi tích hợp
            <small>
              Bước cuối chỉ đọc. Nếu Tester tìm thấy lỗi, Factory có thể giao
              lại cho Developer của nhánh đã qua kiểm thử rồi kiểm tra độc lập.
              Vẫn áp dụng giới hạn hai lượt tự sửa.
            </small>
          </span>
        </label>
      )}
      <GoalEstimate
        project={plan.project_id}
        run={plan.run_id}
        plan={plan.id}
        steps={total}
      />
      {confirm ? (
        <div className="plan-actions">
          <span>Bỏ đề xuất này?</span>
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              void act("discard", { proposal_id: plan.proposal_id })
            }
          >
            Xác nhận bỏ
          </button>
          <button type="button" onClick={() => ask(false)}>
            Quay lại
          </button>
        </div>
      ) : (
        <div className="plan-actions">
          <button
            type="button"
            className="primary"
            disabled={
              busy ||
              invalid ||
              duplicate ||
              !["running", "paused"].includes(plan.run_state)
            }
            onClick={() =>
              void act("approve", {
                summary,
                steps,
                ...(inputs.length > 0 ? { combine_leaves: true } : {}),
                ...(canRoute && routeFix ? { repair_integration: true } : {}),
                proposal_id: plan.proposal_id,
              })
            }
          >
            Duyệt và tự giao {total} việc
          </button>
          <button type="button" disabled={busy} onClick={() => ask(true)}>
            Bỏ đề xuất
          </button>
        </div>
      )}
    </div>
  );
}

export function PlanReview(props: Props) {
  const { plan, project, busy, act, inspect, questionId } = props;
  const edit = project.role !== "viewer";
  const items = plan.items.slice(1);
  const canAnswer = edit && canAssign(plan);
  function available(item: PlanItem) {
    return canAnswer && plan.state === (item.position ? "running" : "planning");
  }
  const targeted = plan.items.find(
    (item) =>
      available(item) && pendingExchange(item)?.attempt_id === questionId,
  );
  return (
    <>
      {questionId && !targeted && (
        <p className="banner" role="status">
          Câu hỏi đã chọn không còn chờ trả lời.
        </p>
      )}
      {plan.items
        .filter((i) => i.dialogue.length)
        .map((i) => {
          const question = pendingExchange(i);
          return (
            <div key={i.id}>
              <Conversation
                item={i}
                available={available(i)}
                busy={busy}
                act={act}
                questionId={questionId}
              />
              {edit && question?.kind === "repair" && (
                <RepairQuestion
                  key={question.attempt_id}
                  project={project.id}
                  id={question.attempt_id}
                  inspect={inspect}
                  observed={props.observed}
                  focus={questionId === question.attempt_id}
                  onResolved={props.onRepairResolved}
                />
              )}
            </div>
          );
        })}
      {plan.state === "review" &&
        (edit ? (
          <Editor key={plan.proposal_id ?? plan.id} {...props} />
        ) : (
          <p>Chờ người điều phối duyệt kế hoạch.</p>
        ))}
      {plan.state === "discarded" && (
        <p>Đề xuất đã bị bỏ qua. Chưa có task con nào được tạo.</p>
      )}
      {plan.approved_by && (
        <>
          <h3>
            Đã nghiệm thu {items.filter((t) => t.status === "done").length}/
            {items.length} công việc
            {combined(plan.workflow) &&
              plan.state !== "completed" &&
              ` · ${items.filter((t) => t.status === "staged").length} ${plan.workflow === "parallel" ? "đã qua Tester" : "đã ghép tạm"}`}
          </h3>
          <small>
            Người duyệt · {plan.approved_by}
            {plan.repair_integration &&
              " · Đã cho phép Developer sửa lỗi tích hợp"}
            {plan.dispatch_by !== plan.approved_by
              ? " · Người tiếp quản " + plan.dispatch_by
              : ""}
          </small>
          <ol className="plan-steps">
            {items.map((item, i) => {
              const waiting = items.filter(
                (t) =>
                  item.dependencies.includes(t.id) &&
                  t.status !== "done" &&
                  !(plan.workflow === "parallel" && t.status === "staged"),
              );
              const stale =
                plan.mirror_sha &&
                item.status === "review" &&
                item.head_sha &&
                item.base_sha !== plan.mirror_sha &&
                item.head_sha !== plan.mirror_sha;
              return (
                <li key={item.id}>
                  <div className="plan-actions">
                    <Badge status={item.status} />
                    {item.phase === "qa" && <small>Tester độc lập</small>}
                    {item.repair && (
                      <small>
                        {repairLabel(
                          item.repair,
                          item.status,
                          item.status === "question" && !!item.head_sha,
                        )}
                      </small>
                    )}
                    {item.attempt_id && (
                      <button
                        className="text-button"
                        onClick={() => inspect(item.attempt_id!)}
                      >
                        {combined(plan.workflow) && item.status === "review"
                          ? "Xem bản ghép cuối"
                          : "Xem lượt"}{" "}
                        {short(item.attempt_id)}
                      </button>
                    )}
                  </div>
                  <WorkStep n={item.position} step={plan.steps[i]} compact />
                  {item.status === "backlog" &&
                    plan.workflow === "integrated" && (
                      <small>Chờ xác nhận và ghép các bước trước.</small>
                    )}
                  {item.status === "backlog" &&
                    plan.workflow !== "integrated" &&
                    item.dependencies.length > 0 && (
                      <small>
                        {waiting.length
                          ? (plan.workflow === "parallel"
                              ? "Đang chờ Tester xác nhận bước "
                              : "Đang chờ nghiệm thu bước ") +
                            waiting.map((t) => t.position).join(", ")
                          : "Đã đủ phụ thuộc, chờ run giao việc."}
                      </small>
                    )}
                  {stale && combined(plan.workflow) && (
                    <p role="alert">
                      Nhánh nền đã đổi. Cần lập kế hoạch từ bản mới trước khi
                      nghiệm thu.
                    </p>
                  )}
                  {stale && !combined(plan.workflow) && canAssign(plan) && (
                    <div className="plan-actions">
                      <small>
                        Nhánh nền đã đổi. Ghép vào bản sao tại{" "}
                        {short(plan.mirror_sha ?? null)} và chạy lại kiểm thử.{" "}
                        {plan.workflow && plan.workflow !== "manual"
                          ? "Nếu kiểm thử đạt, Factory sẽ giao lại cho Tester. Phiên này dùng thêm token."
                          : "Không dùng thêm model."}{" "}
                        Bạn sẽ duyệt commit mới.
                      </small>
                      <button
                        disabled={busy}
                        onClick={() =>
                          void act("recheck", {
                            attempt_id: item.attempt_id,
                            head_sha: item.head_sha,
                            base_sha: plan.mirror_sha,
                            ...(plan.workflow && plan.workflow !== "manual"
                              ? { verify: true }
                              : {}),
                          })
                        }
                      >
                        Kiểm tra lại trên nền mới
                      </button>
                    </div>
                  )}
                </li>
              );
            })}
          </ol>
        </>
      )}
    </>
  );
}
