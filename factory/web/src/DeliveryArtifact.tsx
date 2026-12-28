import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import type { Attempt } from "./types";
import "./delivery-artifact.css";

const change = { added: "Thêm", modified: "Sửa", deleted: "Xóa" };
const reasons: Record<string, string> = {
  path: "đường dẫn bị hạn chế",
  sensitive: "có thể chứa dữ liệu nhạy cảm",
  binary: "không phải văn bản",
  special: "liên kết hoặc tệp đặc biệt",
  large: "vượt 256 KiB",
  lfs: "Git LFS",
};
type Pins = { base_sha: string; head_sha: string };
type Entry = {
  id: string;
  path: string;
  status: keyof typeof change;
  size: number;
  sha256: string;
};
type Archive = { filename: string; size: number; sha256: string };
type Manifest = Pins & {
  project_id: string;
  task_id: string;
  run_id: string | null;
  attempt_id: string;
  generation: string;
  status: string;
  checks_passed: number;
  product: { version: number; passed: number } | null;
  files: Entry[];
  excluded: Record<string, number>;
  download: Archive | null;
};
type Preview = Pins & {
  file: Entry;
  text: string;
  patch: string;
  truncated: boolean;
  redacted: boolean;
};

const mismatch = "Dữ liệu bàn giao không khớp. Hãy tải lại danh sách tệp.";

async function download(
  url: string,
  pins: Pins,
  archive: Archive,
  signal: AbortSignal,
) {
  const response = await fetch("/api" + url + "/download", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-Factory-Request": "1" },
    body: JSON.stringify({ ...pins, sha256: archive.sha256 }),
    signal,
  });
  if (!response.ok) throw new ApiError(response.status, response.statusText);
  if (
    response.headers.get("Content-Type") !== "application/zip" ||
    response.headers.get("X-Artifact-SHA256") !== archive.sha256
  )
    throw new Error(mismatch);
  const bytes = await response.arrayBuffer();
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  const sha = Array.from(digest, (n) => n.toString(16).padStart(2, "0")).join(
    "",
  );
  if (bytes.byteLength !== archive.size || sha !== archive.sha256)
    throw new Error(mismatch);
  if (signal.aborted) return;
  const link = document.createElement("a");
  link.href = URL.createObjectURL(
    new Blob([bytes], { type: "application/zip" }),
  );
  link.download = archive.filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function message(error: unknown) {
  if (error instanceof ApiError) {
    if ([401, 403].includes(error.status))
      return "Cần quyền chủ dự án để xem gói này.";
    if ([404, 409].includes(error.status))
      return "Gói chưa sẵn sàng hoặc phiên bản đã đổi. Kiểm tra SHA, kết quả CI và giới hạn dung lượng.";
  }
  return error instanceof Error && error.message === mismatch
    ? mismatch
    : "Không đọc được gói bàn giao. Vui lòng thử lại.";
}

