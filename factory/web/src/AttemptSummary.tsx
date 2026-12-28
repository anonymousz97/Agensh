import { lazy, Suspense, useState } from "react";
import { roleNames, runtimeName } from "./agents";
import { AssignmentDetail } from "./AssignmentInfo";
import { RouteEvidence } from "./Routing";
import { providerWait } from "./CapacityPanel";
import { Badge, date, short } from "./components";
import { DispatchStatus } from "./DispatchStatus";
import type { Attempt, DispatchCommand, Usage } from "./types";
import { AgentReport, type Evidence } from "./EvidencePanel";
import { useObserved } from "./useObserved";
import { repairLabel } from "./RepairQuestion";
import "./attempt.css";

const AffectedCI = lazy(() =>
  import("./AffectedCI").catch(() => ({
    default: () => (
      <p role="alert">
        Chưa tải được Affected CI. Kiểm tra kết nối rồi tải lại trang.
      </p>
    ),
  })),
);

const destinations = [
  ["attempt-summary", "Tóm tắt"],
  ["attempt-changes", "Thay đổi code"],
  ["attempt-tests", "Kiểm thử"],
  ["attempt-logs", "Logs"],
];

export function AttemptNavigation() {
  const [current, select] = useState(destinations[0][0]);
  return (
    <nav className="attempt-nav" aria-label="Chi tiết lượt chạy">
      {destinations.map(([id, label]) => (
        <button
          key={id}
          aria-controls={id}
          aria-current={current === id ? "location" : undefined}
          onClick={() => {
            const target = document.getElementById(id);
            target?.focus({ preventScroll: true });
            target?.scrollIntoView({ block: "start" });
            select(id);
          }}
        >
          {label}
        </button>
      ))}
    </nav>
  );
}

const exact = (n: number) => n.toLocaleString("vi-VN");

function duration(item: Attempt, observed?: number) {
  if (item.status === "queued") return "Đang chờ";
  const start = item.started_at;
  const end =
    item.ended_at ?? (item.status === "running" ? observed : undefined);
  if (start == null || end == null || end < start) return "Chưa rõ";
  const seconds = Math.floor(end - start);
  if (seconds === 0) return "< 1 giây";
  return [
    seconds >= 3600 && Math.floor(seconds / 3600) + " giờ",
    seconds >= 60 && Math.floor((seconds % 3600) / 60) + " phút",
    seconds % 60 > 0 && (seconds % 60) + " giây",
  ]
    .filter(Boolean)
    .join(" ");
}

type Stat = {
  base_sha: string;
  head_sha: string;
  files: number;
  added: number;
  deleted: number;
};

function Changes({ item, project }: { item: Attempt; project: string }) {
  const { base_sha: base, head_sha: head } = item;
  const path =
    base && head
      ? "/projects/" +
        project +
        "/diff?" +
        new URLSearchParams({ base, head, stat_only: "true" })
      : "";
  const { data, error, reload } = useObserved<Stat>(path, 0);
  if (!path) return <strong>Chưa có SHA</strong>;
  if (
    error ||
    (data &&
      (data.base_sha !== base ||
        data.head_sha !== head ||
        ![data.files, data.added, data.deleted].every(
          (n) => Number.isSafeInteger(n) && n >= 0,
        )))
  )
    return (
      <>
        <strong>Chưa rõ</strong>
        <button className="text-button" onClick={() => reload()}>
          Thử lại thống kê
        </button>
      </>
    );
  if (!data) return <strong>Đang tải…</strong>;
  return (
    <>
      <strong>{exact(data.files)} file</strong>
      <small>
        <span className="success">+{exact(data.added)}</span>
        {" / "}
        <span className="error">−{exact(data.deleted)}</span> dòng
      </small>
    </>
  );
}

