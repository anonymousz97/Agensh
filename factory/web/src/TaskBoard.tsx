import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type PointerEvent,
} from "react";
import { roleNames } from "./agents";
import { awaitingTester } from "./AttemptRecovery";
import { readLocal, writeLocal } from "./browserState";
import {
  focusAttemptTrigger,
  Icon,
  initial,
  labels,
  short,
} from "./components";
import type { Task } from "./types";
import type { ViewProps } from "./Views";
import "./board.css";

type Props = Pick<
  ViewProps,
  "project" | "run" | "inspect" | "edit" | "openPlan"
> & {
  tasks: Task[];
  onDetails: (task: Task) => void;
  onCreate?: () => void;
};

const vacant = {
  waiting: ["tray", "Chưa có việc chờ"],
  active: ["sessions", "Chưa có việc đang làm"],
  review: ["search", "Chưa có việc cần duyệt"],
  done: ["check", "Chưa có việc hoàn tất"],
};

const lanes = [
  ["waiting", "Chờ xử lý"],
  ["active", "Đang làm"],
  ["review", "Cần duyệt"],
  ["done", "Hoàn tất"],
] as const;
type Lane = (typeof lanes)[number][0];

function laneFor(task: Task): Lane {
  switch (task.status) {
    case "done":
      return "done";
    case "unverified":
    case "review":
      return "review";
    case "assigned":
    case "running":
    case "staged":
      return "active";
    default:
      return "waiting";
  }
}

function stateOf(task: Task) {
  if (awaitingTester(task.delivery, task)) return labels.tester_pending;
  if (task.status === "failed" && task.delivery?.status === "rejected")
    return labels.rejected;
  if (task.status === "backlog" && task.blocked_by?.length)
    return "Chờ phụ thuộc";
  if (task.status === "ready") return "Sẵn sàng";
  return labels[task.status] ?? task.status;
}

