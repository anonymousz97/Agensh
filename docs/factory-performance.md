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

## Kiểm tra sau khi tích hợp các tab

Ngày 23-12-2026, cùng máy, DB và cách chạy như trên, sau `b746f7c`. Tăng
thêm 20.000 Conflict, một mirror có một branch thật, 2.000 sự kiện tranh
chấp trong 20.000 Event. Usage có giá thử nghiệm, 20.000 attempt khác nhau
và 12 triệu token. Không có model đang chạy trong bài đo. Script kiểm tra
tổng số, tính đủ chi phí, phân trang và dùng EXPLAIN xác minh index
`ix_events_project_kind_created` cho timeline tranh chấp. 100 mẫu mỗi API
mỗi DB. Mục tiêu p95 trang và tổng tiến độ dưới 250 ms, báo cáo token
toàn kỳ dưới 1 giây. Dưới đây là kết quả sau tối ưu.

| API | SQLite p50 ms | SQLite p95 ms | MySQL p50 ms | MySQL p95 ms |
| --- | ---: | ---: | ---: | ---: |
| Task | 53,40 | 65,93 | 44,23 | 47,62 |
| Run | 38,92 | 50,37 | 32,34 | 35,14 |
| Attempt | 34,05 | 39,51 | 31,42 | 33,95 |
| Event | 26,55 | 31,73 | 22,46 | 24,87 |
| Trang tiến độ | 39,24 | 47,34 | 31,77 | 35,79 |
| Trang conflict | 49,32 | 59,29 | 48,80 | 56,01 |
| Tổng tiến độ | 22,41 | 27,87 | 113,09 | 120,50 |
| Tranh chấp | 20,25 | 27,57 | 21,42 | 29,00 |
| Token toàn kỳ | 106,77 | 130,54 | 435,97 | 452,73 |

Ở lượt chẩn đoán, token đạt p95 990,74 ms trên SQLite và 681,60 ms trên
MySQL. Hai bài đo ban đầu có một phần thời gian chạy đồng thời, lượt sau
chạy tách riêng. API mới tra task cho tối đa 101 nhóm và chỉ chia sẻ kết quả
khi hai request cùng phạm vi, cùng cửa sổ trong một process đang chạy đồng
thời. Kiểm tra quyền từng request. Không lưu kết quả đã hoàn thành. Báo cáo
toàn kỳ vẫn phải tổng hợp các dòng trong phạm vi đã chọn. Nên thu hẹp theo
run hoặc khoảng thời gian nếu lịch sử lớn hơn tập đo.

## Bản 0.3 và số phiên model

Ngày 23 tháng 12 năm 2026, sau `1fc5d2c`, cùng cấu hình máy và hai DB
như trên, TestClient dùng httpx2 2.18.1. Bài đo có thêm 20.000 ID phiên
riêng biệt và 20.000 generation trong cùng project. Các lượt đều đã kết
thúc. Các dòng usage có thông tin cache, đơn giá và tổng 12 triệu token.
Mỗi API có 100 mẫu trên mỗi DB, bốn tài khoản đăng nhập đồng thời.
Script dừng với lỗi khi bất kỳ p95 nào vượt hoặc bằng ngưỡng.

| API | SQLite p50 ms | SQLite p95 ms | MySQL p50 ms | MySQL p95 ms |
| --- | ---: | ---: | ---: | ---: |
| Task | 44,53 | 56,21 | 41,69 | 49,88 |
| Run | 34,48 | 42,83 | 30,35 | 48,08 |
| Attempt | 29,59 | 37,30 | 30,38 | 34,03 |
| Event | 22,22 | 32,64 | 22,07 | 27,18 |
| Trang tiến độ | 38,25 | 56,70 | 30,60 | 39,30 |
| Trang conflict | 48,53 | 61,41 | 48,79 | 66,39 |
| Tổng tiến độ | 21,40 | 31,13 | 114,03 | 125,16 |
| Tranh chấp | 19,28 | 28,81 | 21,31 | 26,64 |
| Sessions và tài nguyên | 53,50 | 76,80 | 146,15 | 183,64 |
| Token và chi phí | 119,46 | 147,92 | 443,47 | 469,37 |

Lần đầu trên MySQL, Sessions đạt p95 373,90 ms. Trên một kết nối,
so sánh DISTINCT theo collation văn bản tốn 215–225 ms và gộp ID
chỉ khác chữ hoa. Việc tìm Gitea còn hoạt động tốn thêm 73–75 ms.
Chuyển sang so sánh ID theo byte giữ các thread khác nhau, kể cả
khi dữ liệu chứa cả `a` và `A`. Migration 0021 thêm index
`ix_runs_delivery_state_project` cho danh sách container và truy vấn
theo project. Kiểm tra kế hoạch truy vấn bằng EXPLAIN.

Khi chạy cùng lúc với build image và render nhiều luồng trên Docker
Desktop, một lượt thử tải MySQL sau sửa vẫn vượt mục tiêu, với p95
352,78 ms cho Sessions và 317,42 ms cho tổng tiến độ. Bảng trên là
kết quả sau khi tách việc build và render khỏi phép đo. Giới hạn 250 ms
cho chín API, 1 giây cho báo cáo token là tiêu chí cho tập thử này.
Cần đo trên máy vận hành khi tăng đồng thời số worker, thời lượng CI,
kích thước patch hoặc lịch sử.

