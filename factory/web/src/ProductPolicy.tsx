export function ProductPolicy({ enabled = false }: { enabled?: boolean }) {
  return (
    <label className="form-check">
      <input
        type="checkbox"
        name="require_product_acceptance"
        defaultChecked={enabled}
      />
      <span>
        Bắt buộc đối chiếu từng tiêu chí nghiệm thu
        <small>
          Áp dụng cho run mới và công việc ngoài run. Chủ dự án ghi lại kết quả
          từng dòng tiêu chí trên đúng commit rồi mới duyệt.
        </small>
      </span>
    </label>
  );
}