function Tokens({
  runner,
  usage,
  error,
  partial,
  retry,
}: {
  runner: boolean;
  usage?: Usage;
  error?: string;
  partial: boolean;
  retry: () => void;
}) {
  if (runner)
    return (
      <>
        <strong>0 token AI</strong>
        <small>Không gọi AI</small>
      </>
    );
  if (error)
    return (
      <>
        <strong>Chưa đọc được</strong>
        <button className="text-button" onClick={retry}>
          Tải lại token
        </button>
      </>
    );
  if (!usage) return <strong>Đang tải…</strong>;
  if (
    !usage.available ||
    !usage.measured_requests ||
    usage.coverage === "unknown" ||
    !Number.isSafeInteger(usage.input_tokens) ||
    !Number.isSafeInteger(usage.output_tokens)
  )
    return <strong>Chưa có số đo</strong>;
  return (
    <>
      <strong>{exact(usage.input_tokens + usage.output_tokens)}</strong>
      <small className={partial ? "warning" : undefined}>
        {partial ? "Một phần" : "Đầy đủ"} · {usage.measured_requests}/
        {usage.requests} bản ghi
      </small>
    </>
  );
}

function CheckResult({
  item,
  stalePositions,
}: {
  item: Attempt;
  stalePositions: Set<number>;
}) {
  const checks = item.checks;
  if (!checks.length) return <strong>Chưa kiểm tra</strong>;
  const current = checks.filter(
    (c, i) =>
      item.head_sha && c.head_sha === item.head_sha && !stalePositions.has(i),
  );
  const passed = current.filter((c) => c.exit_code === 0).length;
  const stale = checks.length - current.length;
  const failed = current.length - passed;
  return (
    <>
      <strong className={failed ? "error" : stale ? "warning" : "success"}>
        {passed}/{checks.length} đạt
      </strong>
      <small>
        {[
          failed && failed + " lỗi",
          stale && stale + " lệch SHA",
          item.head_sha && short(item.head_sha),
        ]
          .filter(Boolean)
          .join(" · ") || "Thiếu SHA"}
      </small>
    </>
  );
}

