import { useEffect, useState, type FormEvent } from "react";
import { useObserved } from "./useObserved";
import { api } from "./api";
import { useWorkspaceAdvice } from "./Preparation";
import { Readiness, useReadiness } from "./Readiness";
import { OverrideFields, modelChoice } from "./ModelFields";
import { profileLabel, runtimeName, type AgentSettings } from "./agents";
import { AntigravityFields } from "./Antigravity";
import { BudgetDecision, ReservationFields } from "./BudgetPanel";
import { Badge, Icon, date, labels, Modal, number, short } from "./components";
import type { Project, RunRecord, System } from "./types";
import { deliveryNames } from "./types";

type Command = {
  id: string;
  action: string;
  state: string;
  error: string | null;
};

const workflows = {
  integrated: "Tester độc lập · Một lần duyệt cuối",
  parallel: "Song song · Tester độc lập · Một lần duyệt cuối",
  verified: "Tester độc lập · Duyệt từng việc",
  adaptive: "Tester theo rủi ro · Duyệt từng việc",
  manual: "Duyệt từng việc · Không thêm Tester",
};

const runReasons: Record<string, string> = {
  tokens: "Đã chạm hạn mức token của run",
  project_tokens: "Đã chạm hạn mức token của dự án",
  factory_tokens: "Đã chạm hạn mức token của Factory",
  tokens_reservation: "Run không còn đủ token để giữ chỗ cho lượt tiếp theo",
  project_tokens_reservation:
    "Dự án không còn đủ token để giữ chỗ cho lượt tiếp theo",
  factory_tokens_reservation:
    "Factory không còn đủ token để giữ chỗ cho lượt tiếp theo",
  deadline: "Đã hết thời hạn run",
  operator: "Người điều phối đã yêu cầu dừng",
  "Codex sandbox mount denied. Check AppArmor, seccomp and user namespaces":
    "Linux từ chối mount cho sandbox Codex. Mở Help và tìm AppArmor để kiểm tra worker.",
  "Codex sandbox failed the workspace write boundary check":
    "Sandbox Codex không đảm bảo quyền ghi trong vùng làm việc. Kiểm tra worker trước khi giao lại.",
};

function reasonText(run: RunRecord) {
  if (!run.reason) return "";
  if (
    run.token_limit === 0 &&
    (run.reason === "tokens" || run.reason === "tokens_reservation")
  )
    return "Đã bỏ hạn mức token của run";
  return runReasons[run.reason] ?? run.reason;
}

