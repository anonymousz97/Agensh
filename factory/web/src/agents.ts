const notices: Record<string, string> = {
  passed: "Kiểm tra mã gốc đạt",
  failed: "Kiểm tra mã gốc thất bại, chưa gọi model",
  cancelled: "Đã hủy kiểm tra mã gốc",
  repeated_action: "3 lệnh liên tiếp cho cùng kết quả",
  action_cycle: "Chuỗi 2–4 lệnh lặp 3 lần với cùng kết quả",
  repeated_failure: "Cùng lỗi kiểm thử trên hai commit liên tiếp",
  no_file_change: "12 lệnh chưa ghi nhận chỉnh sửa file",
};

export function optimizationNotice(status: string) {
  return Object.hasOwn(notices, status) ? notices[status] : status;
}

export type AgentChoice = { model?: string | null; effort?: string | null };
export type TaskAgent = AgentChoice & {
  role?: string | null;
  kind: string;
  complexity: string;
};
export type AgentProfile = AgentChoice & {
  runtime?: "agensh" | "codex";
  permissions?: "read-only" | "workspace-write";
  timeout?: number | null;
  token_limit?: number;
  targeted_reads?: boolean;
  compact_tools?: boolean;
  tool_output_token_limit?: number;
  baseline_checks?: boolean;
  detect_repeated_actions?: boolean;
  no_progress_warning?: boolean;
  max_concurrency?: number;
  fallback_model?: string | null;
  instructions?: string;
  skills?: string[];
};
export type AgentSnapshot = Omit<AgentProfile, "runtime"> & {
  runtime?: AgentProfile["runtime"] | "antigravity";
  mgy_profile?: string;
  requested_model: string | null;
  model_source: string;
  effort_source: string;
  role_source: string;
  revision: string;
  versions: Record<Scope, number>;
  fallback_reason?: string;
};
export type Assignment = {
  agent_role?: string | null;
  agent_profile?: AgentSnapshot | null;
  error?: string | null;
};
export type Rule = { role: string; kind?: string; complexity?: string };
export type Scope = "global" | "project";
export type Policy = {
  version: number;
  profiles: Record<string, AgentProfile>;
  rules: Rule[];
  disabled_models?: string[];
  actor?: string;
  created_at: number | null;
};
type Price = Record<
  "input" | "read" | "write" | "output" | "currency" | "version",
  string
>;
export type AntigravityProfile = {
  name: string;
  models: { id: string; name: string }[];
  quotas: {
    group: string;
    window: string;
    remaining: number;
    reset_at: number | null;
  }[];
};
export type AntigravityCatalog = {
  version: string | null;
  observed_at: number | null;
  status: "ready" | "unavailable" | "offline" | "stale" | "unknown";
  profiles: AntigravityProfile[];
};

export type AgentSettings = Record<Scope, Policy> & {
  antigravity: AntigravityCatalog | null;
  admin: boolean;
  roles: string[];
  kinds: string[];
  complexities: string[];
  skills: string[];
  registry: {
    provider: string;
    version: string | null;
    status: string;
    observed_at: number | null;
    models: {
      id: string;
      name: string;
      default: boolean;
      efforts: string[];
      default_effort: string;
      price: Price | null;
    }[];
  };
};

export const roleNames: Record<string, string> = {
  default: "Mọi vai trò",
  main: "Main Agent",
  helper: "Helper",
  planner: "Planner",
  architect: "Architect",
  developer: "Developer",
  junior: "Junior Developer",
  reviewer: "Reviewer",
  tester: "Tester",
  documentation: "Documentation",
};
export const kinds: Record<string, string> = {
  general: "Tổng quát",
  feature: "Tính năng",
  bugfix: "Sửa lỗi",
  refactor: "Tái cấu trúc",
  design: "Thiết kế",
  review: "Review",
  test: "Kiểm thử",
  docs: "Tài liệu",
  research: "Nghiên cứu",
};
export const complexities: Record<string, string> = {
  simple: "Đơn giản",
  normal: "Thông thường",
  complex: "Phức tạp",
};
export const practices: Record<string, string> = {
  plan: "Lập kế hoạch",
  review: "Review code",
  test: "Kiểm thử",
  document: "Tài liệu",
  performance: "Đo hiệu năng",
};
export function profileLabel(name: string) {
  return name === "@default" ? "Mặc định của agy" : name;
}

export const runtimeName = (value?: string) =>
  value === "antigravity"
    ? "Antigravity"
    : value === "codex"
      ? "Codex exec"
      : value === "auto"
        ? "Theo vai trò"
        : value === "checks"
          ? "Chỉ kiểm tra"
          : "Agensh ACP";
export function origin(source: string) {
  const [scope, role] = source.split(".");
  const names: Record<string, string> = {
    global: "Factory",
    project: "Dự án",
    task: "Task",
    run: "Run",
    worker: "Worker",
    default: "Mặc định",
  };
  return (
    (names[scope] ?? scope) +
    (role === "rules" ? " · quy tắc" : role ? " · " + roleNames[role] : "")
  );
}

export function optimizationSummary(p: AgentProfile | AgentSnapshot) {
  return [
    p.targeted_reads && "Đọc theo phạm vi",
    p.compact_tools && "Tắt Apps, plugin và tìm kiếm web",
    p.tool_output_token_limit &&
      p.tool_output_token_limit.toLocaleString("vi-VN") + " token/kết quả",
    p.baseline_checks && "Kiểm tra trước",
    p.detect_repeated_actions && "Báo lặp",
    p.no_progress_warning && p.permissions !== "read-only" && "Báo chưa sửa",
  ]
    .filter(Boolean)
    .join(" · ");
}

export function inherited(
  settings: AgentSettings,
  scope: Scope,
  role: string,
): AgentProfile {
  const common = settings.global.profiles;
  const local = settings.project.profiles;
  return {
    ...(role !== "default" && common.default),
    ...(scope === "project" && common[role]),
    ...(scope === "project" && role !== "default" && local.default),
  };
}
