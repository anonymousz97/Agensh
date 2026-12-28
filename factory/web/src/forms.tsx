import { useEffect, useState, type FormEvent } from "react";
import { api } from "./api";
import { Preparation } from "./Preparation";
import { ProductPolicy } from "./ProductPolicy";
import { OverrideFields, modelChoice } from "./ModelFields";
import { Modal } from "./components";
import type { Project, Task, RunRecord } from "./types";

export function ProjectForm({
  close,
  saved,
  root,
}: {
  close: () => void;
  saved: (project: Project) => void;
  root: string;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [sources, setSources] = useState<{ alias: string; url: string }[]>([]);
  const [source, setSource] = useState("");
  useEffect(() => {
    let active = true;
    api<typeof sources>("/repositories")
      .then((result) => {
        if (active) setSources(result);
      })
      .catch((reason) => {
        if (active) setError(String(reason));
      });
    return () => {
      active = false;
    };
  }, []);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const created = await api<Project>("/projects", {
        name: form.get("name"),
        repository: source || form.get("repository"),
        base_branch: form.get("base"),
        require_pr: form.has("require_pr"),
        require_product_acceptance: form.has("require_product_acceptance"),
        checks: JSON.parse(String(form.get("checks"))),
        setup: JSON.parse(String(form.get("setup"))),
      });
      saved(created);
      close();
    } catch (error) {
      setError(String(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title="Kết nối dự án" close={close}>
      <form onSubmit={submit} className="form">
        <p className="muted">
          Factory tạo mirror riêng. Checkout nguồn của bạn được giữ nguyên.
        </p>
        <label>
          Tên dự án
          <input
            autoFocus
            name="name"
            required
            maxLength={120}
            placeholder="Camera AI Application"
          />
        </label>
        {sources.length > 0 && (
          <label>
            Nguồn đã đăng ký
            <select value={source} onChange={(e) => setSource(e.target.value)}>
              <option value="">Thư mục cục bộ</option>
              {sources.map((row) => (
                <option key={row.alias} value={row.url}>
                  {row.alias}
                </option>
              ))}
            </select>
            {source && <small>{source}</small>}
          </label>
        )}
        {!source && (
          <label>
            Đường dẫn repository
            <input
              name="repository"
              required
              placeholder={`${root}/camera-ai-application`}
            />
            <small>Thư mục được phép: {root}</small>
          </label>
        )}
        <label>
          Base branch
          <input name="base" defaultValue="main" required />
        </label>
        <label>
          Acceptance commands (JSON argv)
          <textarea name="checks" rows={4} defaultValue="[]" required />
          <small>
            Ví dụ <code>[["npm","test"]]</code>. Cần ít nhất một lệnh trước khi
            giao việc. Các lệnh chạy trong clone riêng. Chỉ kết nối repository
            tin cậy.
          </small>
        </label>
        <Preparation />
        <ProductPolicy />
        <label className="form-check">
          <input type="checkbox" name="require_pr" />
          <span>
            Bắt buộc PR Gitea hoặc GitHub cho mọi lượt bàn giao
            <small>
              Cần Docker và một chủ dự án khác để duyệt. Chính sách áp dụng cả
              khi đồng bộ nguồn. GitHub cần bật riêng trong Cấu hình.
            </small>
          </span>
        </label>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        <button className="primary" disabled={busy}>
          {busy ? "Đang tạo mirror…" : "Kết nối dự án"}
        </button>
      </form>
    </Modal>
  );
}

export function TaskForm({
  project,
  run,
  tasks,
  item,
  close,
  saved,
}: {
  project: Project;
  tasks: Task[];
  run: RunRecord | null;
  item?: Task;
  close: () => void;
  saved: () => void;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [search, setSearch] = useState("");
  const [options, setOptions] = useState(tasks);
  const [selected, setSelected] = useState(item?.dependencies ?? []);
  const [optionError, setOptionError] = useState("");
  useEffect(() => {
    let active = true;
    const timer = setTimeout(async () => {
      try {
        const query = new URLSearchParams({ limit: "100" });
        if (search.trim()) query.set("search", search.trim());
        const page = await api<{ items: Task[] }>(
          `/projects/${project.id}/tasks/page?${query}`,
        );
        if (active) {
          setOptions(page.items);
          setOptionError("");
        }
      } catch (error) {
        if (active) setOptionError(String(error));
      }
    }, 200);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [project.id, search]);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await api(
        `/projects/${project.id}/tasks${item ? "/" + item.id : ""}`,
        {
          title: form.get("title"),
          description: form.get("description"),
          criteria: form.get("criteria"),
          priority: form.get("priority"),
          dependencies: selected,
          agent: {
            role: form.get("role") || null,
            kind: form.get("kind"),
            complexity: form.get("complexity"),
            ...modelChoice(form, item?.agent),
          },
          ...(item ? { version: item.version } : {}),
        },
        item ? "PUT" : "POST",
      );
      saved();
      close();
    } catch (error) {
      setError(String(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title={item ? "Chỉnh sửa công việc" : "Tạo công việc"} close={close}>
      <form onSubmit={submit} className="form">
        <label>
          Tiêu đề
          <input
            autoFocus
            name="title"
            required
            maxLength={200}
            defaultValue={item?.title}
          />
        </label>
        <label>
          Mô tả
          <textarea
            name="description"
            rows={4}
            defaultValue={item?.description}
            placeholder="Mục tiêu, phạm vi và ngữ cảnh cho agent…"
          />
        </label>
        <label>
          Tiêu chí nghiệm thu
          <textarea
            name="criteria"
            required
            rows={3}
            defaultValue={item?.criteria}
            placeholder="Kết quả nào chứng minh công việc hoàn tất?"
          />
          {(run?.require_product_acceptance ??
            project.require_product_acceptance) && (
            <small>
              Mỗi dòng là một tiêu chí riêng cần đối chiếu khi duyệt.
            </small>
          )}
        </label>
        <OverrideFields
          project={project.id}
          task={item?.agent}
          forTask
          antigravity={run?.runtime === "antigravity" ? run.model : null}
        />
        <div className="form-grid">
          <label>
            Ưu tiên
            <select name="priority" defaultValue={item?.priority ?? "normal"}>
              <option value="low">Thấp</option>
              <option value="normal">Bình thường</option>
              <option value="high">Cao</option>
              <option value="urgent">Khẩn cấp</option>
            </select>
          </label>
          <div>
            <label>
              Tìm công việc phụ thuộc
              <input
                value={search}
                maxLength={200}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Tên hoặc ID task"
              />
            </label>
            <label>
              Phụ thuộc
              <select
                name="dependencies"
                multiple
                value={selected}
                onChange={(e) =>
                  setSelected(
                    Array.from(e.target.selectedOptions, (o) => o.value),
                  )
                }
              >
                {selected
                  .filter((id) => !options.some((t) => t.id === id))
                  .map((id) => (
                    <option key={id} value={id}>
                      {tasks.find((t) => t.id === id)?.title ?? id}
                    </option>
                  ))}
                {options
                  .filter((t) => t.id !== item?.id)
                  .map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.title}
                    </option>
                  ))}
              </select>
            </label>
            {optionError && <small role="alert">{optionError}</small>}
          </div>
        </div>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        <button className="primary" disabled={busy}>
          {busy ? "Đang lưu…" : "Lưu công việc"}
        </button>
      </form>
    </Modal>
  );
}
