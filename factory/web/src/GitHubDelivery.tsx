import { useState } from "react";
import { date, short } from "./components";
import { gitLink } from "./PinnedDiff";
import { useObserved } from "./useObserved";
import type { Delivery, GitData, GitHubEvidence } from "./types";

export function OutgoingHistory({
  project,
  attempt,
  head,
}: {
  project: string;
  attempt: string;
  head: string;
}) {
  const [open, setOpen] = useState(false);
  const { data, error } = useObserved<GitData["commits"]>(
    open
      ? `/projects/${project}/attempts/${attempt}/github/commits?head_sha=${head}`
      : "",
    0,
  );
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Xem lịch sử sẽ đẩy</summary>
      {error ? (
        <p role="alert" className="error">
          {error}
        </p>
      ) : !data ? (
        <small role="status">Đang đọc các commit…</small>
      ) : (
        <ol className="github-commits">
          {data.map((item) => (
            <li key={item.sha}>
              <a
                href={gitLink(project, item.parents[0], item.sha)}
                target="_blank"
                rel="noopener noreferrer"
              >
                <code>{short(item.sha)}</code> · {item.subject || "Xem diff"}
              </a>
              {item.parents.slice(1).map((parent) => (
                <a
                  key={parent}
                  href={gitLink(project, parent, item.sha)}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  So với {short(parent)}
                </a>
              ))}
            </li>
          ))}
        </ol>
      )}
    </details>
  );
}

function prState(info: GitHubEvidence) {
  if (info.phase === "retired") return "Đã kết thúc, chưa nghiệm thu";
  if (info.state === "merged") return "Đã merge trên GitHub";
  if (info.state === "closed") return "Đã đóng, chưa merge";
  if (info.state === "open") return info.draft ? "Bản nháp" : "Đang mở";
  if (info.phase === "creating") return "Đang xác minh PR";
  if (info.phase === "pushing") return "Đang xác minh nhánh";
  if (info.phase === "ready")
    return info.approval_before_push && !info.approved
      ? "Chờ duyệt trước khi đẩy nhánh"
      : "Chờ đẩy nhánh";
  return "Chưa tạo PR";
}

function stale(info: GitHubEvidence) {
  return (
    info.sync_failed ||
    ((info.state === "open" ||
      (info.state === "merged" && info.phase === "observing")) &&
      info.synced_at &&
      Date.now() / 1000 - info.synced_at > 240)
  );
}

const reviewStates = {
  pending: "Chờ duyệt đúng SHA",
  changes_requested: "Yêu cầu sửa",
  approved: "Đã duyệt đúng SHA",
};

function ciState(info: GitHubEvidence) {
  const ci = info.checks;
  if (!info.required_checks.length) return "Chỉ tham khảo";
  if (!ci) return "Chưa xác minh";
  if (ci.gate === "unavailable") return "Không đọc được check bắt buộc";
  if (ci.gate === "failure") return "Check bắt buộc bị lỗi";
  if (ci.gate === "pending") return "Chờ check bắt buộc";
  return "Đạt " + info.required_checks.length + " check bắt buộc";
}

export function GitHubLink({ info }: { info: GitHubEvidence }) {
  if (
    !info.pull ||
    info.url !== `https://github.com/${info.repo}/pull/${info.pull}`
  )
    return <>GitHub · {info.repo}</>;
  return (
    <a
      className="text-button"
      href={info.url}
      target="_blank"
      rel="noopener noreferrer"
      title={info.repo + " · Mở trên GitHub.com"}
    >
      GitHub PR #{info.pull}
    </a>
  );
}

export function GitHubSummary({ info }: { info: GitHubEvidence }) {
  const ci = info.checks;
  return (
    <small className="github-summary">
      <GitHubLink info={info} /> · {prState(info)}
      {stale(info) ? (
        <span className="github-warning"> · Dữ liệu cũ</span>
      ) : (
        <>
          {ci && ci.gate !== "local" && <> · {ciState(info)}</>}
          {info.reviews && <> · {reviewStates[info.reviews.state]}</>}
        </>
      )}
      {info.synced_at && <time> · {date(info.synced_at)}</time>}
    </small>
  );
}

export function githubStage(info: GitHubEvidence, delivery: Delivery) {
  if (info.phase === "retired") return prState(info);
  if (info.phase === "archived") return "Đã lưu trữ khi khôi phục";
  if (delivery.state === "rejected" && info.state === "merged")
    return "Đã từ chối trong Factory · PR đã merge trên GitHub";
  if (delivery.state === "rejected")
    return info.state === "closed"
      ? "Đã từ chối · PR đã đóng"
      : info.pull
        ? "Đã từ chối · Chờ xác nhận đóng PR"
        : "Đã từ chối";
  if (delivery.state !== "review") return null;
  if (info.state === "merged") return "Đã merge trên GitHub · Chờ nghiệm thu";
  return prState(info);
}

