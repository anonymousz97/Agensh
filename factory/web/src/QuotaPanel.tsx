import { useState, type FormEvent } from "react";
import { api } from "./api";
import {
  complexities,
  kinds,
  roleNames,
  runtimeName,
  type AgentSettings,
} from "./agents";
import { Badge, Empty, Modal, Panel, date, short } from "./components";
import {
  exact,
  ruleLabel,
  reasonText,
  type Rule,
  type PoolRef,
  type PoolBalance,
} from "./Routing";
import { type Project, type RunRecord, deliveryNames } from "./types";
import { useObserved } from "./useObserved";

type Unresolved = {
  id: string;
  run_id: string;
  generation: string;
  reservation_tokens: number;
};
type Pool = PoolRef & {
  token_limit: number;
  reservation_tokens: number;
  max_workers: number;
  paused: boolean;
  version: number;
  rules: Rule[];
  balance: PoolBalance;
  unresolved: Unresolved[];
};
type Run = Pick<
  RunRecord,
  | "id"
  | "name"
  | "model"
  | "state"
  | "runtime"
  | "delivery"
  | "quota_pool_id"
  | "workflow"
  | "auto_recover"
> & { hold: string | null };
type Snapshot = {
  pools: Pool[];
  runs: Run[];
  observed_at: number;
  max_workers: number;
};
type Edit = { initial: Snapshot; pool?: Pool; claim?: Unresolved };

const runLabel = (r: Run) =>
  r.name +
  " · " +
  short(r.id) +
  " · " +
  runtimeName(r.runtime) +
  " · " +
  (r.model ?? "Theo hồ sơ");