## Kiểm tra thêm trên instance đang dùng

Ngày 23 tháng 12, bản `ae29a2a` trên macOS ARM64 và SQLite. Bốn phiên
đăng nhập riêng của cùng tài khoản quản trị, hai phiên mỗi project Agensh
và camera. Mỗi phiên thực hiện sáu vòng đọc qua HTTP loopback, đổi thứ
tự API sau mỗi vòng. Hai bộ nghiệm thu trên DB thử chạy đồng thời.
Không có model đang chạy trong hai project này.

| API | Số mẫu | p50 ms | p95 ms |
| --- | ---: | ---: | ---: |
| `/tasks/page` | 24 | 13,2 | 22,3 |
| `/progress` | 24 | 14,2 | 20,6 |
| `/git` | 24 | 60,3 | 74,5 |
| `/capacity` | 24 | 20,4 | 71,9 |
| `/usage` | 24 | 21,9 | 45,6 |
| `/conflicts/page` | 24 | 8,8 | 18,4 |

Cả 144 request thành công. Đã kiểm tra project của các task, tiến độ,
SHA, số phiên và token theo từng project. Số đo bao gồm đọc JSON, dùng
p95 theo thứ tự mẫu, không bao gồm thời gian vẽ trang. Mục tiêu là phát
hiện nhầm dữ liệu khi mở nhiều phiên. Đây là hai project nhỏ, không thể
suy ra thông lượng tối đa hoặc độ trễ khi chạy nhiều agent từ bảng này.

## Bảng hiệu quả trong Token burn

Ngày 25/12/2026, cùng cấu hình máy và cùng kịch bản 4 tài khoản đăng nhập.
Mỗi bảng có 20.000 bản ghi, tổng 12 triệu token. Script yêu cầu
`include_efficiency=true` qua tham số HTTP và kiểm tra cả tổng token nhóm,
bảng xếp hạng task và dự án. Mỗi dòng dưới đây gồm 100 lần đọc hoàn tất sau
khởi động. Các số đo cũ ở trên dùng API trước khi bổ sung phần hiệu quả.

| Dữ liệu | p50 ms | p95 ms |
| --- | ---: | ---: |
| SQLite WAL | 276,95 | 360,29 |
| MySQL 8.4, lượt 1 | 871,59 | 983,20 |
| MySQL 8.4, lượt 2 | 893,18 | 945,54 |

Lần đầu đo trên MySQL, p95 là 1.816,35 ms. Sau khi gom dữ liệu theo lượt
và vai trò một lần cho thời gian, trạng thái và hai bảng xếp hạng, hai
lượt đo sát ngưỡng 1.000 ms, một lượt vượt 6,51 ms. Bản cuối còn dùng
lại tổng token của dự án đang xem, chỉ truy vấn các dự án khác mà tài
khoản được phép xem. Bảng giá tiền của toàn kỳ được dùng lại nếu không
có bản ghi đánh giá cuối. Bảng trên cho thấy thời gian vẫn có thể sát
ngưỡng trên MySQL. Với nhiều dự án lớn hoặc tải ghi cao, cần đo lại và
ưu tiên lọc theo run, lượt hoặc khoảng thời gian.

Đây là thời gian của API qua TestClient trên host thử nghiệm, không gồm
kết nối từ máy người dùng. Dữ liệu tải mô phỏng có một dự án, một bản ghi
mỗi lượt và một bảng giá. Kiểm thử chức năng riêng kiểm tra dữ liệu nhiều
dự án, nhiều agent trong một lượt và các phần bị thiếu.

## Báo cáo theo mục tiêu

Ngày 27-12-2026, bổ sung hai API vào `benchmark_workspace.py`. Cả hai đo
trên lịch sử 20.000 lượt với bốn tài khoản như trên, mỗi API có 100 mẫu
và mục tiêu p95 dưới một giây. Script kiểm tra cả kết quả trả về. Với
600 token mỗi lượt, 200 mục tiêu gần nhất phải có tổng 120.000 token và
dự báo cho ba bước là 1.800 token. Bài thử dùng dữ liệu tạo sẵn, không
gọi model. Đơn vị trong bảng là mili giây.

| API | SQLite p95 | MySQL 8.4 p95 |
| --- | ---: | ---: |
| Mức tự chủ | 185,73 | 301,32 |
| Dự báo token | 129,97 | 270,72 |
| Token và chi phí | 381,73 | 911,45 |

Factory dùng chỉ mục thời gian để tìm các mục tiêu gần nhất. Nếu nhiều
lượt thuộc cùng một kế hoạch và chưa đủ mục tiêu để phân trang, Factory
xét toàn bộ lịch sử trong phạm vi yêu cầu. Các lượt ở cùng mốc thời gian
được xét chung. Sau khi chọn mục tiêu, Factory truy vấn lại cả lượt cũ
để tính đủ chi phí, câu hỏi và các lần can thiệp.

Trong lần đo trước khi tối ưu truy vấn, khi có các bộ kiểm thử khác cùng
chạy, p95 trên MySQL là 1.616,73 ms cho mức tự chủ và 1.459,07 ms cho dự
báo. Tải máy khác nhau giữa các lần đo. Cần đo lại trên máy vận hành,
đặc biệt khi báo cáo Token burn đã gần ngưỡng một giây.
