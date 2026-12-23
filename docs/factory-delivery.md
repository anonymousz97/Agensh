# Nghiệm thu thay đổi trong Factory

## Điều kiện của một PR

Mỗi run Gitea dùng repository private riêng, tạo từ mirror của dự án.
Runner dùng cổng loopback của container đã xác minh nhãn. Không có bước
đẩy thay đổi sang repository nguồn.

Factory đặt ba trạng thái bắt buộc trên PR. `factory/current-base` kiểm tra
bản gốc, `factory/acceptance` kiểm tra bản đề xuất và `factory/review` phản ánh
quyết định của người duyệt. Cả ba phải do tài khoản dịch vụ của run ghi.
Runner yêu cầu một approval độc lập, tắt push trực tiếp lên nhánh chính và
chỉ gửi lệnh fast-forward với `head_commit_id` đã duyệt. Workflow và review
của các pack benchmark vẫn có hành vi mặc định cũ.

## Kiểm chứng với Gitea 1.22.6

Ngày 2026-12-23, trên một repository dùng một lần, sau khi approve commit A
rồi push B, lần đọc đầu tiên trả về `APPROVED`, `stale=false` và
`dismissed=false` với `commit_id` vẫn là A. Với `dismiss_stale_approvals`
và cả ba status được đặt thành công trong probe, API nhận merge B khi chỉ có
approval A. Phép thử không tác động tới repo nguồn.

Cấu hình mới bật cả `ignore_stale_approvals` và `dismiss_stale_approvals`.
Khi lặp lại, đã thấy cả hai trường hợp cờ vẫn false hoặc đã chuyển true.
Không dựa vào thời điểm Gitea đồng bộ hai cờ này. Factory đối chiếu trực tiếp
người duyệt, review ID, commit ID, quyết định cuối cùng, head, base và
trạng thái CI ngay trước khi merge. Lệnh cố tình ghim SHA A sau khi push B
bị Gitea từ chối. Khi đủ bằng chứng cho B, merge commit trùng SHA B.

Trong lần thử nâng cấp Linux, API đã đọc được ref trước khi tác vụ nền
xử lý push hoàn tất. Gitea trả HTTP 405 khi nhận lệnh merge, task vẫn chờ
duyệt. Sau mỗi push, Factory đợi `gitea manager flush-queues` xác nhận trên
đúng container riêng của run rồi mới kiểm tra SHA và mở PR. Lệnh này yêu
cầu Gitea [xử lý hàng đợi đồng bộ](https://github.com/go-gitea/gitea/blob/v1.22.6/modules/queue/manager.go#L77-L91).
Không tự gửi lại merge chỉ vì nhận 405. Bốn run riêng liên tiếp sau sửa
đã merge đúng SHA, các thử nghiệm luôn dùng tài khoản thứ hai để duyệt.
Nếu không xác nhận được publication, xem [quy trình đối soát](factory-recovery.md).

Chạy lại kiểm chứng từ thư mục gốc, với Docker và hai image cục bộ đã có.

```sh
FACTORY_TEST_GITEA=1 uv run --project factory --locked pytest -c factory/pyproject.toml \
  factory/tests/test_forge_policy.py factory/tests/test_stack.py \
  factory/tests/test_isolated_ci.py -q -s
```