export function GitHubDetails({
  info,
  delivery,
  sync,
  busy,
}: {
  info: GitHubEvidence;
  delivery: Delivery;
  sync?: () => void;
  busy?: boolean;
}) {
  const ci = info.checks;
  const review = info.reviews;
  const retryAt =
    info.retry_at && info.retry_at > Date.now() / 1000 ? info.retry_at : null;
  const open = delivery.state === "review";
  const hold =
    info.phase === "ready" && info.approval_before_push && !info.approved;
  const canSync =
    sync &&
    info.phase !== "archived" &&
    info.phase !== "retired" &&
    !hold &&
    (open ||
      (delivery.state === "rejected" &&
        info.state !== "closed" &&
        (info.pull || info.phase === "creating")));
  const optional = ci?.optional_failures;
  return (
    <>
      {info.commits && (
        <p>
          {info.pull && <>{info.repo} · </>}
          {info.commits} commit{" "}
          {info.phase === "included" ? "trong PR cuối" : "trên nhánh bàn giao"}
        </p>
      )}
      {stale(info) && (
        <p className="github-warning" role="status">
          Chưa xác minh được trạng thái mới nhất. Dữ liệu dưới đây có thể đã cũ.
        </p>
      )}
      {hold && open && (
        <p>
          Hãy kiểm tra cả lịch sử commit. Việc đẩy nhánh có thể kích hoạt GitHub
          Actions.
        </p>
      )}
      {info.pull && delivery.state !== "rejected" && (
        <dl className="github-facts">
          <dt>CI GitHub</dt>
          <dd>
            {ciState(info)}
            {!!ci?.missing.length && (
              <small>Chưa đạt · {ci.missing.join(", ")}</small>
            )}
            {!!optional && (
              <small className="github-warning">
                {optional} check tham khảo bị lỗi
              </small>
            )}
            {ci?.state === "unavailable" && ci.gate === "local" && (
              <small>Không đọc được kết quả tham khảo</small>
            )}
            {ci?.state === "unknown" && ci.gate === "local" && (
              <small>Chưa có kết quả trên GitHub</small>
            )}
            {ci && ci.total != null && ci.total > 0 && ci.gate === "local" && (
              <small>
                {ci.passed}/{ci.total} đạt trên GitHub
              </small>
            )}
          </dd>
          <dt>Review GitHub</dt>
          <dd>
            {review ? reviewStates[review.state] : "Chưa xác minh"}{" "}
            {review?.head_sha && <code>{short(review.head_sha)}</code>}
          </dd>
          <dt>Factory</dt>
          <dd>
            {info.approved ? "Đã duyệt độc lập" : "Chờ chủ dự án khác duyệt"}
          </dd>
        </dl>
      )}
      {info.merged_sha && !delivery.receipt?.merge_sha && (
        <p>
          Merge <code>{short(info.merged_sha)}</code>
        </p>
      )}
      {open && info.state === "merged" && !info.merged_by && (
        <p className="github-warning">
          Chưa xác nhận được tài khoản người dùng đã merge trên GitHub.
        </p>
      )}
      {open && info.state === "open" && (
        <p>
          {info.draft ? "Chuyển PR sang Ready for review. " : ""}
          Khi đã đủ phê duyệt
          {info.required_checks.length > 0 && " và check bắt buộc đã đạt"}, chọn{" "}
          <strong>Create a merge commit</strong> trên GitHub.
        </p>
      )}
      {(canSync || info.synced_at) && (
        <div className="github-sync">
          {info.synced_at && <small>Đồng bộ lúc {date(info.synced_at)}</small>}
          {canSync && retryAt && (
            <small role="status">
              GitHub đang giới hạn lượt gọi. Thử lại sau {date(retryAt)}.
            </small>
          )}
          {canSync && (
            <button
              type="button"
              disabled={busy || delivery.sync_pending || !!retryAt}
              onClick={sync}
            >
              {delivery.sync_pending ? "Đang đồng bộ…" : "Đồng bộ GitHub"}
            </button>
          )}
        </div>
      )}
    </>
  );
}

export function RetireGitHub({
  sha,
  busy,
  retire,
}: {
  sha: string;
  busy: boolean;
  retire: (reason: string) => void;
}) {
  const [reason, setReason] = useState("");
  return (
    <details className="github-retire">
      <summary>Không thể nghiệm thu merge này</summary>
      <form
        className="form"
        onSubmit={(event) => {
          event.preventDefault();
          retire(reason.trim());
        }}
      >
        <p>
          Chỉ dùng sau khi đã đối chiếu merge <code>{short(sha)}</code>. Factory
          giữ bằng chứng, đánh dấu lượt bị từ chối và cho phép đồng bộ lại.
          Mirror và GitHub giữ nguyên.
        </p>
        <label>
          Lý do kết thúc lượt
          <textarea
            required
            minLength={5}
            maxLength={2000}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </label>
        <button disabled={busy || reason.trim().length < 5}>
          Kết thúc lượt, không nghiệm thu
        </button>
      </form>
    </details>
  );
}
