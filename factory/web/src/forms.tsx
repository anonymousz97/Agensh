import { useState, type FormEvent } from "react";
import { api } from "./api";
import { Modal } from "./components";
import type { Project, Task } from "./types";

export function ProjectForm({
  close,
  saved,
  root,
}: {
  close: () => void;
  saved: () => void;
  root: string;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      await api("/projects", {
        name: form.get("name"),
        repository: form.get("repository"),
        base_branch: form.get("base"),
        checks: JSON.parse(String(form.get("checks"))),
      });
      saved();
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
        <label>
          Đường dẫn repository
          <input
            name="repository"
            required
            placeholder={`${root}/camera-ai-application`}
          />
          <small>Thư mục được phép: {root}</small>
        </label>
        <label>
          Base branch
          <input name="base" defaultValue="main" required />
        </label>
        <label>
          Acceptance commands (JSON argv)
          <textarea
            name="checks"
            rows={4}
            defaultValue={
              '[["python3", "-m", "compileall", "-q", "libs/contracts/src"]]'
            }
            required
          />
          <small>
            Chạy trong clone riêng, không qua shell. Chỉ kết nối repository bạn
            tin cậy.
          </small>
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
  tasks,
  item,
  close,
  saved,
}: {
  project: Project;
  tasks: Task[];
  item?: Task;
  close: () => void;
  saved: () => void;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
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
          dependencies: form.getAll("dependencies"),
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
        </label>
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
          <label>
            Phụ thuộc
            <select
              name="dependencies"
              multiple
              defaultValue={item?.dependencies ?? []}
            >
              {tasks
                .filter((t) => t.id !== item?.id)
                .map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.title}
                  </option>
                ))}
            </select>
          </label>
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
