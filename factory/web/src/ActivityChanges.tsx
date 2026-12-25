import { memo, useState } from "react";
import { date, focusAttemptTrigger, short } from "./components";
import { ReadError } from "./TaskLogText";
import { useLogRead } from "./useTaskLogs";

export type ActivityScope = {
  project_id: string;
  task_id: string;
  attempt_id: string;
  run_id: string | null;
  observed_at: number;
};
type Comparison = ActivityScope & {
  source: "live" | "revision" | "unavailable";
  base_sha: string | null;
  head_sha: string | null;
};
const statusNames = { added: "Thêm", modified: "Sửa", deleted: "Xóa" };
type FileChange = {
  id: string;
  path: string;
  status: keyof typeof statusNames;
};
type Listing = Comparison & {
  files: FileChange[];
  truncated: boolean;
  hidden: number;
};
const reasons = {
  binary: "File nhị phân hoặc không đọc được dưới dạng văn bản UTF-8.",
  unavailable: "Không đọc được file hoặc file vượt giới hạn xem trước.",
  empty: "Không có dòng thay đổi để hiển thị.",
};
type Patch = Comparison & {
  file_id: string;
  path: string;
  patch: string;
  redacted: boolean;
  truncated: boolean;
  reason: keyof typeof reasons | null;
  added: number | null;
  deleted: number | null;
};
type Reader = {
  root: string;
  deny: () => void;
  matches: (scope: ActivityScope) => boolean;
};

const UnifiedDiff = memo(function UnifiedDiff({ patch }: { patch: string }) {
  let before = 0,
    after = 0;
  return (
    <pre
      className="activity-diff"
      role="region"
      tabIndex={0}
      aria-label="Diff từng dòng"
    >
      {patch.split(/(?<=\n)/).map((line, i) => {
        const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
        if (hunk) {
          before = Number(hunk[1]);
          after = Number(hunk[2]);
        }
        const add = line.startsWith("+");
        const remove = line.startsWith("-");
        const context = line.startsWith(" ");
        const left = remove || context ? String(before++) : "";
        const right = add || context ? String(after++) : "";
        return (
          <span
            key={i}
            className={
              hunk
                ? "diff-hunk"
                : add
                  ? "diff-add"
                  : remove
                    ? "diff-delete"
                    : undefined
            }
            data-lines={left.padStart(5) + " " + right.padStart(5)}
          >
            {line}
          </span>
        );
      })}
    </pre>
  );
});

function FilePreview({
  root,
  matches,
  deny,
  file,
  listing,
  refreshList,
}: Reader & {
  file: FileChange;
  listing: Listing;
  refreshList: () => void;
}) {
  const read = useLogRead<Patch>(root + "/" + file.id, {
    deny,
    refresh: listing.observed_at,
    valid: (result) =>
      matches(result) &&
      result.file_id === file.id &&
      result.path === file.path &&
      result.source === listing.source &&
      result.base_sha === listing.base_sha &&
      result.head_sha === listing.head_sha &&
      typeof result.patch === "string",
  });
  const data = read.data;
  return (
    <div className="activity-preview">
      <strong className="mono">
        <bdi>{file.path}</bdi>
      </strong>
      {read.error && (
        <ReadError
          label="Diff có thể đã thay đổi"
          read={{ error: read.error, retry: refreshList }}
        />
      )}
      {read.pending && !data && <p role="status">Đang tải diff…</p>}
      {data && (
        <>
          {data.added != null && data.deleted != null && (
            <p>
              <strong className="success">+{data.added}</strong> /{" "}
              <strong className="error">−{data.deleted}</strong> dòng hiển thị
            </p>
          )}
          {data.redacted && (
            <p className="warning">Một số nội dung đã được lọc.</p>
          )}
          {data.truncated && (
            <p className="warning">Diff bị giới hạn ở 150.000 byte.</p>
          )}
          {data.reason ? (
            <p>{reasons[data.reason]}</p>
          ) : data.patch ? (
            <UnifiedDiff patch={data.patch} />
          ) : (
            <p>{reasons.empty}</p>
          )}
        </>
      )}
    </div>
  );
}

