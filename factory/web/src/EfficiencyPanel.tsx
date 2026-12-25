import { date, short, focusAttemptTrigger } from "./components";
import { optimizationNotice, roleNames } from "./agents";
import type { Balance, TokenEfficiency, TokenRank } from "./types";
import "./efficiency.css";

function amount(value: number | null, digits = 0) {
  if (value == null) return "—";
  if (value > 0 && value < 10 ** -digits && digits > 0)
    return (
      "< " +
      (10 ** -digits).toLocaleString("vi-VN", { maximumFractionDigits: digits })
    );
  return value.toLocaleString("vi-VN", { maximumFractionDigits: digits });
}

function Ranking({
  title,
  items,
  agent = false,
}: {
  title: string;
  items: TokenRank[];
  agent?: boolean;
}) {
  return (
    <div className="token-ranking">
      <h3>{title}</h3>
      {!items.length && <small>Chưa có số đo gắn với mục này.</small>}
      <ol>
        {items.map((item, i) => (
          <li key={item.id + i}>
            <span>
              {agent && Object.hasOwn(roleNames, item.name)
                ? roleNames[item.name]
                : item.name}
            </span>
            <strong>{amount(item.tokens)}</strong>
            <div className="rank-track" aria-hidden="true">
              <i
                style={{
                  width:
                    (100 * item.tokens) / Math.max(1, items[0].tokens) + "%",
                }}
              />
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}

export function EfficiencyPanel({
  data: e,
  projects,
  rate,
  balance,
  inspect,
}: {
  data: TokenEfficiency;
  projects: boolean;
  rate: number | null;
  balance?: Balance;
  inspect: (id: string) => void;
}) {
  const timeLeft =
    balance?.limit &&
    balance.used < balance.limit &&
    !balance.missing &&
    rate &&
    rate > 0
      ? (balance.limit - balance.used) / rate
      : null;
  const cost = e.cost_per_accepted;
  const hit = e.cache_hit_rate;
  return (
    <section aria-label="Hiệu quả sử dụng token" className="panel efficiency">
      <div className="panel-header">
        <div>
          <h2>Hiệu quả sử dụng token</h2>
          <p>
            {amount(e.tokens)} token nhóm · {e.measured}/{e.records} bản ghi đo
            được · ngoài phần đánh giá cuối
          </p>
        </div>
        <span className="token-accepted">
          {e.accepted_tasks} task đã duyệt có số đo
        </span>
      </div>
      {timeLeft !== null && timeLeft <= 5 && (
        <div className="token-notice" role="status">
          Nếu giữ tốc độ hiện tại, {projects ? "dự án" : "run"} có thể chạm trần
          token trong khoảng {Math.max(1, Math.ceil(timeLeft))} phút. Dự báo
          dùng số đã tiêu thụ, chưa trừ phần giữ chỗ.
        </div>
      )}
      {!!e.signals.length && (
        <details
          className="token-signals"
          open={e.signals.some(
            (s) => !["passed", "cancelled"].includes(s.status),
          )}
        >
          <summary>
            Kiểm tra trước và cảnh báo · {e.signals.length} sự kiện gần nhất
          </summary>
          {e.signals.map((s) => (
            <div key={s.at + s.attempt_id + s.status}>
              <span>
                {optimizationNotice(s.status)} <small>· {date(s.at)}</small>
              </span>
              <button
                type="button"
                onClickCapture={focusAttemptTrigger}
                onClick={() => inspect(s.attempt_id)}
              >
                Mở lượt {short(s.attempt_id)}
              </button>
            </div>
          ))}
          <small>
            Chỉ quan sát lệnh và sự kiện sửa file mà Codex báo về. Cảnh báo lặp
            hoặc chưa sửa file không tự hủy task.
          </small>
        </details>
      )}
      {!e.measured && projects && !!e.top_projects.length && (
        <div className="token-leaders">
          <Ranking title="Dự án có quyền xem" items={e.top_projects} />
        </div>
      )}
      {e.measured > 0 && (
        <>
          <dl className="token-grid">
            <div>
              <dt>Input từ cache</dt>
              <dd>{hit == null ? "—" : amount(hit * 100, 1) + "%"}</dd>
              <dd className="token-caption">
                <small>
                  {amount(e.uncached_tokens)} input chưa cache ·{" "}
                  {e.cached_records}/{e.measured} bản ghi có cache
                </small>
              </dd>
            </div>
            <div>
              <dt>Credit Standard</dt>
              <dd>{amount(e.credits, 4)}</dd>
              <dd className="token-caption">
                <small>
                  {e.priced_records}/{e.measured} bản ghi quy đổi được ·{" "}
                  {amount(e.credits_per_accepted, 4)} credit/task đã duyệt
                </small>
              </dd>
            </div>
            <div>
              <dt>Token / task đã duyệt</dt>
              <dd>{amount(e.tokens_per_accepted)}</dd>
              <dd className="token-caption">
                <small>
                  {cost
                    ? cost.amount.replace(".", ",") +
                      " " +
                      cost.currency +
                      " / task"
                    : "Tính cả lượt thất bại và thử lại"}
                </small>
              </dd>
            </div>
            <div>
              <dt>Thời gian trung bình</dt>
              <dd>
                {e.mean_seconds == null
                  ? "—"
                  : amount(e.mean_seconds, 1) + " giây"}
              </dd>
              <dd className="token-caption">
                <small>
                  {e.attempts_with_time} lượt đã kết thúc có thời gian
                </small>
              </dd>
            </div>
          </dl>
          <div className="token-outcomes">
            <span>
              Lỗi <b>{amount(e.failed_tokens)}</b>
            </span>
            <span>
              Đã hủy <b>{amount(e.cancelled_tokens)}</b>
            </span>
            <span>
              Thử lại <b>{amount(e.retry_tokens)}</b>
            </span>
            <small>
              Đơn vị token · {e.attributed_records}/{e.measured} bản ghi gắn với
              lượt. Lượt thử lại có thể đồng thời bị lỗi hoặc hủy.
            </small>
          </div>
          <div className="token-leaders">
            <Ranking title="Vai trò / agent" items={e.top_agents} agent />
            <Ranking title="Task" items={e.top_tasks} />
            {projects && (
              <Ranking title="Dự án có quyền xem" items={e.top_projects} />
            )}
          </div>
          <details className="token-method">
            <summary>Cách tính và credit theo model</summary>
            <p>
              Cache tính trên tổng input của những bản ghi báo số đọc cache. Mỗi
              bảng xếp hạng lấy 5 mục dùng nhiều token nhất trong khoảng thời
              gian đã chọn.
            </p>
            <p>
              Chia token nhóm của bộ lọc cho số task có lượt đã nghiệm thu và có
              số đo trong đó. Chỉ hiện bình quân nếu đủ dữ liệu gắn với lượt.
              Lượt thử lại được xác định theo lịch sử task, kể cả khi lần đầu
              thuộc run khác. Thời gian tính toàn bộ lượt có số đo trong bộ lọc.
            </p>
            <p>
              Quy đổi tham khảo theo{" "}
              <a
                href="https://learn.chatgpt.com/docs/pricing"
                target="_blank"
                rel="noreferrer"
              >
                giá Codex Standard
              </a>{" "}
              ngày {e.rate_version} cho GPT-6.3 Astra và GPT-6.2 Sol. Cần có
              model ghi nhận và số đọc cache. Các khoản tiền dùng bảng giá riêng
              của Factory. Hóa đơn và hạn mức tài khoản có thể khác.
            </p>
            {e.credit_models.map((m) => (
              <p key={m.model}>
                <strong>{m.model}</strong> · {amount(m.credits, 6)} credit ·{" "}
                {m.records} bản ghi
              </p>
            ))}
          </details>
        </>
      )}
    </section>
  );
}