export function RunBar({
  project,
  runs,
  loadMore,
  loadingMore,
  selected,
  select,
  refresh,
  system,
}: {
  project: Project;
  runs: RunRecord[];
  loadMore: (() => void) | null;
  loadingMore: boolean;
  selected: string;
  select: (id: string) => void;
  refresh: () => Promise<void>;
  system: System | null;
}) {
  const [creating, setCreating] = useState(false),
    [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [grant, setGrant] = useState<RunRecord | null>(null);
  const [renewal, setRenewal] = useState<RunRecord | null>(null);
  const [tick, next] = useState(0);
  const run = runs.find((r) => r.id === selected);
  const allRunsLabel = project.require_pr
    ? "Tất cả · chọn run để giao việc"
    : "Tất cả · giao trực tiếp";
  const renewable =
    project.role === "owner" &&
    run?.delivery === "local" &&
    run.state === "stopped" &&
    run.reason === "deadline";
  const commands = useObserved<Command[]>(
    selected
      ? "/projects/" + project.id + "/runs/" + selected + "/commands"
      : "",
    tick,
  );
  const command = commands.data?.[0];
  useEffect(() => {
    setError("");
    setGrant(null);
    setRenewal(null);
    if (!selected) return;
    const id = setInterval(() => {
      if (!document.hidden) next((n) => n + 1);
    }, 2500);
    return () => clearInterval(id);
  }, [selected, project.id]);
  async function control(action: string) {
    if (!run || busy) return;
    setBusy(true);
    setError("");
    try {
      commands.reload([
        await api<Command>(`/projects/${project.id}/runs/${run.id}/commands`, {
          action,
          version: run.version,
          idempotency_key: crypto.randomUUID(),
        }),
      ]);
      setRenewal(null);
      await refresh();
    } catch (error) {
      setError(String(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="run-bar" aria-label="Project Run">
      <div className="run-toolbar">
        <label>
          <span className="run-label">Project Run</span>
          <select
            aria-label="Project Run"
            title={selected ? run?.name : allRunsLabel}
            disabled={busy}
            value={selected}
            onChange={(e) => select(e.target.value)}
          >
            <option value="">{allRunsLabel}</option>
            {runs.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </select>
        </label>
        {loadMore && (
          <button disabled={loadingMore} onClick={loadMore}>
            {loadingMore ? "Đang tải run…" : "Tải thêm run"}
          </button>
        )}
        {project.role !== "viewer" && (
          <button onClick={() => setCreating(true)}>
            <Icon name="plus" /> Tạo run
          </button>
        )}
        {project.role !== "viewer" && run && (
          <div className="row-actions">
            {run.state === "draft" && (
              <button disabled={busy} onClick={() => control("preflight")}>
                Kiểm tra trước khi chạy
              </button>
            )}
            {["draft", "failed"].includes(run.state) && (
              <button
                className="primary"
                disabled={busy}
                onClick={() => control("start")}
              >
                {run.state === "failed" ? "Thử khởi động lại" : "Start run"}
              </button>
            )}
            {["running", "starting"].includes(run.state) && (
              <button disabled={busy} onClick={() => control("pause")}>
                Pause run
              </button>
            )}
            {project.role === "owner" &&
              run.state === "paused" &&
              run.token_limit > 0 && (
                <button onClick={() => setGrant(run)}>
                  Tăng ngân sách run
                </button>
              )}
            {run.state === "paused" && (
              <button disabled={busy} onClick={() => control("resume")}>
                Resume run
              </button>
            )}
            {renewable && (
              <button
                disabled={busy}
                onClick={() => {
                  setError("");
                  setRenewal(run);
                }}
              >
                Gia hạn run
              </button>
            )}
            {!["stopped", "stopping"].includes(run.state) && (
              <button disabled={busy} onClick={() => control("stop")}>
                Stop run
              </button>
            )}
          </div>
        )}
      </div>
      {run && (
        <>
          <div className="run-facts">
            <Badge status={run.state} />
            {run.auto_recover && <span>Tự phục hồi</span>}
            {run.runtime !== "checks" && (
              <span>{workflows[run.workflow ?? "manual"]}</span>
            )}
            <span>
              {runtimeName(run.runtime)}
              {run.mgy_profile && " · " + profileLabel(run.mgy_profile)} ·{" "}
              {run.workers} worker(s)
            </span>
            <span>
              Timeout {run.timeout}s · thời hạn {run.duration}s
            </span>
            <span>
              Budget {number(run.used_tokens)} /{" "}
              {run.token_limit ? number(run.token_limit) : "∞"}
            </span>
            <span>
              {run.runtime === "checks"
                ? "Không dùng model"
                : (run.model ?? "Theo hồ sơ") +
                  (run.effort ? " / " + run.effort : "")}{" "}
              · {deliveryNames[run.delivery]} {run.github_config?.repo}
            </span>
            {run.state !== run.desired_state && (
              <span>
                Yêu cầu {labels[run.desired_state] ?? run.desired_state}
              </span>
            )}
            {run.grace_until && (
              <span>Chờ lượt hiện tại đến {date(run.grace_until)}</span>
            )}
          </div>
          <p className="footnote">
            Run {short(run.id)} · bắt đầu {date(run.started_at)}
            {run.renewed_at && ` · gia hạn lúc ${date(run.renewed_at)}`}
            {run.deadline_at &&
              !["stopped", "failed"].includes(run.state) &&
              ` · hết hạn ${date(run.deadline_at)}`}
            {run.reason && ` · ${reasonText(run)}`}
            {run.preflight?.harness_version
              ? ` · ${run.preflight.harness_version}`
              : ""}
          </p>
          <RunProbe run={run} />
          {command && (
            <p className="run-command" role="status">
              Lệnh {command.action}: <strong>{command.state}</strong>
              {command.error ? ` · ${command.error}` : ""}
            </p>
          )}
        </>
      )}
      {(error || commands.error) && (
        <p className="error" role="alert">
          {error || commands.error}
        </p>
      )}
      {renewal &&
        renewable &&
        renewal.id === run.id &&
        renewal.version === run.version && (
          <Modal title="Gia hạn run đã hết giờ" close={() => setRenewal(null)}>
            <form
              onSubmit={(event) => {
                event.preventDefault();
                void control("renew");
              }}
            >
              <p>
                Factory sẽ kiểm tra lại môi trường và mở{" "}
                <strong>{run.name}</strong> thêm {number(run.duration)} giây.
                Ngân sách, token đã dùng và các bước đã qua Tester được giữ
                nguyên.
              </p>
              <p className="footnote">
                Các bước đủ điều kiện có thể tự chạy và dùng token. Với lượt bị
                gián đoạn, hãy kiểm tra kết quả rồi chọn thử lại trong chi tiết
                lượt chạy.
              </p>
              {error && (
                <p className="error" role="alert">
                  {error}
                </p>
              )}
              <div className="row-actions">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => setRenewal(null)}
                >
                  Hủy
                </button>
                <button className="primary" type="submit" disabled={busy}>
                  Gia hạn và kiểm tra lại
                </button>
              </div>
            </form>
          </Modal>
        )}
      {grant && (
        <BudgetDecision
          project={project}
          run={grant}
          close={() => setGrant(null)}
          saved={refresh}
        />
      )}
      {creating && (
        <RunForm
          project={project}
          maxWorkers={system?.max_workers ?? 1}
          close={() => setCreating(false)}
          saved={async (r) => {
            await refresh();
            select(r.id);
          }}
        />
      )}
    </section>
  );
}

export function RunForm({
  project,
  maxWorkers,
  close,
  saved,
}: {
  project: Project;
  maxWorkers: number;
  close: () => void;
  saved: (run: RunRecord) => Promise<void>;
}) {
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const [runtime, setRuntime] = useState("auto");
  const [delivery, setDelivery] = useState(
    project.require_pr ? "gitea" : "local",
  );
  const [workerCount, changeWorkers] = useState<string | null>(null);
  const [workflow, choose] = useState<keyof typeof workflows>("integrated");
  const { data: advice } = useWorkspaceAdvice(project);
  const verification = useReadiness(project);
  const agentRun = runtime !== "checks";
  const [binding, bind] = useState({ profile: "", model: "" });
  const antigravity = runtime === "antigravity";
  const accounts = useObserved<AgentSettings>(
    antigravity ? "/projects/" + project.id + "/agents" : "",
    0,
  );
  const ready =
    !antigravity ||
    (!!binding.model &&
      !!binding.profile &&
      accounts.data?.antigravity?.status === "ready");
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy(true);
    setError("");
    const f = new FormData(e.currentTarget);
    try {
      const row = await api<RunRecord>(`/projects/${project.id}/runs`, {
        name: f.get("name"),
        delivery: f.get("delivery"),
        runtime: f.get("runtime"),
        ...modelChoice(f),
        ...(antigravity ? { mgy_profile: f.get("mgy_profile") } : {}),
        workers: Number(f.get("workers")),
        workflow: agentRun ? workflow : "manual",
        auto_recover: f.has("auto_recover"),
        timeout: Number(f.get("timeout")) || null,
        duration: Number(f.get("duration")) || null,
        grace_seconds: Number(f.get("grace_seconds")),
        token_limit: Number(f.get("budget")),
        on_exhaustion: f.get("on_exhaustion"),
        reservation_tokens: Number(f.get("reservation_tokens")),
      });
      await saved(row);
      close();
    } catch (error) {
      setError(String(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title="Tạo Project Run" close={close}>
      <form className="form" onSubmit={submit}>
        <label>
          Tên run
          <input name="name" required autoFocus maxLength={120} />
        </label>
        <label>
          Runtime
          <select
            name="runtime"
            value={runtime}
            onChange={(e) => {
              setRuntime(e.target.value);
              bind({ profile: "", model: "" });
              setError("");
            }}
          >
            <option value="auto">Theo vai trò · ACP hoặc Codex exec</option>
            <option value="agensh">Agensh ACP / Codex</option>
            <option value="codex">Codex exec trực tiếp</option>
            <option value="antigravity">Antigravity · agy / mgy</option>
            <option value="checks">Chỉ acceptance checks</option>
          </select>
        </label>
        <label>
          Bàn giao
          <select
            name="delivery"
            value={delivery}
            onChange={(e) => setDelivery(e.target.value)}
          >
            {!project.require_pr && (
              <option value="local">Mirror nội bộ · duyệt trực tiếp</option>
            )}
            <option value="gitea">PR Gitea · CI Docker và duyệt độc lập</option>
            {project.github_config && (
              <option value="github">PR GitHub · Merge trên GitHub.com</option>
            )}
          </select>
        </label>
        {delivery === "gitea" && (
          <small className="muted">
            Một chủ dự án khác phải duyệt PR Gitea. Khi chọn duyệt cuối, Factory
            gộp các bước đã kiểm thử vào một PR. CI chạy ngoại tuyến trong
            container Linux, không chạy lệnh chuẩn bị cục bộ.
          </small>
        )}
        {delivery === "github" && project.github_config && (
          <div className="github-policy">
            <strong>
              {project.github_config.repo} → {project.base_branch} ·{" "}
              {project.github_config.draft_pr ? "PR nháp" : "PR mở"}
            </strong>
            <small>
              Test local trong Docker trên base và head.{" "}
              {project.github_config.required_checks.length
                ? "Check GitHub bắt buộc gồm " +
                  project.github_config.required_checks.join(", ") +
                  "."
                : "CI GitHub chỉ để tham khảo."}
            </small>
            <small>
              Worker có thể đẩy nhánh ngay khi test đạt. Cần chủ dự án độc lập
              duyệt trong Factory, review trên GitHub và chọn Create a merge
              commit. Hãy dành đủ thời gian cho review.
            </small>
          </div>
        )}
        {agentRun && (
          <>
            <label>
              Quy trình
              <select
                name="workflow"
                value={workflow}
                onChange={(e) =>
                  choose(e.target.value as keyof typeof workflows)
                }
              >
                {Object.entries(workflows).map(([key, label]) => (
                  <option value={key} key={key}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <small className="muted">
              {workflow === "parallel"
                ? "Các bước độc lập dùng chung số slot của run. Cần ít nhất 2 worker để chạy cùng lúc. Factory ghép các nhánh đã qua Tester, bạn chỉ cần một lần duyệt cuối."
                : workflow === "integrated"
                  ? "Duyệt kế hoạch một lần. Factory làm lần lượt trên bản Git tạm. Bạn duyệt cuối cho toàn bộ thay đổi."
                  : "Các bước độc lập có thể chạy song song. Việc phụ thuộc chờ nghiệm thu từng bước."}
              {workflow === "adaptive"
                ? " Factory thêm Tester cho thay đổi mã, việc phức tạp hoặc ưu tiên cao. Có thể bỏ qua với tài liệu nhẹ hoặc báo cáo chỉ đọc. Phiên Tester dùng thêm token."
                : workflow !== "manual" &&
                  " Mỗi lần giao có thêm phiên Tester dùng token. Factory tự sửa tối đa hai lượt."}
            </small>
          </>
        )}
        <label className="form-check">
          <input type="checkbox" name="auto_recover" defaultChecked />
          <span>
            Tự phục hồi
            <small>
              {agentRun && "Chờ đúng model và quota, giữ nguyên tài khoản. "}
              {delivery === "local"
                ? "Khi worker gián đoạn, chỉ giao lại tối đa 2 lần nếu chắc chắn worker chưa nhận lệnh."
                : delivery === "github"
                  ? "Worker kiểm tra lại nhánh và PR trước khi tiếp tục. Lệnh giao việc không tự chạy lại."
                  : "Để tránh tạo trùng PR, Factory không tự giao lại lệnh Gitea."}
            </small>
          </span>
        </label>
        <Readiness state={verification} />
        <small className="muted">
          {delivery === "local" && advice && (
            <>{advice.setup_count} lệnh chuẩn bị · </>
          )}
          Để trống thời gian để tính tự động{" "}
          {advice?.samples
            ? `từ ${advice.samples} lượt gần nhất`
            : "cho dự án mới"}
          . Giá trị nhập tay được ưu tiên.
        </small>
        {antigravity ? (
          <AntigravityFields
            settings={accounts.data}
            error={accounts.error}
            reload={() => accounts.reload()}
            profile={binding.profile}
            change={(profile, model) => bind({ profile, model })}
          />
        ) : (
          runtime !== "checks" && <OverrideFields project={project.id} />
        )}
        <div className="form-grid">
          <label>
            Số worker
            <input
              name="workers"
              type="number"
              min={1}
              max={maxWorkers}
              value={
                workerCount ??
                (agentRun && workflow === "parallel" && maxWorkers >= 2 ? 2 : 1)
              }
              onChange={(e) => changeWorkers(e.target.value)}
              required
            />
          </label>
          <label>
            Timeout mỗi process (giây)
            <input
              name="timeout"
              type="number"
              min={1}
              max={86400}
              placeholder={"Tự động · " + (advice?.timeout ?? 1800)}
            />
          </label>
          <label>
            Thời hạn run (giây)
            <input
              name="duration"
              type="number"
              min={1}
              max={604800}
              placeholder={"Tự động · " + (advice?.duration ?? 21600)}
            />
          </label>
          <label>
            Soft token cap
            <input
              name="budget"
              type="number"
              aria-describedby="run-budget-note"
              min={0}
              max={2000000000}
              defaultValue={0}
              required
            />
          </label>
          <label>
            Chờ khi pause (giây)
            <input
              name="grace_seconds"
              type="number"
              min={0}
              max={3600}
              required
              defaultValue={60}
            />
          </label>
          <ReservationFields />
        </div>
        <p className="muted">
          Run giữ bộ lệnh nghiệm thu tại lúc tạo. Thời hạn tính cả lúc tạm dừng.
          Mức giữ chỗ lấy số lớn hơn giữa dự án và run. Lượt checks không giữ
          token.
        </p>
        <p className="muted" id="run-budget-note">
          Để 0 nếu không muốn giới hạn token của run. Hạn mức ở các cấp khác vẫn
          áp dụng. Tổng token bằng input (gồm cả cache) cộng output. Khi tạm
          dừng cấp việc, hàng đợi được giữ lại. Lượt đang chạy vẫn có thể dùng
          token và sẽ bị yêu cầu hủy khi hết thời gian chờ. Nếu dự án hoặc run
          chọn dừng ngay, worker yêu cầu hủy khi phát hiện hết hạn mức.
        </p>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <button className="primary" disabled={busy || !ready}>
          {busy ? "Đang tạo…" : "Tạo run"}
        </button>
      </form>
    </Modal>
  );
}

const phases: Record<string, string> = {
  preflight: "Kiểm tra môi trường",
  provider_retry: "Chờ kết nối lại với công cụ của agent",
  render: "Lưu cấu hình",
  provision: "Khởi động Gitea",
  seed: "Đưa mã nguồn lên Gitea",
  ready: "Đã chuẩn bị",
  checked: "Sẵn sàng khởi động",
  shutdown: "Đang tắt dịch vụ",
  offline: "Đã tắt dịch vụ",
  stop_unknown: "Chưa xác nhận đã dừng",
  paused: "Đã lưu trạng thái tạm dừng",
  stopped: "Đã xác nhận dừng",
  failed: "Chuẩn bị thất bại",
};
function RunProbe({ run }: { run: RunRecord }) {
  const p = run.preflight,
    checkpoint = run.checkpoint;
  if (!p && !checkpoint) return null;
  const title = checkpoint?.phase ?? "";
  return (
    <details className="run-probe">
      <summary>
        {phases[title] ?? "Kết quả kiểm tra"}
        {checkpoint?.retry_at ? (
          <time>
            {" "}
            · Thử lại {checkpoint.round}/2 lúc {date(checkpoint.retry_at)}
          </time>
        ) : (
          checkpoint && <time> · {date(checkpoint.at)}</time>
        )}
      </summary>
      <div className="run-facts">
        <span>Thời gian chờ khi pause {run.grace_seconds}s</span>
        {p?.checks != null && <span>{p.checks} lệnh nghiệm thu</span>}
        {p?.mirror_sha && p.source_sha && (
          <span>
            Mirror {short(p.mirror_sha)} · nguồn {short(p.source_sha)}
          </span>
        )}
        {p?.disk_free_bytes != null && (
          <span>
            Ổ đĩa trống {(p.disk_free_bytes / 2 ** 30).toFixed(1)} GiB
          </span>
        )}
        {p?.docker && (
          <span>
            Docker {p.docker.version}{" "}
            {p.docker.compose_version &&
              "· Compose " + p.docker.compose_version}{" "}
            · {p.docker.cpus} CPU ·{" "}
            {(p.docker.memory_bytes / 2 ** 30).toFixed(1)} GiB RAM
          </span>
        )}
        {p?.gitea && <span>Gitea {p.gitea.version}</span>}
        {p?.github && (
          <span>
            GitHub · {p.github.repo} · @{p.github.login}
          </span>
        )}
        {p && p.ok === false && <strong>Chưa đạt điều kiện khởi động</strong>}
      </div>
    </details>
  );
}
