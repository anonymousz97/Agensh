# ADR 001 · Ghép nhánh đã kiểm tra và giữ một lần duyệt cuối

Ngày 27/12/2026 · Đã áp dụng trên nhánh phát triển

## Bối cảnh

Một mục tiêu có thể cần nhiều phần thay đổi độc lập. Nếu tất cả các bước
dùng cùng thư mục, một lượt kiểm tra có thể vô tình đọc thay đổi của
lượt khác. Nếu ghép từng phần vào nhánh đích ngay khi Tester đồng ý,
chủ dự án mất khả năng xem toàn bộ thay đổi trước khi quyết định.

## Quyết định

Chế độ `parallel` dùng đồ thị phụ thuộc đã duyệt. Mỗi lượt có clone,
generation và nhánh riêng. Gốc của kế hoạch là commit Planner đã đọc.
Worker xác minh các đầu vào theo task, kế hoạch, dự án, run và SHA.
Tester độc lập đọc đúng commit đã qua các lệnh nghiệm thu. Bước đủ điều
kiện có thể nhận các commit đã kiểm tra ngay khi còn slot.

Worker ghép trong clone riêng theo thứ tự bước. Nếu còn nhiều nhánh cuối
độc lập, người duyệt xác nhận thêm một bước tích hợp khi duyệt kế hoạch.
Xung đột chưa giải quyết và thay đổi nhánh gốc đều phải xử lý trước khi
bàn giao. Chỉ nghiệm thu cuối mới cho phép cập nhật mirror và ghi nhận
tất cả các bước hoàn tất. Gitea vẫn cần chủ dự án độc lập duyệt PR.

Khi worker dừng, chỉ cấp lại một lượt nội bộ có bằng chứng chưa chuyển
lệnh cho bên thực thi. Mỗi lần cấp lại có định danh mới, cùng hồ sơ,
gốc Git và phạm vi. Lượt có thể đã chạy giữ trạng thái cần đối soát.

## Đánh đổi

Chạy tuần tự theo `integrated` vẫn là mặc định trên UI cho run dùng agent.
Đây là lựa chọn phù hợp khi các bước thường xuyên sửa cùng vùng mã.
Chế độ `verified` dùng cho dự án cần duyệt từng việc. Chạy song song có
thể tăng số clone, chi phí tích hợp và số phiên Tester. Một lần duyệt
cuối không bảo đảm chỉ phát sinh một phiên hay không có câu hỏi.

Xem [hợp đồng API](../factory-contracts.md),
[ca thử tích hợp](../../factory/tests/test_parallel_plan.py) và
[ca thử phục hồi](../../factory/tests/test_safe_recovery.py).