export default function DeliveryArtifact({
  project,
  item,
}: {
  project: string;
  item: Attempt;
}) {
  const [report, setReport] = useState<Manifest>();
  const [selected, setSelected] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const [diff, showDiff] = useState(false);
  const [error, fail] = useState("");
  const [busy, setBusy] = useState("");
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);

  const pins = { base_sha: item.base_sha!, head_sha: item.head_sha! };
  const path = "/projects/" + project + "/attempts/" + item.id + "/artifact";
  const filename =
    "factory-" +
    item.id.slice(0, 12) +
    "-" +
    pins.head_sha.slice(0, 12) +
    ".zip";
  const query = "?" + new URLSearchParams(pins);
  const matches = (data: Pins) =>
    data.base_sha === pins.base_sha && data.head_sha === pins.head_sha;
  const file = report?.files.find((f) => f.id === selected);
  const archive = report?.download;
  const excluded = Object.entries(report?.excluded ?? {});

  function clear() {
    controller.current?.abort();
    setReport(undefined);
    setPreview(undefined);
    setBusy("");
    fail("");
  }

  async function request(
    label: string,
    work: (signal: AbortSignal) => Promise<void>,
  ) {
    controller.current?.abort();
    controller.current = new AbortController();
    const { signal } = controller.current;
    fail("");
    setBusy(label);
    try {
      await work(signal);
    } catch (error) {
      if (!signal.aborted) {
        clear();
        fail(message(error));
      }
    } finally {
      if (!signal.aborted) setBusy("");
    }
  }

  function read() {
    clear();
    void request("Đang xác minh gói…", async (signal) => {
      const next = await api<Manifest>(path + query, undefined, "GET", signal);
      if (signal.aborted) return;
      if (
        !matches(next) ||
        next.project_id !== project ||
        next.task_id !== item.task_id ||
        next.run_id !== item.run_id ||
        next.attempt_id !== item.id ||
        next.generation !== item.generation ||
        next.status !== item.status ||
        next.checks_passed !== item.checks.length ||
        (next.download && next.download.filename !== filename)
      )
        throw new Error(mismatch);
      setReport(next);
      setSelected(next.files[0]?.id ?? "");
    });
  }

  function inspect(entry: Entry) {
    void request("Đang đọc tệp…", async (signal) => {
      const result = await api<Preview>(
        path + "/files/" + entry.id + query,
        undefined,
        "GET",
        signal,
      );
      if (signal.aborted) return;
      if (
        !matches(result) ||
        result.file.id !== entry.id ||
        result.file.sha256 !== entry.sha256
      )
        throw new Error(mismatch);
      setPreview(result);
      showDiff(false);
    });
  }

  return (
    <section className="delivery-artifact" aria-label="Gói bàn giao">
      <header>
        {report && <h4>Gói bàn giao</h4>}
        <button disabled={!!busy} onClick={read}>
          {report ? "Làm mới gói" : "Xem gói bàn giao"}
        </button>
        {report || busy ? (
          <button onClick={clear}>{busy ? "Hủy" : "Thu gọn"}</button>
        ) : (
          <small>Xem văn bản và tải bản vá theo SHA.</small>
        )}
      </header>
      {busy && <p role="status">{busy}</p>}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {report && (
        <>
          <div>
            <strong
              className={report.status === "review" ? "warning" : "success"}
            >
              {report.status === "review" ? "Chưa nghiệm thu" : "Đã nghiệm thu"}
            </strong>
            {" · "}
            <code>
              {report.base_sha.slice(0, 12)} → {report.head_sha.slice(0, 12)}
            </code>
            <p>
              {report.checks_passed} kiểm tra đạt trên head
              {report.product &&
                ` · ${report.product.passed} tiêu chí đạt (đánh giá v${report.product.version})`}
            </p>
            <p className="muted">
              Gói chỉ chứa bản vá và thông tin xác minh. Tải về không thay đổi
              trạng thái nghiệm thu.
            </p>
          </div>
          {excluded.length > 0 ? (
            <p className="warning" role="status">
              Đã ẩn {excluded.reduce((count, [, n]) => count + n, 0)} tệp
              {" ("}
              {excluded.map(([key, n]) => n + " " + reasons[key]).join(", ")}).
              Không thể tải ZIP khi thiếu tệp.
            </p>
          ) : (
            !file && <p>Không có tệp thay đổi giữa hai phiên bản.</p>
          )}
          {archive && (
            <div className="artifact-package">
              <small>
                {archive.filename} · {archive.size.toLocaleString("vi-VN")} byte
              </small>
              <small>
                SHA-256 <code>{archive.sha256}</code>
              </small>
              {globalThis.crypto?.subtle ? (
                <button
                  disabled={!!busy}
                  onClick={() =>
                    void request("Đang xác minh ZIP…", (signal) =>
                      download(path, pins, archive, signal),
                    )
                  }
                >
                  Tải ZIP
                </button>
              ) : (
                <p className="warning">
                  Mở Factory qua HTTPS hoặc localhost để xác minh SHA-256 trước
                  khi tải.
                </p>
              )}
            </div>
          )}
          {file && (
            <>
              <div className="artifact-picker">
                <label>
                  Tệp thay đổi ({report.files.length})
                  <select
                    value={selected}
                    disabled={!!busy}
                    onChange={(event) => {
                      setSelected(event.target.value);
                      setPreview(undefined);
                    }}
                  >
                    {report.files.map((entry) => (
                      <option key={entry.id} value={entry.id}>
                        {change[entry.status]} · {entry.path}
                      </option>
                    ))}
                  </select>
                </label>
                <button disabled={!!busy} onClick={() => inspect(file)}>
                  Xem tệp
                </button>
              </div>
              {preview && (
                <div>
                  <p>
                    <bdi>{file.path}</bdi> · {file.size.toLocaleString("vi-VN")}{" "}
                    byte
                    {file.status === "deleted" ? " · Bản trước khi xóa" : ""}
                  </p>
                  <button disabled={!!busy} onClick={() => showDiff(!diff)}>
                    {diff ? "Xem nội dung tệp" : "Xem diff của tệp"}
                  </button>
                  {diff && (preview.truncated || preview.redacted) && (
                    <p className="warning">Diff đã được rút gọn hoặc lọc.</p>
                  )}
                  <pre tabIndex={0} dir="ltr">
                    {diff
                      ? preview.patch || "Nội dung không thay đổi."
                      : preview.text || "Tệp trống."}
                  </pre>
                </div>
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}
