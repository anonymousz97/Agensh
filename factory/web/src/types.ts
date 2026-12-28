import type {
  AgentSettings,
  TaskAgent,
  Assignment,
  AgentSnapshot,
} from "./agents";
export type Role = "viewer" | "operator" | "owner";
export type GitHubConfig = {
  remote: string;
  repo: string;
  draft_pr: boolean;
  required_checks: string[];
};
export type GitHubIdentity = {
  repo: string;
  login: string;
  repository_id: number;
  user_id: number;
};
export type GitHubEvidence = GitHubIdentity & {
  provider: "github";
  state: "unpublished" | "open" | "closed" | "merged";
  phase?: string;
  pull?: number;
  url?: string;
  draft?: boolean;
  commits?: number;
  required_checks: string[];
  approval_before_push?: boolean;
  approved?: boolean;
  sync_failed?: boolean;
  synced_at?: number;
  retry_at?: number;
  merged_sha?: string | null;
  merged_by?: number | null;
  checks?: {
    head_sha: string;
    state: "success" | "failure" | "pending" | "unknown" | "unavailable";
    gate: "local" | "pending" | "success" | "failure" | "unavailable";
    total: number | null;
    passed: number | null;
    optional_failures: number | null;
    missing: string[];
  };
  reviews?: {
    head_sha: string;
    state: "approved" | "pending" | "changes_requested";
    review_id?: number | null;
  };
};
export const deliveryNames = {
  local: "Mirror nội bộ",
  gitea: "PR Gitea",
  github: "PR GitHub",
};
export type Project = {
  id: string;
  name: string;
  role: Role;
  created_at: number;
  repository?: string;
  base_branch: string;
  require_pr: boolean;
  checks_revision?: string;
  affected_ci?: boolean;
  require_product_acceptance?: boolean;
  github_config?: GitHubConfig | null;
  checks?: string[][];
  setup?: string[][] | null;
  check_count: number;
};
export type Task = {
  accepted_attempt_id?: string | null;
  check_advice?: import("./Readiness").CheckAdvice;
  plan_id?: string | null;
  plan_step?: number | null;
  agent?: TaskAgent | null;
  assignment?: Assignment;
  id: string;
  title: string;
  description: string;
  criteria: string;
  status: string;
  version: number;
  priority: string;
  dependencies: string[];
  blocked_by?: string[];
  delivery?: Attempt | null;
  created_at: number;
};
export type Delivery = {
  state: string;
  external?: GitHubEvidence | null;
  sync_pending?: boolean;
  pull: number | null;
  issue: number | null;
  error: string | null;
  updated_at: number;
  base_sha: string;
  head_sha: string;
  base_checks: { head_sha: string; exit_code: number; source: string }[];
  can_approve: boolean;
  protected_paths: string[];
  receipt: {
    merge_sha?: string;
    phase: string;
    review_id?: number;
    pull?: number;
    integration_id?: string;
  } | null;
  decision: { actor: string; reason: string; at: number } | null;
};
export type Repair = {
  previous_id: string;
  source_id: string;
  base_sha: string;
  head_sha: string;
  round: number;
  continued: boolean;
};
export type Attempt = {
  checkpoint?:
    | {
        state: "unavailable";
        can_resume: false;
        reason: string;
      }
    | {
        state: string;
        delivery: "local" | "github";
        can_resume: boolean;
        version?: number;
        generation: string;
        base_sha: string;
        head_sha: string;
        created_at: number;
        total: number;
        completed: { index: number; exit_code: number }[];
        inputs: { source_id: string; base_sha: string; head_sha: string }[];
        reason?: string;
        next_id?: string | null;
      }
    | null;
  routing?: import("./Routing").RouteDecision | null;
  product_acceptance?: import("./ProductAcceptance").ProductReview | null;
  waiting?: { reason: string; reset_at?: number | null } | null;
  recovery?: {
    reason: "worker_restart" | "lost_ack";
    origin_id: string;
    previous_id: string;
    round: number;
  } | null;
  agent_role?: string | null;
  agent_profile?: AgentSnapshot | null;
  affected_ci?: import("./AffectedCI").AffectedReport | null;
  delivery?: Delivery | null;
  id: string;
  created_at: number;
  task_id: string;
  task_title?: string | null;
  plan_id?: string | null;
  run_name?: string | null;
  task_accepted?: boolean;
  lesson_ids?: string[];
  repair?: Repair | null;
  repair_waiting?: boolean;
  question_waiting?: boolean;
  can_revise?: boolean;
  retry_stage?: "qa" | "qa_fix" | "repair" | null;
  tester_handoff_sha?: string | null;
  retry_requires_fresh?: boolean;
  integrated_review?: boolean;
  independent_qa?: boolean;
  flow?: {
    kind: "revision" | "qa" | "qa_fix" | "stage" | "checkpoint";
    tester_id?: string;
    evidence_retry_id?: string;
    recheck_id?: string;
    writer_id?: string;
    finding_id?: string;
    source_id: string;
    head_sha: string;
    base_sha: string;
    round?: number;
    continued?: boolean;
    verdict?: "pass" | "fail" | "inconclusive" | "needs_checks";
  } | null;
  sync_run_name?: string | null;
  status: string;
  runtime: string;
  generation: string | null;
  run_id: string | null;
  native_session: string | null;
  telemetry_error: string | null;
  branch: string | null;
  base_sha: string | null;
  source_sha: string | null;
  head_sha: string | null;
  started_at: number | null;
  ended_at: number | null;
  heartbeat_at: number | null;
  error: string | null;
  cancel_requested: boolean;
  checks: {
    restricted?: boolean;
    command: string[];
    exit_code: number;
    head_sha: string;
    output: string;
  }[];
  review: { actor: string; reason: string; integration_id?: string } | null;
};
export type DispatchCommand = {
  id: string;
  state:
    | "pending"
    | "accepted"
    | "running"
    | "succeeded"
    | "failed"
    | "unknown"
    | "cancelled";
  actor: string | null;
  version: number | null;
  retry_version: number | null;
  slot: number | null;
  lease_until: number | null;
  cancel_requested: boolean;
  requested_at: number;
  received_at: number | null;
  ended_at: number | null;
  observed_at: number;
};
export type AttemptPage = {
  items: Attempt[];
  next_cursor: string | null;
};
export type RunRecord = {
  quota_pool_id?: string | null;
  require_product_acceptance?: boolean;
  id: string;
  project_id: string;
  name: string;
  workflow?: "manual" | "verified" | "integrated" | "parallel" | "adaptive";
  auto_recover?: boolean;
  renewed_at?: number | null;
  deadline_at?: number | null;
  setup?: string[][] | null;
  runtime: "checks" | "codex" | "agensh" | "auto" | "antigravity";
  mgy_profile?: string | null;
  effort: string | null;
  harness: string;
  model: string | null;
  workers: number;
  timeout: number;
  duration: number;
  token_limit: number;
  used_tokens: number;
  reservation_tokens: number;
  on_exhaustion: "pause" | "stop";
  version: number;
  state: string;
  desired_state: string;
  started_at: number | null;
  heartbeat_at: number | null;
  reason: string | null;
  delivery: keyof typeof deliveryNames;
  github_config?:
    (GitHubConfig & { base_branch: string; identity?: GitHubIdentity }) | null;
  grace_seconds: number;
  grace_until: number | null;
  checkpoint: {
    phase: string;
    at: number;
    version: number;
    round?: number;
    retry_at?: number;
  } | null;
  preflight: {
    ok?: boolean;
    transport?: string;
    harness_version?: string;
    checks?: number;
    source_sha?: string;
    mirror_sha?: string;
    at?: number;
    disk_free_bytes?: number;
    docker?: {
      cpus: number;
      memory_bytes: number;
      version: string;
      compose_version?: string;
    };
    gitea?: { version: string };
    github?: GitHubIdentity;
  } | null;
};
export type System = {
  restore_id: string | null;
  runner_online: boolean;
  paused: boolean;
  token_limit: number;
  max_workers: number;
  unknown_attempts: number;
  codex_available: boolean | null;
  codex_version: string | null;
  mode: string;
  repository_root: string | null;
  observed_at: number;
};
export type Event = {
  id: string;
  attempt_id: string | null;
  kind: string;
  actor: string;
  detail: Record<string, unknown>;
  created_at: number;
};
export type ConflictSummary = {
  counts: Record<string, number>;
  merge_attempts?: number;
  open: number;
  resolved: number;
  claims: number;
  owners: string[];
  refs: Record<string, string> | null;
  matching: number;
  base_sha: string | null;
  observed_at: number;
};
export type Conflict = {
  id: string;
  status: string;
  stale: boolean | null;
  base_ref: string;
  head_ref: string;
  base_sha: string;
  head_sha: string;
  files: string[];
  path_count: number;
  error: string | null;
  owner: string | null;
  checked_at: number | null;
  created_at: number;
  version: number;
  tries: number;
  resolution_id: string | null;
  recheck_of: string | null;
  resolution?: {
    base_sha: string;
    head_sha: string;
    checked_at: number;
    stale: boolean | null;
  };
};
export type Checkout = {
  id: string;
  task_id: string;
  title: string;
  sync_run_name?: string | null;
  status: string;
  run_id: string | null;
  branch: string | null;
  head_sha: string | null;
  base_sha: string | null;
  passed: number;
  total: number;
  stale: boolean;
  pull: number | null;
  delivery: string | null;
  external?: GitHubEvidence | null;
  observation: {
    state: "observed" | "unavailable" | "missing" | "retired";
    sha?: string;
    branch?: string | null;
    seen_at: number | null;
  };
};
export type Branch = {
  attempt?: Checkout;
  name: string;
  sha: string;
  ahead: number;
  behind: number;
};
export type GitData = {
  snapshot: string;
  branch_count: number;
  matching: number;
  next_branch_cursor: string | null;
  next_commit_cursor: string | null;
  mirror_worktrees: {
    kind: string;
    branch: string | null;
    sha: string | null;
  }[];
  base_sha: string;
  branches: Branch[];
  commits: {
    sha: string;
    parents: string[];
    timestamp: number;
    subject: string;
  }[];
  worktrees: string;
  observed_at: number;
};
export type Slot = {
  id: string;
  number: number | null;
  generation: string | null;
  health: "active" | "unknown" | "stale";
  resources: {
    source: string;
    rss_bytes: number;
    cpu_percent: number;
    processes: number;
  } | null;
  heartbeat_at: number | null;
  lease_until: number | null;
  sampled_at: number | null;
};
export type Capacity = {
  online: boolean;
  observed_at: number;
  heartbeat_at: number | null;
  slots: Slot[];
  containers: {
    run_id: string;
    service: string;
    sampled_at: number | null;
    health: "healthy" | "unhealthy" | "missing" | "unknown";
    resources: {
      source: string;
      cpu_percent: number;
      memory_bytes: number;
    } | null;
  }[];
  sessions: {
    observed: number;
    open: number | null;
    missing_identity: number;
  };
  counts: {
    attempts: number;
    generations: number;
    queued: number;
    running: number;
    unknown: number;
  };
  waiting: { id: string; reason: string }[];
  truncated: boolean;
  project_limit: number;
  host_limit: number;
  project_active: number;
};
export type Balance = {
  limit: number;
  used: number;
  reserved: number;
  missing: number;
  available: number | null;
  overage: number;
  warning: "exhausted" | "near_limit" | "reserved" | null;
};
export type Budget = {
  policy: {
    token_limit: number;
    reservation_tokens: number;
    on_exhaustion: "pause" | "stop";
    version: number;
    max_workers: number;
  };
  project: Balance;
  factory: Balance | Pick<Balance, "limit" | "warning">;
  run?: Balance;
  observed_at: number;
};
export type TokenRank = { id: string; name: string; tokens: number };
export type TokenEfficiency = {
  attributed_records: number;
  tokens: number | null;
  records: number;
  measured: number;
  cached_records: number;
  cached_tokens: number | null;
  uncached_tokens: number | null;
  cache_hit_rate: number | null;
  failed_tokens: number | null;
  cancelled_tokens: number | null;
  retry_tokens: number | null;
  accepted_tasks: number;
  attempts_with_time: number;
  mean_seconds: number | null;
  tokens_per_accepted: number | null;
  rate_version: string;
  priced_records: number;
  credits: number | null;
  credit_models: { model: string; records: number; credits: number }[];
  credits_per_accepted: number | null;
  cost_per_accepted: { currency: string; amount: string } | null;
  top_agents: TokenRank[];
  top_projects: TokenRank[];
  top_tasks: TokenRank[];
  signals: { at: number; attempt_id: string; status: string }[];
};
export type Usage = {
  efficiency?: TokenEfficiency;
  available: boolean;
  requests: number;
  measured_requests: number;
  missing_usage: number;
  partial_attempts: number;
  unattributed_requests: number;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number | null;
  budget_tokens: number;
  burn_per_minute: number | null;
  burn_window_minutes: number;
  coverage: "unknown" | "partial" | "measured";
  observed_at: number;
  last_record_at: number | null;
  window_minutes: number;
  chart_start: number;
  bucket_seconds: number;
  total_tokens: number;
  final_tokens: number;
  cache_creation_tokens: number | null;
  reasoning_tokens: number | null;
  component_records: { cached: number; written: number; reasoning: number };
  feeds: {
    source_id: string;
    state: string;
    snapshot: { state: string } | null;
    lines: number;
    at: number | null;
  }[];
  groups: {
    agent: string;
    model: string;
    provider: string;
    task_id: string | null;
    attempt_id: string | null;
    generation: string | null;
    final_evaluation: boolean;
    requests: number;
    measured: number;
    input: number | null;
    output: number | null;
    cached: number | null;
    cached_records: number;
    last_at: number;
  }[];
  groups_truncated: boolean;
  buckets: {
    at: number;
    input: number;
    output: number;
    requests: number;
    final: number;
  }[];
  cost: {
    priced: number;
    unpriced: number;
    estimates: {
      provider: string;
      model: string;
      version: string;
      records: number;
      effective_at: number;
      currency: string;
      amount: string;
    }[];
  } | null;
};
export type Progress = {
  accepted_24h: number;
  observed_at: number;
  mean_lead_seconds: number | null;
  coverage: "partial" | "recorded";
  counts: Record<string, number>;
  total: number;
  accepted: number;
};
export type Data = {
  plans?: import("./plans").PlanRow[];
  agents?: AgentSettings;
  tasks: Task[];
  attempts: Attempt[];
  capacity: Capacity | null;
  conflicts: ConflictSummary | null;
  git: GitData | null;
  usage: Usage | null;
  budget: Budget | null;
  progress: Progress | null;
};
