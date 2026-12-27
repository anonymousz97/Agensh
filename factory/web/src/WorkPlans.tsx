import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "./api";
import {
  Badge,
  Modal,
  labels,
  short,
  date,
  focusAttemptTrigger,
} from "./components";
import { runtimeName, profileLabel } from "./agents";
import { RunForm } from "./RunBar";
import type { Project, RunRecord } from "./types";
import { useObserved } from "./useObserved";
import { GoalEstimate } from "./GoalEstimate";
import {
  canAssign,
  combined,
  closedRun,
  type Plan,
  type PlanRow,
} from "./plans";
import { PlanReview } from "./PlanReview";
import { PreviewChecks, Readiness, useReadiness } from "./Readiness";

function hasLocalReview(plan: PlanRow | Plan) {
  return (
    plan.state === "running" &&
    plan.delivery === "local" &&
    combined(plan.workflow) &&
    ("items" in plan
      ? plan.items.some((item) => item.position > 0 && item.status === "review")
      : !!plan.ready_for_review)
  );
}

function rowSummary(plan: PlanRow) {
  if (plan.state === "completed" || plan.state === "discarded")
    return labels[plan.state];
  if (!canAssign(plan) && hasLocalReview(plan))
    return "Chờ duyệt cuối · Run " + labels[plan.run_state].toLowerCase();
  if (!canAssign(plan)) return "Run · " + labels[plan.run_state];
  if (plan.questions) return plan.questions + " câu hỏi";
  if (plan.blocked_reason) return "Tạm ngừng giao";
  if (plan.state === "review") return "Chờ duyệt kế hoạch";
  if (plan.failed) return plan.failed + " việc cần xử lý";
  if (plan.ready_for_review)
    return combined(plan.workflow)
      ? "Chờ duyệt cuối"
      : plan.ready_for_review + " việc chờ duyệt";
  if (plan.run_state !== "running") return "Run · " + labels[plan.run_state];
  if (plan.state === "planning" && plan.planner_status === "assigned")
    return "Đã giao Planner";
  return labels[plan.state];
}
export function PlanList({
  rows,
  open,
}: {
  rows: PlanRow[];
  open: (id: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  if (!rows.length) return null;
  const priority = (p: PlanRow) =>
    closedRun(p) && !hasLocalReview(p)
      ? 3
      : p.questions
        ? 0
        : p.state === "review" || p.blocked_reason || p.ready_for_review
          ? 1
          : p.state === "completed" || p.state === "discarded"
            ? 3
            : 2;
  const ordered = [...rows].sort((a, b) => priority(a) - priority(b));
  return (
    <section aria-label="Việc lớn" className="plan-list">
      <header>
        <h2>Việc lớn</h2>
        {ordered.length > 3 && (
          <button
            className="text-button"
            aria-expanded={expanded}
            onClick={() => setExpanded(!expanded)}
          >
            {expanded ? "Thu gọn" : "Xem tất cả (" + ordered.length + ")"}
          </button>
        )}
      </header>
      {ordered.slice(0, expanded ? undefined : 3).map((row) => (
        <button
          key={row.id}
          className="plan-link"
          onClickCapture={focusAttemptTrigger}
          onClick={() => open(row.id)}
        >
          <span>{row.goal}</span>
          {row.total > 0 && (
            <small>
              {row.done}/{row.total} đã nghiệm thu
              {!!row.staged &&
                ` · ${row.staged} ${row.workflow === "parallel" ? "đã qua Tester" : "đã ghép tạm"}`}
            </small>
          )}
          <strong
            className={
              priority(row) < 2 ? "warning" : row.failed ? "error" : ""
            }
          >
            {rowSummary(row)} <span aria-hidden="true">›</span>
          </strong>
        </button>
      ))}
    </section>
  );
}

type ReadProps = {
  id: string;
  project: Project;
  observed: number;
  refresh?: () => Promise<void>;
  close: () => void;
  inspect: (id: string) => void;
  onAnswer: (id: string) => void;
  runs?: RunRecord[];
  refreshRuns?: () => Promise<void>;
  questionId?: string;
  runLabel?: string;
};

type Props = ReadProps & {
  selected: RunRecord | null;
  runs: RunRecord[];
  maxWorkers: number;
  refresh: () => Promise<void>;
  refreshRuns: () => Promise<void>;
  open: (id: string) => void;
};

const canPlan = (r: RunRecord) =>
  r.runtime !== "checks" &&
  !["blocked", "failed", "stopped", "stopping"].includes(r.state) &&
  r.desired_state !== "stopped";
function runName(run: RunRecord) {
  return [
    run.name,
    runtimeName(run.runtime),
    run.mgy_profile ? profileLabel(run.mgy_profile) : null,
    run.model,
  ]
    .filter(Boolean)
    .join(" · ");
}
function Goal({
  project,
  selected,
  runs,
  maxWorkers,
  refreshRuns,
  refresh,
  open,
  close,
}: Props) {
  const [creating, create] = useState(false),
    [value, setValue] = useState(""),
    [key] = useState(() => crypto.randomUUID());
  const [id, choose] = useState(
    selected && canPlan(selected) ? selected.id : "",
  );
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const options = runs.filter(canPlan);
  const run = options.find((r) => r.id === id);
  const preview = useReadiness(project, run);
  if (creating)
    return (
      <RunForm
        project={project}
        maxWorkers={maxWorkers}
        close={() => create(false)}
        saved={async (r) => {
          await refreshRuns();
          choose(r.id);
        }}
      />
    );
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!run || busy || !value.trim()) return;
    setBusy(true);
    setError("");
    try {
      const plan = await api<Plan>("/projects/" + project.id + "/plans", {
        run_id: run.id,
        goal: value.trim(),
        expected_base_sha: preview.data?.git.mirror_sha,
        idempotency_key: key,
      });
      open(plan.id);
      void refresh();
    } catch (e) {
      setBusy(false);
      setError(String(e));
    }
  }
  return (
    <Modal title="Giao việc lớn" close={close}>
      <form className="form" onSubmit={submit}>
        <p>
          Planner sẽ đọc repo <b>{project.name}</b>, hỏi bạn nếu cần và đề xuất
          các bước. Bạn duyệt kế hoạch trước khi Factory giao việc.
        </p>
        <label>
          Mục tiêu
          <textarea
            required
            autoFocus
            value={value}
            rows={5}
            onChange={(e) => setValue(e.target.value)}
            maxLength={6000}
            placeholder="Ví dụ, thêm chức năng nhập hóa đơn từ CSV, báo lỗi theo từng dòng và kiểm tra trùng lặp."
          />
        </label>
        <label>
          Run phân tích và thực thi
          <select
            value={run?.id ?? ""}
            required
            onChange={(e) => choose(e.target.value)}
          >
            <option value="">Chọn run dùng agent</option>
            {options.map((r) => (
              <option key={r.id} value={r.id}>
                {runName(r)} · {labels[r.state] ?? r.state}
              </option>
            ))}
          </select>
        </label>
        <div className="plan-actions">
          <button type="button" onClick={() => create(true)}>
            Tạo run mới
          </button>
          {run ? (
            <small>
              {run.workers} slot ·{" "}
              {run.delivery === "local" ? "Mirror nội bộ" : "Gitea PR"} ·{" "}
              {labels[run.state]}
            </small>
          ) : (
            <small>Chọn run có Codex hoặc Antigravity.</small>
          )}
        </div>
        <Readiness state={preview} />
        {run && <GoalEstimate project={project.id} run={run.id} />}
        {run && (
          <PreviewChecks project={project.id} run={run.id} goal={value} />
        )}
        <small>
          Lượt phân tích chỉ đọc và có sử dụng token. Không nhập mật khẩu, token
          hay khóa truy cập.
        </small>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        <button className="primary" disabled={busy || !run || !value.trim()}>
          {busy
            ? "Đang gửi…"
            : run && run.state !== "running"
              ? "Xếp hàng phân tích"
              : "Phân tích repo"}
        </button>
      </form>
    </Modal>
  );
}

