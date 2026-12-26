import { useState } from "react";
import type { Project } from "./types";
import { useObserved } from "./useObserved";

export type WorkspaceAdvice = {
  setup_count: number;
  suggestions?: string[][];
  timeout: number;
  duration: number;
  samples: number;
};

export function useWorkspaceAdvice(project?: Project) {
  return useObserved<WorkspaceAdvice>(
    project ? "/projects/" + project.id + "/workspace" : "",
    0,
  );
}

export function Preparation({ project }: { project?: Project }) {
  const { data, error } = useWorkspaceAdvice(project);
  const [text, update] = useState(
    JSON.stringify(project?.setup ?? [], null, 2),
  );
  const suggestions = data?.suggestions ?? [];
  return (
    <div>
      <label>
        Lệnh chuẩn bị (JSON argv)
        <textarea
          name="setup"
          rows={text === "[]" ? 2 : 5}
          value={text}
          onChange={(e) => update(e.target.value)}
          required
        />
        <small>
          Chạy trong từng bản sao cục bộ trước khi giao agent hoặc kiểm thử. Chỉ
          dùng lệnh tin cậy, không ghi bí mật. Để [] nếu không cần. Run đã tạo
          giữ nguyên cấu hình.
        </small>
      </label>
      {error && (
        <small role="status">Chưa lấy được gợi ý cho kho mã này.</small>
      )}
      {!project && (
        <small>Có thể lấy gợi ý từ lockfile sau khi kết nối dự án.</small>
      )}
      {suggestions.length > 0 && (
        <details>
          <summary>Gợi ý từ lockfile · {suggestions.length} lệnh</summary>
          <pre>{JSON.stringify(suggestions, null, 2)}</pre>
          <button
            type="button"
            onClick={() => update(JSON.stringify(suggestions, null, 2))}
          >
            Điền thay nội dung trên
          </button>
          <small>
            Kiểm tra lệnh trước khi lưu. Factory chỉ chạy lệnh sau khi bạn lưu
            và giao việc.
          </small>
        </details>
      )}
    </div>
  );
}
