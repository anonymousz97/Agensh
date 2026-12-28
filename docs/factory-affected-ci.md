# Affected CI cho Agensh

Chủ dự án có thể bật phản hồi sớm cho repo Agensh. Sau khi có commit,
worker xem phần thay đổi so với base, đề xuất nhóm kiểm tra và hiển thị
kết quả `git diff --check`. Với bộ lệnh cục bộ phù hợp, worker chạy các
lệnh liên quan trước. **Mọi lệnh nghiệm thu vẫn bắt buộc**. Tổng số lệnh
nghiệm thu giữ nguyên. Mục tiêu là thấy lỗi liên quan sớm hơn.

## Bật và đọc kết quả

1. Nâng cấp [Factory](../factory/README.md) để có schema `0030` hoặc mới
   hơn. Worker cần [bộ chọn](../core/scripts/affected_checks.py) phiên
   bản 1 trong bản cài đặt tin cậy tại `FACTORY_AGENSH_ROOT`. Image worker
   của Compose đã có tệp này. Khi cài wheel, đặt biến này trỏ tới bộ mã
   Agensh tương ứng, tách khỏi thư mục dữ liệu worker.
2. Mở **Cấu hình → Affected CI cho Agensh** rồi chọn **Lưu cấu hình**.
   Mặc định tắt. Quy tắc đổi lệnh nghiệm thu vẫn áp dụng. Hãy tạo run mới
   để nhận thay đổi. Run cũ giữ lựa chọn lúc tạo. Lượt trực tiếp dùng cấu
   hình dự án.
3. Đồng bộ một commit mới hoặc giao task. Mở **Attempt → Tóm tắt → Affected
   CI** để xem SHA, thời điểm quan sát, số đường dẫn, lý do, nhóm đề xuất
   và số thứ tự lệnh đã ưu tiên. Đối chiếu số lệnh với danh sách gốc trong
   **Kiểm thử**. Lúc worker chưa chốt bàn giao, head trong báo cáo chỉ là
   commit đang được kiểm tra.
4. Nếu Git báo lỗi, mở diff để tìm khoảng trắng thừa hoặc dấu xung đột còn
   sót. Nếu lệnh ưu tiên trượt, xem bằng chứng của chính lệnh đó. Một cảnh
   báo Git trong báo cáo không tự chặn nghiệm thu. Nếu muốn chặn một loại
   lỗi, hãy đưa phép kiểm tra tương ứng vào chính sách nghiệm thu.

Ví dụ dưới đây dùng hai lệnh chuẩn, theo thứ tự cấu hình.

```json
[
  ["python3", "-m", "unittest", "discover", "-s", "core/scripts", "-p", "test_affected_checks.py"],
  ["python3", "-m", "unittest", "discover", "-s", "skills/tests", "-p", "test_*.py"]
]
```

Nếu chỉ đổi `skills/infra/cli.py`, worker cục bộ chạy lệnh 2 trước, ghi
kết quả sớm rồi chạy lệnh 1. Nếu lệnh 1 trượt, lượt bàn giao vẫn trượt.
Tên log, biên nhận và danh sách lệnh trong giao diện giữ số thứ tự ban đầu.
Hai lệnh này minh họa cách xếp thứ tự. Hãy chọn đủ các lệnh cho phạm vi
công việc thực tế.

## Phạm vi và giới hạn

- Bộ chọn dùng danh sách đường dẫn giữa **hai SHA chính xác**, tính cả
  hai phía khi đổi tên. Xem [quy tắc chọn nhóm](../core/scripts/README.md#local-affected-checks).
  Đường dẫn dùng chung, chưa biết, được bảo vệ, tệp bị xóa, đổi tên,
  loại tệp đặc biệt, hơn 1.000 đường dẫn hoặc head không kế thừa base
  đều dẫn đến đề xuất đầy đủ và giữ thứ tự cũ.
- Worker nhận diện bố cục Agensh dựa trên bốn tệp thường ở base gồm
  `core/mini-router/package.json`, `factory/pyproject.toml`,
  `skills/infra/cli.py` và `tasks/software_factory/skill_pack.py`.
  Chỉ bộ chọn trong bản cài worker được dùng. API và trình duyệt không chạy
  mã dự án để lập kế hoạch. Worker không tự thêm lệnh từ nhóm đề xuất.
- Muốn ưu tiên, toàn bộ mảng đối số phải khớp các lệnh chuẩn trong
  `CHECKS` của bộ chọn, ngoài nhóm `diff`. Lệnh tùy chỉnh hoặc không khớp
  giữ nguyên thứ tự để bảo toàn phụ thuộc. Mỗi lệnh chỉ chạy ở vị trí đã
  xếp, kể cả khi nhiều lệnh cùng nội dung. Giữa các lệnh được ưu tiên,
  thứ tự tương đối giữ nguyên.
- [CI cho PR](factory-delivery.md) giữ nguyên thứ tự và yêu cầu riêng cho
  cả base lẫn head trong Docker. Báo cáo sớm không dùng làm biên nhận,
  không thay đổi yêu cầu Tester, bảo vệ đường dẫn, kiểm tra GitHub, duyệt
  độc lập hay quyết định merge.
- Không có thay đổi thì không chạy phép kiểm tra Git bổ sung. Khi kho chưa
  hỗ trợ, thiếu bộ chọn, checkout không khớp hoặc Git vượt giới hạn đọc,
  giao diện báo rõ trạng thái. Mỗi lần đọc Git tối đa 2 giây. Danh sách
  thay đổi tối đa 1 MiB, đầu ra kiểm tra khoảng trắng tối đa 64 KiB.
  Worker tiếp tục theo cấu hình gốc.

## API và kiểm chứng

Owner đặt `affected_ci` kiểu boolean trong `POST /api/projects` hoặc khi gửi
cùng `checks` qua `PUT /api/projects/{id}/checks`. Nếu bỏ trường này khi
cập nhật, giá trị cũ được giữ nguyên. Mỗi thay đổi được ghi vào lịch sử
thao tác. API run trả về lựa chọn đã chụp.

`GET /api/projects/{id}/attempts/{attempt_id}` trả `affected_ci` theo
quyền truy cập dự án. Kết quả gắn với generation và cặp SHA của attempt.
Trạng thái `stale` ẩn báo cáo không còn khớp. Giá trị `null` nghĩa là chưa
có báo cáo. API danh sách luôn trả `null` ở trường này. Báo cáo chỉ chứa
nhóm, lý do, số đếm, thứ tự, thời điểm, mã thoát và thông tin revision.
Danh sách tên tệp, argv, nội dung diff và log không được lưu vào báo cáo.

Kiểm tra trên SQLite và Chromium tạm, dùng Git thật và GitHub giả lập,
không cần gọi model. Chạy từ gốc repo sau `make -C factory setup` và cài
Chromium theo [hướng dẫn kiểm tra](../factory/README.md#kiểm-tra).

```bash
python3 -m unittest discover -s core/scripts -p test_affected_checks.py
env -u FACTORY_TEST_MYSQL_URL uv run --project factory --locked pytest -q factory/tests/test_affected_ci.py
make -C factory web
FACTORY_E2E_PORT=8911 npm --prefix factory/web run test:e2e -- affected-ci.spec.ts
```