function PlanUsage({ usage }: { usage: Plan["usage"] }) {
  return (
    <small>
      {usage.attempts} lượt ·{" "}
      {usage.tokens == null ? (
        "Chưa có số liệu token"
      ) : (
        <>
          {usage.tokens.toLocaleString("vi-VN")} token ·{" "}
          {usage.cached == null ? (
            "Chưa có số liệu cache"
          ) : (
            <>
              Đọc từ cache {usage.cached.toLocaleString("vi-VN")}
              {usage.partial_cache ? " (một phần)" : ""}
            </>
          )}
        </>
      )}
      {usage.partial && " · Số liệu chưa đủ"}
    </small>
  );
}

export function ReadPlan({
  project,
  id,
  runs,
  observed,
  inspect,
  close,
  refresh,
  refreshRuns,
  onAnswer,
  questionId,
  runLabel,
}: ReadProps) {
  const path = "/projects/" + project.id + "/plans/" + id;
  const current = useObserved<Plan>(path, observed);
  const plan = current.data;
  const run = runs?.find((r) => r.id === plan?.run_id);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const body = useRef<HTMLDivElement>(null);
  const planner = plan?.items[0];
  useEffect(() => {
    if (error || current.error)
      body.current?.closest("dialog")?.scrollTo({ top: 0 });
  }, [error, current.error]);
  const edit = project.role !== "viewer";
  const canStart =
    run &&
    edit &&
    ["draft", "paused"].includes(run.state) &&
    run.desired_state !== "running";
  async function command(endpoint: string, body: unknown) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      if (endpoint === "start" && run) {
        await api("/projects/" + project.id + "/runs/" + run.id + "/commands", {
          action: run.state === "draft" ? "start" : "resume",
          version: run.version,
          idempotency_key: crypto.randomUUID(),
        });
        await refreshRuns?.();
      } else if (endpoint === "answers") {
        const answer = body as { attempt_id: string; answer: string };
        const updated = await api<Plan>(path + "/answers", answer);
        current.reload(updated);
        onAnswer(answer.attempt_id);
        await refresh?.();
        return;
      } else {
        await api(path + "/" + endpoint, body);
      }
      current.reload(await api<Plan>(path));
      await refresh?.();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title="Kế hoạch công việc" close={close}>
      <div ref={body} className="detail plan-body">
        {(error || current.error) && (
          <div className="banner error" role="alert">
            {error || current.error}
            <button
              onClick={() => {
                setError("");
                current.reload();
              }}
            >
              Tải lại
            </button>
          </div>
        )}
        {!plan && !current.error && (
          <small role="status">Đang tải kế hoạch…</small>
        )}
        {plan && planner && (
          <>
            <div className="plan-context">
              <small>
                {project.name} ·{" "}
                {run ? runName(run) : runLabel || "Run " + short(plan.run_id)} ·{" "}
                {date(plan.created_at)}
              </small>
              <h3>{plan.goal}</h3>
              <div className="plan-actions">
                <Badge status={planner.status} />
                <small>
                  Planner · Chỉ đọc
                  {planner.base_sha ? " · " + short(planner.base_sha) : ""}
                </small>
                {planner.attempt_id && (
                  <button
                    className="text-button"
                    onClick={() => inspect(planner.attempt_id!)}
                  >
                    Xem lượt Planner
                  </button>
                )}
              </div>
              <PlanUsage usage={plan.usage} />
            </div>
            {plan.run_state !== "running" && (
              <div className="plan-actions banner">
                <span>
                  Run · {labels[plan.run_state] ?? plan.run_state}
                  {run?.reason ? " · " + run.reason : ""}
                  {closedRun(plan) &&
                    !["completed", "discarded"].includes(plan.state) &&
                    (hasLocalReview(plan)
                      ? " · Bản ghép đang chờ duyệt cuối. Mở “Xem bản ghép cuối” để kiểm tra và nghiệm thu trong mirror."
                      : " · Muốn phân tích lại mục tiêu này, hãy giao việc lớn trên run mới.")}
                </span>
                {run && canStart && canAssign(plan) && (
                  <button
                    disabled={busy}
                    onClick={() => void command("start", {})}
                  >
                    {run.state === "draft" ? "Start run" : "Tiếp tục run"}
                  </button>
                )}
              </div>
            )}
            {canAssign(plan) && plan.blocked_reason && (
              <div className="banner warning">
                <p>Đang chờ người có quyền giao việc. {plan.blocked_reason}</p>
                {edit && (
                  <button
                    disabled={busy}
                    onClick={() => void command("resume", {})}
                  >
                    Tiếp quản việc giao task
                  </button>
                )}
              </div>
            )}
            {canAssign(plan) && plan.state === "planning" && (
              <p role="status">
                {planner.status === "question"
                  ? "Planner cần bạn xác nhận trước khi chia việc."
                  : planner.status === "assigned"
                    ? "Đã xếp hàng. Planner sẽ đọc code khi run hoạt động và có slot trống."
                    : planner.status === "running"
                      ? "Đang đọc repo và tìm các bước có thể thực hiện độc lập…"
                      : "Mở lượt Planner để xem nguyên nhân và thử lại."}
              </p>
            )}
            <PlanReview
              plan={plan}
              project={project}
              busy={busy}
              act={command}
              inspect={inspect}
              questionId={questionId}
              observed={observed}
              onRepairResolved={(id) => {
                onAnswer(id);
                current.reload();
                void refresh?.();
              }}
            />
          </>
        )}
      </div>
    </Modal>
  );
}
export function PlanDialog(props: Props) {
  return props.id === "new" ? <Goal {...props} /> : <ReadPlan {...props} />;
}
