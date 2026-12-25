export type Artifact = {
  id: string | null;
  state: "expired" | "missing" | "corrupt" | "available";
  size: number | null;
  digest: string | null;
  captured_at: number | null;
  trust: "agent" | "runner" | "stale";
};
export type Check = Artifact & {
  kind: "base" | "head";
  position: number;
  head_sha: string | null;
  source: string;
  exit_code: number;
};
export type Manifest = {
  attempt_id: string;
  head_sha: string | null;
  can_read: boolean;
  checks: Check[];
  agent: Artifact | null;
  archive: { events: number; closed_at: number | null } | null;
};
export const unavailable = {
  missing: "Chưa có trích đoạn",
  expired: "Đã hết hạn lưu",
  corrupt: "Dữ liệu không khớp checksum",
};