function PoolFields({
  settings,
  initial,
  pool,
  rules,
  change,
}: {
  settings: AgentSettings;
  initial: Snapshot;
  pool?: Pool;
  rules: Rule[];
  change: (value: Rule[]) => void;
}) {
  const available = initial.runs.filter(
    (r) =>
      (!r.quota_pool_id || r.quota_pool_id === pool?.id) &&
      !rules.some((rule) => rule.run_id === r.id),
  );
  const criteria = [
    ["role", "Vai trò", settings.roles, roleNames],
    ["kind", "Loại việc", settings.kinds, kinds],
    ["complexity", "Độ phức tạp", settings.complexities, complexities],
  ] as const;
  function move(index: number, direction: number) {
    const next = [...rules];
    next.splice(index + direction, 0, ...next.splice(index, 1));
    change(next);
  }
  return (
    <>
      <div className="agent-grid">
        <label>
          Tên quỹ
          <input
            name="name"
            defaultValue={pool?.name}
            required
            maxLength={80}
          />
        </label>
        <label>
          Trần token
          <input
            type="number"
            name="token_limit"
            required
            min={1}
            max={2000000000}
            defaultValue={pool?.token_limit}
          />
        </label>
        <label>
          Token giữ chỗ
          <input
            type="number"
            name="reservation_tokens"
            required
            min={1}
            max={2000000000}
            defaultValue={pool?.reservation_tokens}
          />
        </label>
        <label>
          Slot dùng chung
          <input
            type="number"
            name="max_workers"
            required
            min={1}
            max={initial.max_workers}
            defaultValue={pool?.max_workers ?? 1}
          />
        </label>
      </div>
      <small>
        Trần mềm áp dụng từ lúc cấp slot, cho cả lệnh thủ công, Tester và sửa
        lại. Lượt đang chạy có thể vượt trần khi dữ liệu token đến muộn.
      </small>
      <label className="form-check">
        <input type="checkbox" name="paused" defaultChecked={pool?.paused} />
        <span>Tạm dừng cấp việc từ quỹ</span>
      </label>
      <div>
        <h3>Thứ tự chọn run</h3>
        <small>
          Chọn tối đa 12 run có cùng quy trình, cách phục hồi, đích bàn giao và
          lệnh kiểm tra. Run đã gắn quỹ vẫn chịu hạn mức khi bỏ khỏi danh sách
          đề xuất.
        </small>
      </div>
      {rules.map((rule, index) => {
        const run = initial.runs.find((r) => r.id === rule.run_id);
        return (
          <fieldset className="agent-fields" key={rule.run_id}>
            <legend>
              {index + 1}. {run?.name ?? short(rule.run_id)}
            </legend>
            {run && (
              <p>
                {runtimeName(run.runtime)} · {run.model ?? "Theo hồ sơ"} ·{" "}
                {run.workflow} · {deliveryNames[run.delivery]}
              </p>
            )}
            <div className="quota-controls">
              {criteria.map(([key, title, options, labels]) => (
                <label key={key}>
                  {title}
                  <select
                    value={rule[key] ?? ""}
                    onChange={(e) =>
                      change(
                        rules.map((r, i) =>
                          i === index
                            ? { ...r, [key]: e.target.value || undefined }
                            : r,
                        ),
                      )
                    }
                  >
                    <option value="">Tất cả</option>
                    {options.map((option) => (
                      <option key={option} value={option}>
                        {labels[option] ?? option}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
            </div>
            <div className="row-actions">
              <button
                type="button"
                disabled={!index}
                onClick={() => move(index, -1)}
              >
                Lên
              </button>
              <button
                type="button"
                disabled={index === rules.length - 1}
                onClick={() => move(index, 1)}
              >
                Xuống
              </button>
              <button
                type="button"
                onClick={() =>
                  change(rules.filter((r) => r.run_id !== rule.run_id))
                }
              >
                Bỏ đề xuất
              </button>
            </div>
          </fieldset>
        );
      })}
      <label>
        Chọn run để thêm
        <select
          value=""
          disabled={!available.length || rules.length >= 12}
          onChange={(e) => {
            if (e.target.value) change([...rules, { run_id: e.target.value }]);
          }}
        >
          <option value="">
            {available.length
              ? "Thêm run vào cuối danh sách"
              : "Không còn run phù hợp"}
          </option>
          {available.map((r) => (
            <option key={r.id} value={r.id}>
              {runLabel(r)} · {r.workflow} · {deliveryNames[r.delivery]} ·{" "}
              {r.auto_recover ? "Tự phục hồi" : "Phục hồi thủ công"}
            </option>
          ))}
        </select>
      </label>
    </>
  );
}

function PoolDialog({
  settings,
  edit,
  url,
  stale,
  close,
  done,
}: {
  settings: AgentSettings;
  edit: Edit;
  url: string;
  stale: boolean;
  close: () => void;
  done: () => void;
}) {
  const { initial, pool, claim } = edit;
  const [rules, change] = useState<Rule[]>(pool?.rules ?? []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (stale || busy) return;
    const form = new FormData(event.currentTarget);
    const reason = String(form.get("reason")).trim();
    setBusy(true);
    setError("");
    try {
      if (reason.length < 5) throw Error("Ghi lý do từ 5 ký tự.");
      if (claim && pool) {
        await api(url + "/" + pool.id + "/acknowledge", {
          attempt_id: claim.id,
          generation: claim.generation,
          reason,
        });
      } else {
        const limit = Number(form.get("token_limit")),
          reserve = Number(form.get("reservation_tokens"));
        if (reserve > limit)
          throw Error("Mức giữ chỗ phải nằm trong trần token.");
        await api(
          url,
          {
            id: pool?.id,
            version: pool?.version ?? 0,
            name: form.get("name"),
            rules,
            token_limit: limit,
            reservation_tokens: reserve,
            max_workers: Number(form.get("max_workers")),
            paused: form.has("paused"),
            reason,
          },
          "PUT",
        );
      }
      done();
    } catch (reason) {
      setError(String(reason));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal
      title={
        claim
          ? "Đối soát lượt thiếu số đo"
          : pool
            ? "Sửa quỹ token"
            : "Tạo quỹ token"
      }
      close={busy ? () => {} : close}
    >
      <form className="form agent-form" onSubmit={submit}>
        {claim ? (
          <p>
            Kiểm tra lượt <code>{claim.id}</code> trong run{" "}
            <code>{short(claim.run_id)}</code> trước khi cho phép cấp việc tiếp.
            Quỹ vẫn trừ tối thiểu {exact(claim.reservation_tokens)} token cho
            lượt này. Số đo thiếu vẫn được ghi là chưa rõ.
          </p>
        ) : (
          <PoolFields {...{ settings, initial, pool, rules, change }} />
        )}
        <label>
          Lý do
          <input name="reason" required minLength={5} maxLength={500} />
        </label>
        {(error || stale) && (
          <p className="error" role="alert">
            {error || "Dữ liệu đã cũ. Đóng cửa sổ và làm mới trước khi lưu."}
          </p>
        )}
        <button
          disabled={busy || stale || (!claim && !rules.length)}
          className="primary"
        >
          {busy ? "Đang lưu…" : claim ? "Xác nhận đã đối soát" : "Lưu quỹ"}
        </button>
      </form>
    </Modal>
  );
}

function PoolStatus({
  pool,
  runs,
  edit,
}: {
  pool: Pool;
  runs: Run[];
  edit?: (claim?: Unresolved) => void;
}) {
  const b = pool.balance;
  const manual = runs.filter(
    (r) =>
      r.quota_pool_id === pool.id &&
      !pool.rules.some((rule) => rule.run_id === r.id),
  );
  const waiting = pool.paused
    ? "Đã tạm dừng"
    : b.unresolved
      ? "Cần đối soát"
      : b.available < pool.reservation_tokens
        ? "Thiếu token giữ chỗ"
        : null;
  return (
    <article className="quota-card">
      <div className="agent-scope">
        <div className="agent-role">
          <h3>{pool.name}</h3>
          <small>v{pool.version}</small>
          {waiting && <strong className="warning">{waiting}</strong>}
        </div>
        {edit && (
          <button onClick={() => edit()} aria-label={"Sửa quỹ " + pool.name}>
            Sửa quỹ
          </button>
        )}
      </div>
      <div className="quota-totals">
        <div>
          <small>Đã đo / Trần mềm</small>
          <strong>
            {exact(b.used)} / {exact(pool.token_limit)} token
          </strong>
          <progress
            aria-label={"Phân bổ quỹ " + pool.name}
            max={pool.token_limit}
            value={(b.used ?? 0) + b.reserved + b.unconfirmed}
          />
          <small>Còn {exact(b.available)} token</small>
        </div>
        <div>
          <small>Đang giữ chỗ</small>
          <strong>{exact(b.reserved)} token</strong>
          <small>Tối thiểu {exact(pool.reservation_tokens)} / lượt</small>
        </div>
        <div>
          <small>Slot đang giữ</small>
          <strong>
            {b.active} / {pool.max_workers}
          </strong>
          <small>Gồm cả lượt chưa rõ kết quả</small>
        </div>
      </div>
      {!!b.overage && (
        <p className="error">Đã đo vượt trần {exact(b.overage)} token.</p>
      )}
      {!!b.degraded && (
        <p className="warning">
          Tạm ngừng cấp việc. {b.degraded} lượt đang giữ slot có dữ liệu token
          không đầy đủ.
        </p>
      )}
      {!!b.missing && (
        <p className="warning">
          {b.missing} lượt thiếu số đo · Quỹ giữ thêm {exact(b.unconfirmed)}{" "}
          token. Còn {b.unresolved} lượt chưa đối soát.
        </p>
      )}
      {pool.unresolved.map((claim) => (
        <div className="row-actions" key={claim.id}>
          <code title={claim.id}>Lượt {short(claim.id)}</code>
          {edit && <button onClick={() => edit(claim)}>Đối soát</button>}
        </div>
      ))}
      <ol className="routing-list">
        {pool.rules.map((rule) => {
          const run = runs.find((r) => r.id === rule.run_id);
          return (
            <li key={rule.run_id}>
              <div>
                {run && <Badge status={run.state} />}{" "}
                <b>{run ? runLabel(run) : short(rule.run_id)}</b>
              </div>
              <small>
                {ruleLabel(rule)}
                {run &&
                  " · " + run.workflow + " · " + deliveryNames[run.delivery]}
              </small>
              {run?.hold && (
                <small className="warning">{reasonText(run.hold)}</small>
              )}
            </li>
          );
        })}
      </ol>
      {!!manual.length && (
        <details>
          <summary>
            Run ngoài danh sách đề xuất vẫn dùng quỹ ({manual.length})
          </summary>
          <ul>
            {manual.map((r) => (
              <li key={r.id}>{runLabel(r)}</li>
            ))}
          </ul>
        </details>
      )}
    </article>
  );
}

export default function QuotaPanel({
  project,
  settings,
  observed,
  stale,
}: {
  project: Project;
  settings: AgentSettings;
  observed: number;
  stale: boolean;
}) {
  const url = "/projects/" + project.id + "/routing";
  const { data, error, reload } = useObserved<Snapshot>(url, observed);
  const [edit, setEdit] = useState<Edit | null>(null);
  const [saved, showSaved] = useState(false);
  const owner = project.role === "owner";
  const canEdit = owner && !stale && !!data;
  return (
    <Panel
      title="Quỹ token dùng chung"
      note={"Tính theo dự án · " + project.name}
      action={
        canEdit && (
          <button
            className="primary"
            disabled={!data.runs.length}
            onClick={() => {
              showSaved(false);
              setEdit({ initial: data });
            }}
          >
            Tạo quỹ
          </button>
        )
      }
    >
      <p className="agent-hint">
        Gắn các run được phép, rồi chọn <b>Chọn run theo quỹ</b> trên công việc
        để so sánh. Chỉ giao khi worker xác nhận model và quota của nhà cung
        cấp. Dấu — cho biết chưa có số đo.
      </p>
      {error ? (
        <p className="agent-hint error" role="alert">
          Chưa tải được quỹ token.{" "}
          <button onClick={() => reload()}>Thử lại</button>
        </p>
      ) : !data ? (
        <p className="agent-hint" role="status">
          Đang tải quỹ token…
        </p>
      ) : (
        <>
          {saved && (
            <p className="agent-feedback" role="status">
              Đã cập nhật quỹ.
            </p>
          )}
          {stale && (
            <p role="alert" className="agent-hint warning">
              Thông tin agent đã cũ. Làm mới trước khi sửa quỹ.
            </p>
          )}
          {!data.pools.length && (
            <Empty title="Chưa cấu hình quỹ token">
              {!owner
                ? "Chủ dự án có thể thiết lập quỹ."
                : data.runs.length
                  ? "Chọn Tạo quỹ để đặt hạn mức và thứ tự đề xuất."
                  : "Hãy tạo Project Run dùng agent trong Giao việc trước."}
            </Empty>
          )}
          {data.pools.map((pool) => (
            <PoolStatus
              key={pool.id}
              pool={pool}
              runs={data.runs}
              edit={
                canEdit
                  ? (claim) => {
                      showSaved(false);
                      setEdit({ pool, claim, initial: data });
                    }
                  : undefined
              }
            />
          ))}
          <p className="agent-hint">
            Cập nhật {date(data.observed_at)} · Danh sách gồm tối đa 100 run
            agent gần nhất và các run đã chọn.
          </p>
        </>
      )}
      {edit && owner && (
        <PoolDialog
          settings={settings}
          url={url}
          edit={edit}
          stale={!canEdit}
          close={() => setEdit(null)}
          done={() => {
            setEdit(null);
            showSaved(true);
            reload();
          }}
        />
      )}
    </Panel>
  );
}