function LaneMark({ lane }: { lane: Lane }) {
  return (
    <svg
      className="board-lane-mark"
      width="16"
      height="16"
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      aria-hidden="true"
    >
      <circle
        cx="10"
        cy="10"
        r="7.5"
        strokeDasharray={lane === "waiting" ? "3.55 2.34" : undefined}
      />
      {lane === "active" && (
        <path
          d="M10 4.8a5.2 5.2 0 0 1 0 10.4z"
          fill="currentColor"
          stroke="none"
        />
      )}
      {lane === "review" && (
        <path
          d="M10 5.8V10l3 1.9"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      )}
      {lane === "done" && (
        <path
          d="m6.6 10 2.3 2.4 4.7-5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      )}
    </svg>
  );
}

const priorities: Record<string, string> = {
  low: "Thấp",
  normal: "Bình thường",
  high: "Cao",
  urgent: "Khẩn cấp",
};
function Priority({ priority }: { priority: string }) {
  const label = "Ưu tiên · " + (priorities[priority] ?? priority);
  return (
    <svg
      className="board-priority"
      role="img"
      aria-label={label}
      width="14"
      height="14"
      viewBox="0 0 14 14"
      fill="currentColor"
      data-priority={priority}
    >
      <title>{label}</title>
      {priority === "urgent" ? (
        <path d="M6 2h2v6H6zm0 8h2v2H6z" />
      ) : (
        [4, 7, 10].map((height, index) => (
          <rect
            key={height}
            x={1 + 4.7 * index}
            y={12 - height}
            width="2.6"
            height={height}
            rx=".8"
            opacity={
              index > ["low", "normal", "high"].indexOf(priority) ? 0.35 : 1
            }
          />
        ))
      )}
    </svg>
  );
}

function Assignee({ task }: { task: Task }) {
  const attempt = task.delivery;
  const role =
    attempt?.agent_role || task.assignment?.agent_role || task.agent?.role;
  const name =
    attempt?.runtime === "sync"
      ? "Đồng bộ"
      : attempt?.runtime === "checks"
        ? "Kiểm tra"
        : role
          ? (roleNames[role] ?? role)
          : "";
  const preview =
    !!name &&
    !attempt?.agent_role &&
    !["checks", "sync"].includes(attempt?.runtime ?? "");
  const label = name ? (preview ? "Dự kiến · " : "") + name : "Chưa giao";
  return (
    <span className="board-person" title={label} data-preview={preview}>
      {name ? (
        <span className="board-initial" aria-hidden="true">
          {initial(name)}
        </span>
      ) : (
        <svg
          width="16"
          height="16"
          viewBox="0 0 18 18"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.35"
          aria-hidden="true"
        >
          <circle cx="9" cy="6" r="3" />
          <path
            d="M3.5 15c.3-2.8 2.4-4.1 5.5-4.1s5.2 1.3 5.5 4.1"
            strokeLinecap="round"
          />
        </svg>
      )}
      <span className="board-assignee-label">
        {preview && <span>Dự kiến</span>}
        {name || label}
      </span>
    </span>
  );
}

// These are receipts or dependencies, never an estimate of work completed.
function evidence(task: Task) {
  const attempt = task.delivery;
  if (
    attempt?.head_sha &&
    attempt.checks?.length &&
    attempt.checks.every(
      (c) => c.head_sha === attempt.head_sha && Number.isInteger(c.exit_code),
    )
  ) {
    return {
      icon: "check",
      label: "Kiểm tra đạt",
      value: attempt.checks.filter((c) => c.exit_code === 0).length,
      total: attempt.checks.length,
    };
  }
  if (task.dependencies.length && task.blocked_by) {
    return {
      icon: "link",
      label: "Phụ thuộc đã đáp ứng",
      value: task.dependencies.length - task.blocked_by.length,
      total: task.dependencies.length,
    };
  }
}

function CardFace({ task }: { task: Task }) {
  const state = stateOf(task);
  const note = !(
    ["backlog", "running", "review", "done"].includes(task.status) &&
    !task.blocked_by?.length
  );
  const proof = evidence(task);
  const report = proof && proof.label + " · " + proof.value + "/" + proof.total;
  return (
    <>
      <span className="board-meta">
        <Priority priority={task.priority} />
        <span className="board-code">#{short(task.id)}</span>
        {note && (
          <span className="board-state" title={state}>
            {state}
          </span>
        )}
      </span>
      <span className="board-title">
        {task.delivery?.sync_run_name ?? task.title}
      </span>
      <span className="board-footer">
        <Assignee task={task} />
        {proof && (
          <span className="board-proof" title={report}>
            <span>
              <Icon name={proof.icon} />
              {proof.value}/{proof.total}
            </span>
            <span
              role="meter"
              aria-label={proof.label}
              aria-valuenow={proof.value}
              aria-valuemin={0}
              aria-valuemax={proof.total}
              className="board-track"
            >
              <span
                style={{ width: (100 * proof.value) / proof.total + "%" }}
              />
            </span>
          </span>
        )}
      </span>
    </>
  );
}

// Only local, opaque preferences. Reorder slots belonging to this page/filter,
// preserving both hidden tasks and the server's placement of newly seen IDs.
function preference(key: string): string[] {
  try {
    const ids: unknown = JSON.parse(readLocal(key) ?? "[]");
    if (
      Array.isArray(ids) &&
      ids.length <= 2000 &&
      ids.every((id) => typeof id === "string" && /^[\w-]{1,64}$/.test(id))
    )
      return Array.from(new Set(ids));
  } catch {
    /* Ignore a malformed browser preference. */
  }
  return [];
}
function ordered(items: Task[], order: string[]) {
  const visible = new Map(items.map((t) => [t.id, t]));
  const pinned = order.filter((id) => visible.has(id));
  const known = new Set(pinned);
  let cursor = 0;
  return items.map((t) =>
    known.has(t.id) ? visible.get(pinned[cursor++])! : t,
  );
}

function saveOrder(current: string[], visible: string[]) {
  const ids = new Set(visible);
  let cursor = 0;
  const result = current.map((id) => (ids.has(id) ? visible[cursor++] : id));
  result.push(...visible.slice(cursor));
  return result.length <= 2000
    ? result
    : [
        ...result.filter((id) => !ids.has(id)).slice(-(2000 - visible.length)),
        ...visible,
      ];
}

type Gesture = {
  pointer: number;
  card: HTMLElement;
  capture: HTMLElement;
  x: number;
  y: number;
  startX: number;
  startY: number;
  ghost?: HTMLElement;
  mark?: HTMLElement;
  frame?: number;
};

function clearDrag(drag: Gesture) {
  if (drag.frame !== undefined) cancelAnimationFrame(drag.frame);
  drag.mark?.removeAttribute("data-board-drop");
  drag.card.removeAttribute("data-board-moving");
  drag.ghost?.remove();
  if (drag.capture.hasPointerCapture(drag.pointer))
    drag.capture.releasePointerCapture(drag.pointer);
}

// Displacement samples for an underdamped spring, from release to rest.
const spring = Array.from({ length: 25 }, (_, i) => {
  const t = i / 24;
  return i === 24
    ? 0
    : Math.exp(-7 * t) * (Math.cos(9 * t) + (7 / 9) * Math.sin(9 * t));
});

function settle(card: HTMLElement, previous: DOMRect) {
  if (
    !card.isConnected ||
    matchMedia("(prefers-reduced-motion: reduce)").matches
  )
    return;
  const rect = card.getBoundingClientRect();
  const dx = previous.left - rect.left,
    dy = previous.top - rect.top;
  card.animate(
    spring.map((f) => ({
      transform:
        "translate(" + dx * f + "px," + dy * f + "px) rotate(" + 2 * f + "deg)",
    })),
    { duration: 380 },
  );
}

function destination(drag: Gesture) {
  const card = drag.card;
  const lane = document
    .elementFromPoint(drag.x, drag.y)
    ?.closest<HTMLElement>(".board-lane");
  if (!lane || !card.closest(".task-board")?.contains(lane)) return;
  if (!lane.contains(card)) return { target: lane, at: -1 };
  const list = card.parentElement!;
  const nodes = Array.from(list.children) as HTMLElement[];
  const slot = nodes.findIndex(
    (el) => el.getBoundingClientRect().bottom > drag.y,
  );
  const at = slot === -1 ? nodes.length - 1 : slot;
  return { target: nodes[at], at };
}

function track(drag: Gesture) {
  drag.frame = undefined;
  if (!drag.ghost) return;
  const board = drag.card.closest<HTMLElement>(".task-board")!;
  const list = drag.card.parentElement!;
  const x = board.getBoundingClientRect(),
    y = list.getBoundingClientRect();
  const step = (p: number, lo: number, hi: number) =>
    p < lo + 24 ? -6 : p > hi - 24 ? 6 : 0;
  const left = board.scrollLeft;
  const top = list.scrollTop;
  board.scrollLeft += step(drag.x, x.left, x.right);
  if (drag.x >= y.left && drag.x <= y.right)
    list.scrollTop += step(drag.y, y.top, y.bottom);
  const drop = destination(drag);
  if (drag.mark !== drop?.target) drag.mark?.removeAttribute("data-board-drop");
  drag.mark = drop?.target;
  if (drop && drop.target !== drag.card)
    drop.target.dataset.boardDrop =
      drop.at < 0
        ? "other"
        : drop.at > Array.from(list.children).indexOf(drag.card)
          ? "after"
          : "before";
  drag.ghost.style.translate =
    drag.x - drag.startX + "px " + (drag.y - drag.startY) + "px";
  // No layout work while the pointer rests, except to keep autoscrolling.
  if (board.scrollLeft !== left || list.scrollTop !== top)
    drag.frame = requestAnimationFrame(() => track(drag));
}

function CardAction({
  task,
  project,
  edit,
  openPlan,
  inspect,
}: Pick<Props, "project" | "edit" | "openPlan" | "inspect"> & { task: Task }) {
  const attempt = task.delivery;
  const editable =
    !attempt &&
    project.role !== "viewer" &&
    !task.plan_id &&
    ["backlog", "ready"].includes(task.status);
  const action = task.plan_id
    ? "Xem kế hoạch"
    : attempt
      ? "Xem lượt chạy"
      : editable
        ? "Sửa công việc"
        : "";
  if (!action) return null;
  return (
    <button
      type="button"
      className="board-jump"
      aria-label={action + " · " + task.title}
      title={action}
      onClick={(e) => {
        focusAttemptTrigger(e);
        if (task.plan_id) openPlan(task.plan_id);
        else if (attempt) inspect({ ...attempt, task_title: task.title });
        else if (editable) edit(task);
      }}
    >
      <svg
        width="14"
        height="14"
        viewBox="0 0 16 16"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.45"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path
          d={
            editable
              ? "M10.6 3.5 12.5 1.6 14.4 3.5 5.6 12.3 2 14l1.7-3.6 6.9-6.9Zm-.8.8 1.9 1.9"
              : "M4 12 12 4M5.5 4H12v6.5"
          }
        />
      </svg>
    </button>
  );
}

function confirmationLane(
  task: Task,
  project: Props["project"],
): Lane | undefined {
  if (
    project.role !== "viewer" &&
    ["backlog", "ready", "failed", "cancelled"].includes(task.status) &&
    !task.blocked_by?.length &&
    !task.plan_id &&
    task.delivery?.runtime !== "sync"
  )
    return "active";
  if (task.status === "review" && project.role === "owner") return "done";
}

function OrderControl({
  confirm,
  title,
  index,
  count,
  hint,
  move,
  open,
  toggle,
}: {
  confirm?: () => void;
  title: string;
  index: number;
  count: number;
  hint: string;
  move: (from: number, to: number) => void;
  open: boolean;
  toggle: () => void;
}) {
  const sortable = count > 1;
  if (!sortable && !confirm) return null;
  return (
    <>
      <button
        type="button"
        className="board-grip"
        aria-label={(sortable ? "Sắp xếp " : "Mở thao tác · ") + title}
        aria-expanded={sortable ? open : undefined}
        aria-describedby={sortable ? hint : undefined}
        title={
          sortable
            ? "Kéo để sắp xếp hoặc dùng ⌥ ↑ / ↓"
            : "Kéo sang cột khác để mở xác nhận"
        }
        onClick={(e) => {
          focusAttemptTrigger(e);
          if (sortable) toggle();
          else confirm?.();
        }}
      >
        <svg
          width="14"
          height="16"
          viewBox="0 0 14 16"
          fill="currentColor"
          aria-hidden="true"
        >
          {[3, 8, 13].map((y) => (
            <g key={y}>
              <circle cx="4.5" cy={y} r="1.25" />
              <circle cx="9.5" cy={y} r="1.25" />
            </g>
          ))}
        </svg>
      </button>
      {sortable && open && (
        <span
          className="board-order"
          role="group"
          aria-label="Vị trí trong cột"
          // In WebKit a pointer press blurs the grip before the button click.
          // Keep focus within the card so the menu survives through release.
          onMouseDown={(event) => event.preventDefault()}
        >
          {[-1, 1].map((delta) => (
            <button
              key={delta}
              type="button"
              disabled={index + delta < 0 || index + delta >= count}
              aria-label={delta < 0 ? "Di chuyển lên" : "Di chuyển xuống"}
              onClick={(e) => {
                e.currentTarget
                  .closest(".board-card")
                  ?.querySelector<HTMLElement>(".board-grip")
                  ?.focus();
                move(index, index + delta);
              }}
            >
              <svg
                width="14"
                height="14"
                viewBox="0 0 16 16"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.6"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d={delta < 0 ? "m3 10 5-5 5 5" : "m3 6 5 5 5-5"} />
              </svg>
            </button>
          ))}
        </span>
      )}
    </>
  );
}

type ListProps = Props & { lane: Lane; announce: (message: string) => void };
function CardList({
  lane,
  project,
  run,
  tasks,
  onDetails,
  inspect,
  edit,
  openPlan,
  announce,
}: ListProps) {
  const key =
    "factory-board:" + project.id + ":" + (run?.id ?? "direct") + ":" + lane;
  const [order, setOrder] = useState(() => preference(key));
  const list = ordered(tasks, order);
  const [tools, setTools] = useState("");
  const ref = useRef<HTMLUListElement>(null);
  const current = useRef<Gesture | null>(null);
  const suppressClick = useRef(false);
  const hint = useId();
  const snapshot = list
    .map((t) => t.id + ":" + t.version + ":" + t.status)
    .join(",");

  function cancel() {
    const drag = current.current;
    if (!drag) return;
    current.current = null;
    clearDrag(drag);
  }

  // A background refresh can change a card or its lane during a gesture.
  useLayoutEffect(() => {
    window.addEventListener("blur", cancel);
    return () => {
      window.removeEventListener("blur", cancel);
      cancel();
    };
  }, [snapshot]);

  function move(from: number, to: number) {
    if (from === to || to < 0 || to >= list.length) return;
    const visible = list.map((t) => t.id);
    const [id] = visible.splice(from, 1);
    visible.splice(to, 0, id);
    const next = saveOrder(order, visible);
    setOrder(next);
    const saved = writeLocal(key, JSON.stringify(next));
    announce(
      "Đã chuyển đến vị trí " +
        (to + 1) +
        "/" +
        list.length +
        (saved ? "." : " · Không thể lưu trên thiết bị."),
    );
    const card = ref.current?.children[from] as HTMLElement;
    const focused = card?.contains(document.activeElement)
      ? (document.activeElement as HTMLElement)
      : null;
    requestAnimationFrame(() => {
      if (!card?.isConnected) return;
      if (document.activeElement === document.body)
        focused?.focus({ preventScroll: true });
      card.scrollIntoView({ block: "nearest", inline: "nearest" });
    });
  }

  function begin(event: PointerEvent<HTMLLIElement>) {
    if (current.current || !event.isPrimary || event.button !== 0) return;
    suppressClick.current = false;
    const capture = (event.target as Element).closest<HTMLElement>(
      ".board-grip,.board-face",
    );
    if (
      !capture ||
      (event.pointerType === "touch" && !capture.matches(".board-grip"))
    )
      return;
    capture.setPointerCapture(event.pointerId);
    current.current = {
      pointer: event.pointerId,
      card: event.currentTarget,
      capture,
      x: event.clientX,
      y: event.clientY,
      startX: event.clientX,
      startY: event.clientY,
    };
  }

  function dragTo(event: PointerEvent<HTMLLIElement>) {
    const drag = current.current;
    if (!drag || event.pointerId !== drag.pointer) return;
    drag.x = event.clientX;
    drag.y = event.clientY;
    if (
      !drag.ghost &&
      Math.hypot(drag.x - drag.startX, drag.y - drag.startY) > 5
    ) {
      suppressClick.current = true;
      drag.capture.focus({ preventScroll: true });
      setTools("");
      const rect = drag.card.getBoundingClientRect();
      const ghost = drag.card.cloneNode(true) as HTMLElement;
      ghost.inert = true;
      ghost.setAttribute("aria-hidden", "true");
      ghost.classList.add("board-floating");
      Object.assign(ghost.style, {
        left: rect.left + "px",
        top: rect.top + "px",
        width: rect.width + "px",
        height: rect.height + "px",
      });
      drag.card.dataset.boardMoving = "true";
      drag.ghost = ghost;
      document.body.appendChild(ghost);
      track(drag);
    } else if (drag.ghost && drag.frame === undefined) {
      drag.frame = requestAnimationFrame(() => track(drag));
    }
  }

  function release(
    event: PointerEvent<HTMLLIElement>,
    task: Task,
    from: number,
  ) {
    const drag = current.current;
    if (!drag || event.pointerId !== drag.pointer) return;
    if (!drag.ghost) return cancel();
    drag.x = event.clientX;
    drag.y = event.clientY;
    const previous = drag.ghost.getBoundingClientRect();
    const drop = destination(drag);
    cancel();
    if (drop && drop.at >= 0) move(from, drop.at);
    // A lane reflects server evidence. A cross-lane drop may only open
    // the existing confirmation UI, never dispatch a task or accept work.
    if (drop?.at === -1) {
      const target = drop.target.dataset.lane;
      if (target && target === confirmationLane(task, project)) {
        drag.capture.focus({ preventScroll: true });
        onDetails(task);
      } else
        announce(
          "Chỉ sắp xếp trong cùng cột. Trạng thái công việc vẫn giữ nguyên.",
        );
    }
    requestAnimationFrame(() => settle(drag.card, previous));
  }

  return (
    <>
      <ul ref={ref} className="board-stack">
        {list.map((task, index) => {
          const state = stateOf(task);
          return (
            <li
              key={task.id}
              className="board-card"
              data-status={task.status}
              onPointerDown={begin}
              onPointerMove={dragTo}
              onPointerUp={(e) => release(e, task, index)}
              onLostPointerCapture={cancel}
              onPointerCancel={cancel}
              onClickCapture={(e) => {
                if (suppressClick.current && e.detail > 0) {
                  e.preventDefault();
                  e.stopPropagation();
                  suppressClick.current = false;
                }
              }}
              onBlur={(e) => {
                if (!e.currentTarget.contains(e.relatedTarget)) setTools("");
              }}
              onKeyDown={(e) => {
                if (e.key === "Escape") {
                  cancel();
                  if (tools)
                    e.currentTarget
                      .querySelector<HTMLElement>(".board-grip")
                      ?.focus();
                  setTools("");
                }
                if (e.altKey && ["ArrowUp", "ArrowDown"].includes(e.key)) {
                  e.preventDefault();
                  cancel();
                  move(index, index + (e.key === "ArrowUp" ? -1 : 1));
                }
              }}
            >
              <button
                type="button"
                className="board-face"
                title={task.title + " · " + state}
                aria-description={state}
                aria-describedby={list.length > 1 ? hint : undefined}
                aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
                onClick={(e) => {
                  focusAttemptTrigger(e);
                  onDetails(task);
                }}
              >
                <CardFace task={task} />
              </button>
              <OrderControl
                confirm={
                  confirmationLane(task, project)
                    ? () => onDetails(task)
                    : undefined
                }
                title={task.title}
                index={index}
                count={list.length}
                hint={hint}
                move={move}
                open={tools === task.id}
                toggle={() => setTools(tools === task.id ? "" : task.id)}
              />
              <CardAction {...{ task, project, edit, openPlan, inspect }} />
            </li>
          );
        })}
      </ul>
      {list.length > 1 && (
        <span hidden id={hint}>
          Dùng Alt và phím lên hoặc xuống để sắp xếp trong cột.
        </span>
      )}
    </>
  );
}

export function TaskBoard(props: Props) {
  const [message, announce] = useState("");
  useEffect(() => {
    if (!message) return;
    const timer = window.setTimeout(() => announce(""), 2600);
    return () => window.clearTimeout(timer);
  }, [message]);
  return (
    <section className="task-board" aria-label="Bảng Kanban">
      {lanes.map(([lane, title]) => {
        const tasks = props.tasks.filter((task) => laneFor(task) === lane);
        return (
          <section
            className="board-lane"
            key={lane}
            data-lane={lane}
            aria-label={title}
          >
            <div className="board-heading">
              <LaneMark lane={lane} />
              <h2>{title}</h2>
              <span className="board-count" title="Số công việc trên trang này">
                {tasks.length}
              </span>
              {lane === "waiting" &&
                props.project.role !== "viewer" &&
                props.onCreate && (
                  <button
                    type="button"
                    title="Thêm vào cột chờ"
                    aria-label="Thêm vào cột chờ"
                    onClick={props.onCreate}
                  >
                    <Icon name="plus" />
                  </button>
                )}
            </div>
            {tasks.length ? (
              <CardList
                {...props}
                tasks={tasks}
                key={props.project.id + ":" + (props.run?.id ?? "")}
                lane={lane}
                announce={announce}
              />
            ) : (
              <div className="board-vacant">
                <Icon name={vacant[lane][0]} />
                <span>{vacant[lane][1]}</span>
              </div>
            )}
          </section>
        );
      })}
      <span className="board-status" role="status">
        {message}
      </span>
    </section>
  );
}
