import type { Repair, RunRecord } from "./types";

export type Step = {
  title: string;
  description: string;
  criteria: string;
  role: string | null;
  depends_on: number[];
};

export function combined(workflow: RunRecord["workflow"]) {
  return workflow === "integrated" || workflow === "parallel";
}

export function integrationInputs(
  workflow: RunRecord["workflow"],
  steps: Step[],
) {
  if (workflow !== "parallel") return [];
  const used = new Set(steps.flatMap((step) => step.depends_on));
  const leaves = steps.map((_, i) => i + 1).filter((n) => !used.has(n));
  return leaves.length > 1 ? leaves : [];
}

export type Exchange = {
  attempt_id: string;
  asked_at: number;
  question: string;
  answer?: string;
  answered_by?: string;
  answered_at?: number;
  kind?: "repair" | "integration";
};

export type PlanItem = {
  id: string;
  position: number;
  title: string;
  attempt_id: string | null;
  base_sha: string | null;
  head_sha: string | null;
  status: string;
  dependencies: string[];
  dialogue: Exchange[];
  repair?: Repair | null;
  phase?: string | null;
  can_route_repair?: boolean;
  can_reverify?: boolean;
};

export type PendingQuestion = {
  attempt_id: string;
  project_id: string;
  plan_id: string | null;
  run_name: string | null;
  title: string;
  step: number | null;
  asked_at: number;
  kind?: "repair" | "clarify" | "integration";
  task_id?: string;
};

export function pendingExchange(item: PlanItem) {
  const latest = item.dialogue.at(-1);
  if (
    item.status === "question" &&
    latest &&
    latest.attempt_id === item.attempt_id &&
    !("answer" in latest)
  )
    return latest;
}

type PlanBase = {
  id: string;
  run_id: string;
  run_state: string;
  delivery?: RunRecord["delivery"];
  workflow?: RunRecord["workflow"];
  project_id: string;
  goal: string;
  state: "planning" | "review" | "running" | "completed" | "discarded";
  created_at: number;
  approved_at: number | null;
  blocked_reason: string | null;
};

export type PlanRow = PlanBase & {
  total: number;
  done: number;
  staged?: number;
  ready_for_review?: number;
  questions: number;
  failed: number;
  planner_status: string;
};
export type Plan = PlanBase & {
  repair_integration?: boolean;
  repair_readers?: string[];
  proposal_id: string | null;
  summary: string | null;
  steps: Step[];
  items: PlanItem[];
  usage: {
    attempts: number;
    tokens: number | null;
    cached: number | null;
    partial: boolean;
    partial_cache: boolean;
  };
  created_by: string;
  approved_by: string | null;
  dispatch_by: string | null;
  mirror_sha?: string;
};
export const closedRun = (plan: PlanBase) =>
  ["stopping", "stopped", "failed"].includes(plan.run_state);
export const canAssign = (plan: PlanBase) =>
  !closedRun(plan) && plan.run_state !== "blocked";
export type PlanAction = (suffix: string, body: unknown) => Promise<void>;
