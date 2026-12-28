# Tiếp tục kiểm tra từ checkpoint của worker

Khi worker đã hoàn thành lượt viết mã và tạo commit, sự cố trong lúc
chạy kiểm tra có thể khiến lượt đó dừng trước khi bàn giao. Factory giữ
commit trong mirror riêng của dự án. Một operator có thể yêu cầu kiểm
tra lại **đúng commit ấy** trong clone mới mà không gọi lại agent viết mã.

## Thao tác trong Sessions

1. Chọn dự án và run. Mở **Xem attempt** của lượt bị ngắt.
2. Trong **Checkpoint của worker**, đối chiếu generation, thời điểm, base và
   head. Dùng **Xem diff đã lưu** để đọc thay đổi. Với một bước kế hoạch,
   kiểm tra cả danh sách lượt đầu vào đã qua Tester. Số lệnh và mã thoát
   đã ghi nhận chỉ cho biết tiến độ trước sự cố.
3. Nếu trạng thái là `unknown`, giữ nguyên slot và thu thập bằng chứng.
   Làm theo [quy trình đối soát trên máy worker](factory-recovery.md#khi-lệnh-chưa-có-kết-quả-rõ-ràng).
   Chỉ sau khi xác nhận tiến trình, tiến trình con và container đã dừng mới
   dùng `factory recover` kèm lý do và `--confirm-stopped`. Lệnh này chuyển
   lượt cũ sang `failed`. Người vận hành vẫn phải chọn bước tiếp theo.
4. Khi trạng thái cho phép, chọn **Chạy lại toàn bộ kiểm tra**. Lượt mới dùng
   runtime `checks`, slot và generation mới. Lượt gốc liên kết tới lượt mới,
   giữ nguyên phiên và token đã ghi nhận. Lựa chọn **Giao lại cho agent**
   sẽ khởi động công việc mới và có thể tiêu thêm token.
5. Theo dõi bộ lệnh và review như bình thường. Nếu quy trình yêu cầu Tester,
   Factory cấp một lượt độc lập sau khi toàn bộ lệnh đạt. Tester có thể phải
   chờ quota hoặc ngân sách. Xem [cách tiếp tục bước Tester](factory-recovery.md#khi-chưa-chạy-xong-tester).

Mỗi checkpoint chỉ được dùng cho một yêu cầu tiếp tục. Nếu lượt mới đã nhận
lệnh rồi thất bại, kiểm tra bằng chứng trước khi giao lại. Khi chưa có biên
nhận, quy tắc tự giao lại có giới hạn của run local vẫn áp dụng. Lượt được
giao lại chỉ có quyền chạy kiểm tra. Luôn dùng liên kết tới lượt mới nhất
trên checkpoint để theo dõi.

## Phạm vi áp dụng

| Trường hợp | Điều kiện |
| --- | --- |
| Lượt viết mã đầu tiên | Codex trực tiếp, Agensh ACP hoặc Antigravity có quyền ghi workspace, xác nhận hoàn tất, có commit sạch khác base và còn đủ bằng chứng. Hỗ trợ lệnh trực tiếp và Project Run đang chạy |
| Kế hoạch `integrated` hoặc `parallel` | Bước triển khai đã duyệt, proposal và base còn khớp. Mọi đầu vào phải đúng SHA đã ghim, vẫn ở trạng thái staged, đủ kiểm tra và kết luận của Tester. Khi nghiệm thu, Factory kiểm tra lại cả kế hoạch |
| GitHub | Người đã giao việc ban đầu thực hiện. Chỉ áp dụng khi chưa có bàn giao ra ngoài. Nếu đã có bản ghi CI nội bộ, bản ghi phải ở trạng thái bị chặn, xác nhận chưa publish, chưa có ý định push, PR, quyết định, lease hay lịch đồng bộ. Worker kiểm tra lại CI cũ đã dừng, danh tính repo và base trước khi chạy CI cho cả base và head |
| Gitea, sync, bước lập kế hoạch, lượt chỉ đọc, sửa lỗi hoặc sửa theo review | Không cấp checkpoint viết mã cho các lượt này. Dùng luồng khôi phục phù hợp với trạng thái hiện tại của lượt |
| Hết quota hoặc gián đoạn giữa lượt model | Không sử dụng phần sửa dang dở. Nếu chưa có xác nhận hoàn tất và commit sạch, xử lý quota và kiểm tra phiên cũ trước khi giao lại |
| Đã có đủ kết quả kiểm tra hoặc đã publish | Xem lỗi, Tester, review hoặc [đối soát GitHub](factory-recovery.md#đối-soát-github). Không gửi lại yêu cầu publish từ checkpoint |

Quyền của người giao, phiên bản task, run, chính sách, lệnh setup và kiểm
tra phải còn phù hợp. Thay đổi nhánh gốc, checkout bẩn, receipt bị thiếu,
process group còn sống hoặc dấu hiệu đã bàn giao đều chặn tiếp tục.
Không chỉnh sửa workspace cũ, tệp receipt, ref hay SQL để vượt qua kiểm tra.

Lượt mới luôn thực hiện lại phần chuẩn bị theo cấu hình và toàn bộ kiểm tra.
Các mã thoát tạm thời không thay thế kết quả CI. Quy tắc duyệt độc lập,
đường dẫn được bảo vệ, kiểm tra bắt buộc trên GitHub và xác nhận merge
vẫn áp dụng. Task chỉ được tính hoàn thành khi kết quả được nghiệm thu.

## API và bằng chứng

Đọc `GET /api/projects/{project_id}/attempts/{attempt_id}` trong phiên đã đăng nhập.
Trường `checkpoint` có thể là `null` hoặc mang trạng thái `unavailable` khi
không có bằng chứng dùng được. `unknown` yêu cầu đối soát, `restricted` thiếu
quyền, `blocked` kèm lý do, `resumed` có `next_id`. Chỉ gửi lệnh khi
`state` là `ready` và `can_resume` là `true`.

Gửi `POST /api/projects/{project_id}/attempts/{attempt_id}/resume-checkpoint`
với header `X-Factory-Request: 1`, quyền owner hoặc operator và JSON theo mẫu.
Dùng `version`, `generation`, `base_sha`, `head_sha` trong checkpoint và
`run_id` của lượt gốc. Với lượt trực tiếp, gửi `run_id` bằng `null`.

```json
{
  "version": 5,
  "run_id": "11111111111111111111111111111111",
  "generation": "22222222222222222222222222222222",
  "base_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "head_sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "idempotency_key": "75b24cc6-1550-44ad-9dc4-70b0d5333d36"
}
```

HTTP 202 trả về lượt kiểm tra đã xếp hàng. Nếu mất phản hồi, gửi lại cùng
dữ liệu, cùng tài khoản và cùng khóa dài 8–60 ký tự để nhận lại lệnh
ban đầu. Khi gặp HTTP 409, tải lại lượt và đối chiếu bằng chứng. Trình duyệt
không cần đường dẫn nội bộ, log riêng, thông tin đăng nhập hay Docker.

Runner ghi `checkpoint.saved` khi ghim commit vào
`refs/factory/checkpoints/<attempt_id>` trong mirror. Nếu không thể tạo ref,
runner có thể tiếp tục kiểm tra bình thường và ghi `checkpoint.skipped`.
Lệnh tiếp tục ghi `checkpoint.resumed` gắn người thực hiện và lượt mới với
lượt gốc. Ref riêng không di chuyển nhánh đích hoặc checkout của người dùng.

[Sao lưu và khôi phục](factory-backup.md) giữ ref và lịch sử. Workspace
đã nghỉ sau restore không còn đủ bằng chứng thực thi để dùng lại checkpoint.
Các ref được giữ cùng mirror. Phiên bản này chưa tự xóa ref theo thời gian,
vì vậy cần theo dõi dung lượng đĩa của dự án và bản sao lưu.

## Kiểm tra tính năng

Chạy trong thư mục `factory/` sau khi cài môi trường. Các ca dùng Git thật,
CLI giả lập và máy chủ GitHub giả lập. Ca GitHub mô phỏng lệnh trong container.
Bài Chromium kiểm tra bàn phím, màn hình hẹp, khả năng truy cập và lượng token.

```sh
uv run --locked pytest -c pyproject.toml tests/test_checkpoints.py
npm --prefix web run build
FACTORY_E2E_PORT=8912 npm --prefix web run test:e2e -- checkpoints.spec.ts
```
