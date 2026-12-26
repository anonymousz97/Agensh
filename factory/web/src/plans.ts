export type Step = {
  title: string;
  description: string;
  criteria: string;
  role: string | null;
  depends_on: number[];
};

export type Exchange = {
  attempt_id: string;
  asked_at: number;
  question: string;
  answer?: string;
  answered_by?: string;
  answered_at?: number;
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
};

type PlanBase = {
  id: string;
  run_id: string;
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
  questions: number;
  failed: number;
  planner_status: string;
};
export type Plan = PlanBase & {
  proposal_id: string | null;
  summary: string | null;
  steps: Step[];
  items: PlanItem[];
  created_by: string;
  approved_by: string | null;
  dispatch_by: string | null;
  mirror_sha?: string;
};
export type PlanAction = (suffix: string, body: unknown) => Promise<void>;