const sha = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;
function validListing(value: Listing) {
  if (!Array.isArray(value.files)) return false;
  if (value.source === "unavailable") return !value.files.length;
  return (
    sha.test(value.base_sha ?? "") &&
    (value.source === "live"
      ? value.head_sha === null
      : value.source === "revision" && sha.test(value.head_sha ?? "")) &&
    value.files.every(
      (file) =>
        /^[a-f0-9]{32}$/.test(file.id) &&
        typeof file.path === "string" &&
        Object.hasOwn(statusNames, file.status),
    )
  );
}

export function ActivityChanges({
  refresh,
  running,
  ...reader
}: Reader & {
  refresh?: number;
  running: boolean;
}) {
  const [selected, select] = useState<string | null>(null);
  const read = useLogRead<Listing>(reader.root, {
    deny: reader.deny,
    refresh,
    valid: (value) =>
      reader.matches(value) &&
      validListing(value) &&
      (running || value.source !== "live"),
  });
  // Do not keep a live preview on screen while waiting for the final revision.
  const data = !running && read.data?.source === "live" ? undefined : read.data;
  const file = data?.files.find((item) => item.id === selected);
  return (
    <div
      className="activity-changes"
      role="region"
      aria-label="Thay đổi theo file"
    >
      <div className="activity-line">
        <h3>
          Thay đổi{" "}
          {data &&
            data.source !== "unavailable" &&
            "· " + data.files.length + " file"}
        </h3>
        {data && <small>{date(data.observed_at)}</small>}
      </div>
      <ReadError label="Danh sách file" read={read} />
      {!data && !read.error && <p role="status">Đang tải danh sách file…</p>}
      {data && (
        <>
          {data.source === "live" ? (
            <p className="warning">
              Xem trước trực tiếp · Có thể thay đổi, chưa nghiệm thu. Base{" "}
              {short(data.base_sha)}
            </p>
          ) : data.source === "revision" ? (
            <p>
              Bản bàn giao · Đã ghim SHA từ mirror
              <br />
              <code>
                Base <span title={data.base_sha!}>{short(data.base_sha)}</span>{" "}
                → Head{" "}
                <span title={data.head_sha!}>{short(data.head_sha)}</span>
              </code>
            </p>
          ) : (
            <p className="muted">Chưa có dữ liệu để so sánh file.</p>
          )}
          {data.hidden > 0 && (
            <p className="warning">Đã ẩn {data.hidden} file.</p>
          )}
          {data.truncated && (
            <p className="warning">
              Danh sách giới hạn ở {data.files.length} file.
            </p>
          )}
          {data.source !== "unavailable" && !data.files.length && (
            <p className="muted">Chưa có thay đổi để hiển thị.</p>
          )}
          <div className="activity-files">
            {data.files.map((item) => {
              const split = item.path.lastIndexOf("/") + 1;
              return (
                <button
                  key={item.id}
                  type="button"
                  title={item.path}
                  aria-expanded={item.id === selected}
                  onClickCapture={focusAttemptTrigger}
                  onClick={() => select(item.id === selected ? null : item.id)}
                >
                  <strong className={item.status}>
                    {statusNames[item.status]}
                  </strong>
                  <bdi className="mono">
                    <span>{item.path.slice(0, split)}</span>
                    {item.path.slice(split)}
                  </bdi>
                </button>
              );
            })}
          </div>
          {selected && !file && data.source !== "unavailable" && (
            <p role="status">File đã chọn không còn trong danh sách.</p>
          )}
          {file && (
            <FilePreview
              key={[
                data.source,
                data.base_sha,
                data.head_sha,
                file.id,
                file.path,
              ].join(":")}
              {...reader}
              listing={data}
              file={file}
              refreshList={read.retry}
            />
          )}
        </>
      )}
    </div>
  );
}
