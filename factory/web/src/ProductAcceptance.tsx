import { useState } from "react";
import { api } from "./api";
import { date, short } from "./components";
import type { Attempt } from "./types";
import "./product.css";

const outcomes = {
  pending: "Chưa đánh giá",
  pass: "Đạt",
  fail: "Không đạt",
  blocked: "Chưa thể kiểm tra",
};

type Criterion = {
  id: string;
  title: string;
  step: number | null;
  text: string;
  status: keyof typeof outcomes;
  note?: string;
  check_index: number | null;
};

export type ProductReview = {
  head_sha: string;
  revision: string;
  version: number;
  actor: string | null;
  recorded_at: number | null;
  criteria: Criterion[];
  editable: boolean;
  stale: boolean;
  checks_ok: boolean;
  ready: boolean;
  passed: number;
};

export default function ProductAcceptance({
  project,
  item,
  report,
  disabled,
  editing,
  saved,
}: {
  project: string;
  item: Attempt;
  report: ProductReview;
  disabled: boolean;
  editing: (value: boolean) => void;
  saved: (result: ProductReview) => void;
}) {
  const [draft, setDraft] = useState<ProductReview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const entries = draft?.criteria ?? report.criteria;
  const conflict =
    !!draft &&
    (draft.revision !== report.revision || draft.version !== report.version);
  const locked = busy || disabled || conflict || !report.checks_ok;
  const invalid = entries.some(
    (entry) =>
      entry.status !== "pending" && (entry.note?.trim().length ?? 0) < 5,
  );

  function change(index: number, fields: Partial<Criterion>) {
    const criteria = entries.map((entry, n) =>
      n === index ? { ...entry, ...fields } : entry,
    );
    setDraft({ ...report, criteria });
    editing(true);
    setError("");
  }

  function discard() {
    setError("");
    setDraft(null);
    editing(false);
  }

  async function save() {
    if (locked || invalid || !report.editable) return;
    setBusy(true);
    setError("");
    try {
      const result = await api<ProductReview>(
        "/projects/" + project + "/attempts/" + item.id + "/product-acceptance",
        {
          version: report.version,
          head_sha: report.head_sha,
          revision: report.revision,
          entries: entries.map(({ id, status, note, check_index }) => ({
            id,
            status,
            note,
            check_index,
          })),
        },
        "PUT",
      );
      saved(result);
      discard();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section aria-label="Nghiệm thu sản phẩm" className="product-review">
      <header>
        <h3>Nghiệm thu sản phẩm</h3>
        <span
          role="status"
          className={report.ready ? "product-complete" : undefined}
        >
          {report.passed}/{report.criteria.length} tiêu chí đạt
        </span>
      </header>
      <p>
        Commit <code>{short(report.head_sha)}</code>
        {report.actor && report.recorded_at && (
          <>
            {" "}
            · {report.actor} · {date(report.recorded_at)}
          </>
        )}
      </p>
      {report.stale && (
        <p role="alert" className="error">
          Tiêu chí hoặc bản kiểm tra đã thay đổi. Cần đánh giá lại.
        </p>
      )}
      {!report.checks_ok && (
        <p role="alert" className="error">
          Chưa đủ kết quả kiểm tra đúng commit.
        </p>
      )}
      {report.editable && (
        <small>
          Ghi kết quả quan sát được cho từng tiêu chí, ít nhất 5 ký tự. Có thể
          lưu từng phần. Chỉ chủ dự án đọc được nội dung bằng chứng.
        </small>
      )}
      {entries.map((entry, i) => (
        <fieldset key={entry.id} className="form" disabled={locked}>
          <legend>
            {entry.step != null && (
              <small>
                Bước {entry.step} · {entry.title}
              </small>
            )}
            <strong>
              {i + 1}. {entry.text}
            </strong>
          </legend>
          {report.editable ? (
            <>
              <div className="form-grid">
                <label>
                  Kết quả
                  <select
                    value={entry.status}
                    onChange={(e) => {
                      const status = e.target.value as Criterion["status"];
                      change(
                        i,
                        status === "pending"
                          ? { status, note: "", check_index: null }
                          : { status },
                      );
                    }}
                  >
                    {Object.entries(outcomes).map(([key, label]) => (
                      <option key={key} value={key}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
                {entry.status !== "pending" && (
                  <label>
                    Đối chiếu
                    <select
                      value={entry.check_index ?? ""}
                      onChange={(e) =>
                        change(i, {
                          check_index:
                            e.target.value === ""
                              ? null
                              : Number(e.target.value),
                        })
                      }
                    >
                      <option value="">Kiểm tra thủ công</option>
                      {item.checks.map((check, n) => (
                        <option key={n} value={n}>
                          Lệnh {n + 1} ·{" "}
                          {check.command.slice(0, 2).join(" ").slice(0, 45)}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
              </div>
              {entry.status !== "pending" && (
                <label>
                  Bằng chứng
                  <textarea
                    rows={2}
                    value={entry.note ?? ""}
                    minLength={5}
                    maxLength={500}
                    placeholder="Tình huống đã thử và kết quả thực tế"
                    onChange={(e) => change(i, { note: e.target.value })}
                  />
                </label>
              )}
            </>
          ) : (
            <div>
              <strong>{outcomes[entry.status]}</strong>
              {entry.check_index != null && (
                <> · Lệnh {entry.check_index + 1}</>
              )}
              {entry.note && <p>{entry.note}</p>}
            </div>
          )}
        </fieldset>
      ))}
      {conflict && (
        <p role="alert" className="error">
          Đã có đánh giá mới. Bỏ thay đổi tại đây để xem bản vừa lưu.
        </p>
      )}
      {report.editable && (
        <>
          {!draft && !report.ready && report.passed === entries.length && (
            <p>
              Chủ dự án duyệt bản này cần tự kiểm tra và xác nhận lại các bằng
              chứng.
            </p>
          )}
          <div className="product-actions">
            <button
              type="button"
              disabled={
                locked ||
                invalid ||
                (!draft && (report.passed !== entries.length || report.ready))
              }
              onClick={() => void save()}
            >
              {busy ? "Đang lưu…" : "Lưu đánh giá"}
            </button>
            {draft && (
              <button type="button" disabled={busy} onClick={discard}>
                Bỏ thay đổi
              </button>
            )}
          </div>
        </>
      )}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
    </section>
  );
}
