# Đo truy vấn trang của Factory

Ngày 23-12-2026, máy macOS 26.5.2 ARM64, 14 CPU logic, Python 3.13.11.
Backend gốc `ab05496`. Chạy từ repository root bằng lệnh dưới đây.

```sh
uv run --project factory --locked python factory/tests/benchmark_workspace.py
```

Mặc định script dùng SQLite WAL tạm. Để đo MySQL, đặt `FACTORY_TEST_MYSQL_URL`
trỏ vào **schema thử nghiệm dùng một lần** tên `factory_test` rồi chạy lại.
Script xóa bảng Factory của schema này trước khi đo. Bản thử nghiệm dùng MySQL
8.4 trên Docker Desktop cùng máy, qua TCP. Không chạy song song với pytest MySQL.

## Phương pháp

Dữ liệu mỗi bảng Task, Run, Attempt, Event và Usage có 20.000 dòng, cùng một
project. Bốn tài khoản có quyền owner riêng, bốn TestClient đồng thời. Mỗi
tài khoản đọc tuần tự 25 trang 50 dòng sau ba trang khởi động cho từng API,
có đồng bộ đầu vòng và cursor. Tổng 100 mẫu mỗi API trên mỗi DB. Trang task
kèm lượt chạy gần nhất, trang run kèm usage theo nhóm. Mục tiêu p95 dưới
250 ms ghi trước khi đo tại F37d3. Kết quả tính cả deserialize JSON.

| Trang | SQLite p50 ms | SQLite p95 ms | MySQL p50 ms | MySQL p95 ms |
| --- | ---: | ---: | ---: | ---: |
| Task | 38,78 | 43,76 | 35,47 | 39,44 |
| Run | 25,89 | 31,76 | 25,98 | 28,88 |
| Attempt | 23,73 | 28,35 | 26,50 | 28,84 |
| Event | 15,34 | 21,39 | 18,73 | 20,59 |

Phạm vi đo là API trong tiến trình cùng DB. Chưa gồm độ trễ mạng người dùng,
mã hóa đường truyền, thời gian vẽ UI, Git/Gitea hoặc bốn model chạy đồng thời.
Kích thước log/độ rộng dòng thật có thể cao hơn dữ liệu tạo cho phép đo.
Bài kiểm tra UI `pagination.spec.ts` có 112 dòng mỗi loại, kiểm tra task phụ
thuộc ngoài trang, trạng thái, chuyển trang, tải run cũ và reload. Hai bài
`sessions.spec.ts` giữ phiên cũ khi thêm 60 bản ghi, lỗi trang sau, đổi phạm
vi khi request chưa trả về và kiểm tra axe/layout. Poll thông thường chỉ đọc
đầu lịch sử đến biên đã biết và các ID chưa kết thúc. Làm mới thủ công đọc
lại toàn bộ phần đã mở. Không có stream bắt buộc cho tải đã đo.
