import { createPortal } from "react-dom";
import { roleNames } from "./agents";
import { Icon, focusAttemptTrigger, short } from "./components";
import { PlanList } from "./WorkPlans";
import { useObserved } from "./useObserved";
import type { Capacity, Progress, Task } from "./types";
import type { ViewProps } from "./Views";

type ContextProps = Pick<
  ViewProps,
  "project" | "data" | "run" | "inspect" | "openPlan" | "system"
> & {
  outlet: HTMLElement;
  summary?: Progress | null;
  tab: string;
  stale: boolean;
};

function GoalProgress({ value }: { value?: Progress | null }) {
  const percent = value?.total
    ? Math.round((value.accepted / value.total) * 100)
    : null;
  return (
    <a
      className="context-progress"
      title="Mở báo cáo nghiệm thu"
      href="#/progress"
    >
      <span>
        Đã nghiệm thu{" "}
        <strong>{value ? value.accepted + " / " + value.total : "—"}</strong>
      </span>
      <span aria-hidden="true" className="goal-track">
        {percent != null && <i style={{ width: percent + "%" }} />}
      </span>
    </a>
  );
}

const slotState = { active: "Đang chạy", unknown: "Chưa rõ", stale: "Quá hạn" };
function Workers({
  value,
  tasks,
  inspect,
  scoped,
}: {
  scoped: boolean;
  value?: Capacity | null;
  tasks: Task[];
  inspect: ViewProps["inspect"];
}) {
  return (
    <section
      className="context-workers"
      aria-label="Worker trong phạm vi hiện tại"
    >
      <div className="context-caption">
        <span>{scoped ? "Worker trong run" : "Worker"}</span>
        <a href="#/sessions" title="Lịch sử phiên" aria-label="Lịch sử phiên">
          <Icon name="arrow" />
        </a>
      </div>
      {!value ? (
        <p className="context-note">Chưa có dữ liệu phiên</p>
      ) : !value.slots.length ? (
        <p className="context-note">
          {value.online ? "Chưa có lượt đang chạy" : "Chưa kết nối worker"}
        </p>
      ) : (
        value.slots.slice(0, 5).map((slot) => {
          const attempt = tasks.find(
            (t) => t.delivery?.id === slot.id,
          )?.delivery;
          const role = attempt?.agent_role;
          const name =
            (role && roleNames[role]) || "Slot " + (slot.number ?? "—");
          return (
            <button
              key={slot.id}
              className="agent-row"
              title={slot.id}
              onClickCapture={focusAttemptTrigger}
              onClick={() => inspect(slot.id)}
            >
              <span className="agent-glyph" aria-hidden="true">
                <Icon name="agents" />
              </span>
              <span>
                <b>{name}</b>
                <small>
                  {slotState[slot.health]}
                  {slot.generation && " · #" + short(slot.generation)}
                </small>
              </span>
              <span
                className={"worker-activity " + slot.health}
                aria-label={slotState[slot.health]}
                role="img"
                title={slotState[slot.health]}
              />
            </button>
          );
        })
      )}
      {value && (value.slots.length > 5 || value.truncated) && (
        <a href="#/sessions" className="more-workers">
          Xem các phiên khác
        </a>
      )}
    </section>
  );
}

export function WorkspaceContext({
  outlet,
  summary,
  tab,
  data,
  project,
  run,
  inspect,
  openPlan,
  system,
  stale,
}: ContextProps) {
  const root = "/projects/" + project.id;
  const scope = run ? "?run_id=" + run.id : "";
  const tick = system?.observed_at ?? 0;
  const capacity = useObserved<Capacity>(
    tab === "sessions" ? "" : root + "/capacity" + scope,
    tick,
  );
  return createPortal(
    <>
      <div className="context-caption">{run ? "Trong run" : "Toàn dự án"}</div>
      <GoalProgress value={stale ? null : summary} />
      {tab === "tasks" && (
        <section className="context-goals" aria-label="Mục tiêu">
          <div className="context-caption">
            <span>{run ? "Mục tiêu trong run" : "Mục tiêu"}</span>
            {project.role !== "viewer" && (
              <button
                className="icon-button"
                title="Thêm mục tiêu"
                aria-label="Thêm mục tiêu"
                onClick={() => openPlan("new")}
              >
                <Icon name="plus" />
              </button>
            )}
          </div>
          {data.plans?.length ? (
            <PlanList rows={data.plans} open={openPlan} />
          ) : (
            <p className="context-note">
              {stale || !data.plans
                ? "Chưa có dữ liệu mục tiêu"
                : "Chưa có kế hoạch"}
            </p>
          )}
        </section>
      )}
      <Workers
        scoped={!!run}
        value={stale ? null : (data.capacity ?? capacity.data)}
        tasks={data.tasks}
        inspect={inspect}
      />
      <div className="context-scope">
        <a href="#/git" title="Mở lịch sử nhánh">
          <Icon name="git" />
          {project.require_pr ? "Bàn giao qua PR" : "Mirror riêng"}
        </a>
        <a href="#/agents" title="Quản lý cấu hình agent">
          <Icon name="agents" />
          Hồ sơ agent
        </a>
      </div>
    </>,
    outlet,
  );
}