export function AttemptSummary({
  item,
  project,
  command,
  evidence,
  previous,
  waitingForTester,
}: {
  item: Attempt;
  project: string;
  command?: DispatchCommand;
  evidence: Evidence;
  previous: (id: string) => void;
  waitingForTester: boolean;
}) {
  const sync = item.runtime === "sync";
  const runner = sync || item.runtime === "checks";
  const name = item.run_name ?? (sync ? item.sync_run_name : null);
  const title = (sync && name) || item.task_title;
  const profile = item.agent_profile;
  const role = item.agent_role;
  const running = item.status === "running";
  const {
    data: usage,
    error,
    reload,
  } = useObserved<Usage>(
    runner || !command
      ? ""
      : "/projects/" + project + "/usage?attempt_id=" + item.id,
    running ? evidence.observed : (item.ended_at ?? 0),
  );
  const groups =
    usage?.groups?.filter(
      (g) => g.attempt_id === item.id && !g.final_evaluation && g.measured > 0,
    ) ?? [];
  const models = [
    ...new Set(groups.map((g) => g.model).filter((m) => m && m !== "unknown")),
  ];
  const agents = [
    ...new Set(
      groups
        .map((g) => g.agent)
        .filter((a) => a && a !== "unknown" && a !== "unattributed"),
    ),
  ];
  const partial =
    usage?.coverage !== "measured" ||
    usage.measured_requests < usage.requests ||
    !!item.telemetry_error ||
    running;
  return (
    <div id="attempt-summary" role="region" aria-label="Tóm tắt" tabIndex={-1}>
      {sync && name && <small>Project Run</small>}
      <div className="detail-heading">
        <h2>
          {title || (command ? "Chưa có tên công việc" : "Đang tải công việc…")}
        </h2>
        <Badge status={waitingForTester ? "tester_pending" : item.status} />
      </div>
      <p className="muted">
        {sync && name ? (
          item.task_title || "Đồng bộ nguồn"
        ) : item.run_id ? (
          <>Project Run · {name || "Chưa rõ tên"}</>
        ) : (
          "Chạy trực tiếp"
        )}
        {item.status === "accepted" &&
          (item.task_accepted
            ? " · Đã nghiệm thu"
            : " · Chưa xác nhận nghiệm thu task")}
      </p>
      {item.flow && (
        <div className="plan-actions">
          <strong>
            {
              {
                revision: "Sửa theo nhận xét",
                qa: "Kiểm thử độc lập",
                qa_fix: "Sửa theo kết quả kiểm thử",
                stage: "Tiếp nối kế hoạch",
                checkpoint: "Kiểm tra từ checkpoint",
              }[item.flow.kind]
            }
            {item.flow.verdict === "pass" && " · Đạt"}
            {item.flow.verdict === "fail" && " · Cần sửa"}
            {item.flow.verdict === "needs_checks" && " · Cần thêm bằng chứng"}
            {item.flow.verdict === "inconclusive" && " · Chưa xác nhận"}
            {item.flow.kind === "qa_fix" &&
              (item.flow.continued
                ? " · Tiếp tục theo chỉ dẫn"
                : item.flow.round != null &&
                  " · Tự sửa " + item.flow.round + "/2")}
          </strong>
          <button
            className="text-button"
            onClick={() => previous(item.flow!.source_id)}
          >
            Lượt gốc · {short(item.flow.source_id)}
          </button>
          {item.flow.tester_id && (
            <button
              className="text-button"
              onClick={() => previous(item.flow!.tester_id!)}
            >
              Lượt Tester · {short(item.flow.tester_id)}
            </button>
          )}
          {item.flow.recheck_id && (
            <button
              className="text-button"
              onClick={() => previous(item.flow!.recheck_id!)}
            >
              Báo cáo cần kiểm tra lại · {short(item.flow.recheck_id)}
            </button>
          )}
          {item.flow.evidence_retry_id && (
            <button
              className="text-button"
              onClick={() => previous(item.flow!.evidence_retry_id!)}
            >
              Runner kiểm tra lại · {short(item.flow.evidence_retry_id)}
            </button>
          )}
          {item.flow.writer_id && (
            <button
              className="text-button"
              onClick={() => previous(item.flow!.writer_id!)}
            >
              Developer nhánh đầu vào · {short(item.flow.writer_id)}
            </button>
          )}
          <small>
            Bản bắt đầu ·{" "}
            <code title={item.flow.head_sha}>{short(item.flow.head_sha)}</code>
          </small>
        </div>
      )}
      {item.repair && (
        <div className="plan-actions">
          <strong>
            {repairLabel(item.repair, item.status, item.repair_waiting)}
          </strong>
          <button
            className="text-button"
            onClick={() => previous(item.repair!.previous_id)}
          >
            Lượt trước · {short(item.repair.previous_id)}
          </button>
          <small>
            Bản bắt đầu ·{" "}
            <code title={item.repair.head_sha}>
              {short(item.repair.head_sha)}
            </code>
          </small>
        </div>
      )}
      {providerWait(item) && (
        <p className="warning">
          {providerWait(item)}. Factory kiểm tra lại tự động, chưa giữ slot.
        </p>
      )}
      {item.recovery && (
        <div className="plan-actions">
          <strong>Tự giao lại {item.recovery.round}/2</strong>
          <button
            className="text-button"
            onClick={() => previous(item.recovery!.previous_id)}
          >
            Lượt trước · {short(item.recovery.previous_id)}
          </button>
          <small>
            Worker gián đoạn khi chưa nhận lệnh. Giữ nguyên cấu hình và quyền.
          </small>
        </div>
      )}
      <div className="attempt-worker">
        {runner ? (
          <>
            <strong>Factory Runner</strong> ·{" "}
            {sync ? "Đồng bộ mã đã có" : "Chỉ kiểm tra"}
          </>
        ) : (
          <>
            <strong>{role ? (roleNames[role] ?? role) : "Agent"}</strong> ·{" "}
            {runtimeName(item.runtime)}
            {agents.length > 0 && " · " + agents.join(", ")}
            <small>
              {models.length
                ? "Model ghi nhận · " + models.join(", ")
                : profile?.model
                  ? "Model đã giao · " + profile.model
                  : "Chưa ghi nhận model"}
              {profile?.effort && " · Mức suy luận đã giao · " + profile.effort}
            </small>
          </>
        )}
      </div>
      <div className="attempt-metrics">
        <div>
          <span>Thời lượng</span>
          <strong>{duration(item, command?.observed_at)}</strong>
          {running && <small>Đang chạy</small>}
        </div>
        <div>
          <span>Token của lượt</span>
          <Tokens
            runner={runner}
            usage={usage}
            partial={partial}
            error={error}
            retry={() => reload()}
          />
        </div>
        <div>
          <span>Kiểm thử</span>
          <CheckResult item={item} stalePositions={evidence.stalePositions} />
        </div>
        <div>
          <span>Thay đổi code</span>
          <Changes item={item} project={project} />
        </div>
      </div>
      {usage?.cost?.estimates.map((p, i) => (
        <p key={i} className="muted">
          Ước tính · {p.amount.replace(".", ",")} {p.currency} · {p.model} ·{" "}
          {p.records}/{usage.requests} bản ghi
        </p>
      ))}
      {command && <DispatchStatus command={command} />}
      {item.affected_ci && (
        <Suspense fallback={<p role="status">Đang tải Affected CI…</p>}>
          <AffectedCI report={item.affected_ci} running={running} />
        </Suspense>
      )}
      {item.routing && (
        <details className="attempt-technical">
          <summary>Lý do chọn run</summary>
          <RouteEvidence decision={item.routing} />
        </details>
      )}
      <AgentReport {...evidence} tester={item.flow?.kind === "qa"} />
      <details className="attempt-technical">
        <summary>Thông tin kỹ thuật</summary>
        <dl>
          <dt>Attempt</dt>
          <dd className="mono">{item.id}</dd>
          <dt>Task</dt>
          <dd className="mono">{item.task_id}</dd>
          <dt>Project Run</dt>
          <dd className="mono">{item.run_id ?? "Trực tiếp / legacy"}</dd>
          <dt>Runtime</dt>
          <dd>{item.runtime}</dd>
          {command && (
            <>
              <dt>Lệnh</dt>
              <dd className="mono">
                {command.id} · Phiên bản {command.version ?? "—"}
              </dd>
              <dt>Gửi / nhận</dt>
              <dd>
                {date(command.requested_at)} → {date(command.received_at)}
              </dd>
              <dt>Hạn lease</dt>
              <dd>{date(command.lease_until)}</dd>
            </>
          )}
          <dt>Bắt đầu / kết thúc</dt>
          <dd>
            {date(item.started_at)} → {date(item.ended_at)}
          </dd>
          <dt>Heartbeat</dt>
          <dd>{date(item.heartbeat_at)}</dd>
          <dt>Generation</dt>
          <dd className="mono">{item.generation ?? "Chưa ghi nhận"}</dd>
          <dt>Native session</dt>
          <dd className="mono">
            {item.native_session ??
              (runner ? "Không dùng agent" : "Chưa ghi nhận phiên")}
          </dd>
          <dt>Branch</dt>
          <dd>{item.branch ?? "—"}</dd>
          {item.source_sha && (
            <>
              <dt>Commit nguồn</dt>
              <dd className="mono">{item.source_sha}</dd>
            </>
          )}
          <dt>Base SHA</dt>
          <dd className="mono">{item.base_sha ?? "—"}</dd>
          <dt>Head SHA</dt>
          <dd className="mono">{item.head_sha ?? "—"}</dd>
          {!!usage?.measured_requests && (
            <>
              <dt>Token vào / ra</dt>
              <dd>
                {exact(usage.input_tokens)} / {exact(usage.output_tokens)} ·{" "}
                {date(usage.observed_at)}
              </dd>
            </>
          )}
          {profile && (
            <AssignmentDetail
              item={item}
              data={usage}
              error={error}
              reported={models}
            />
          )}
        </dl>
      </details>
    </div>
  );
}
