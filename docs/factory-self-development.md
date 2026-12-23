# Factory tự phát triển trên repository Agensh

Các lượt dưới đây qua cùng project trên máy phát triển. Bản 0.3 có
đồng bộ source theo SHA, phân trang, kiểm tra tải và chẩn đoán lỗi sau
receipt. Xem [nghiệm thu](factory-release.md) và [kết quả đo](factory-performance.md).

## F37a và F37b

Ngày 2026-12-23, Factory đã dùng Codex CLI 0.180.0 thật qua Agensh ACP để
thực thi hai task trên clone của chính repo Agensh. Operator review rồi nghiệm
thu từng task; task UI chỉ được dispatch sau khi task backend đã accepted.
Nhánh checkout phát triển: `factory/self-development`; chưa push upstream.

## Kết quả

| Thành phần | Evidence |
|---|---|
| Checkpoint source 0.2 và subtasks | `9e2335e` |
| F37a: API cursor + composite indexes + tests | `6f8142d` |
| F37b: UI history + browser tests + contrast fix | `319bd8f` |
| Factory project | `dc2e0e0e684e46b5a41c42b1213b810a` — Agensh · Factory tự phát triển |
| Backend accepted attempt | `9c5e8c45f7d14c1091d5499b0e2db375` |
| UI accepted attempt | `990d705e8257483891354db27253f843` |

API mới trả `{items, next_cursor}`, limit 1–100 và dùng thứ tự
`created_at DESC, id DESC`. Cursor có chữ ký, bind project/run và được kiểm tra
trước query; API list cũ vẫn tương thích. Migration 0003 thêm indexes tương ứng.

Sessions có nút tải thêm, pending/error/retry/end; giữ lịch sử khi polling,
refresh và chuyển tab. Khi có insert mới, refresh đọc qua horizon đã tải để
không mất attempt cũ hoặc giữ nhầm status cũ. Đổi project/run bỏ response muộn
của scope trước. Các chỉ số ghi rõ phạm vi đã tải. Tasks/progress giữ behavior cũ.

## Kiểm chứng

- 87 backend tests trên SQLite và MySQL 8.4, gồm >100 rows, timestamp ties,
  insert giữa các page, replay, invalid/tampered/cross-scope cursor, auth và
  migration downgrade/upgrade giữ dữ liệu. Suite chạy lại trên checkout cuối.
- 3 Playwright E2E: luồng operator hiện có, lịch sử 125 rồi 185 attempts sau
  polling, load-more/refresh failure và retry, tab navigation, delayed response
  khi đổi run/project, axe và responsive 320/768/1024/1440px.
- TypeScript/production build, Ruff lint/format và diff whitespace checks PASS.
- Đảo điều kiện scope của cursor làm regression test thất bại; source được
  khôi phục trước khi đối chiếu patch và nghiệm thu.
- Dataset benchmark 20.000 rows, page50, warm-up5, 100 request nối tiếp mỗi
  scope, SQLite WAL qua FastAPI TestClient: p50/p95 project 4,74/5,47 ms;
  run 5,18/5,84 ms. Mục tiêu đặt trước p95 <100 ms. Host macOS26.5.2 ARM64,
  Python3.13.11. Đây là microbenchmark local một worker, chưa phải tải nhiều user.

Chạy lại benchmark trên DB tạm riêng:

```bash
uv run --project factory python factory/tests/benchmark_attempt_pages.py
```

Các lệnh backend/web khác nằm trong [README](../factory/README.md). CI Linux
chưa được chạy trên GitHub. Suite vẫn có deprecation warning Starlette/httpx
đã tồn tại từ trước; không đổi dependencies trong slice này.

## Những lỗi đã gặp và cách xử lý

1. Lượt backend đầu có receipt ACP completed nhưng runner báo
   `Operation not permitted` trước commit/checks. Attempt giữ failed. Operator
   xác nhận process group cũ đã biến mất, review patch và chạy độc lập 87 tests,
   rồi explicit retry trong clone mới. Patch retry khớp byte-for-byte và host
   checks PASS trước khi accept. Lỗi này không tái hiện ở các lượt sau; phase/
   traceback chưa đủ để xác định chính xác syscall, đã mở F39a để chẩn đoán.
2. Native sandbox không ghi được cache/bind browser test server. Host chuẩn bị
   `.venv` và `node_modules` cho clone; acceptance chạy trên host. Không coi
   test bị sandbox chặn là PASS, không bỏ bước kiểm tra.
3. Lượt UI đầu vượt qua functional assertions nhưng axe phát hiện badge failed
   có contrast 4,41:1. Attempt giữ failed. Retry dùng source đã review, chỉ đổi
   foreground của nhóm badge từ `#a65b3f` sang `#894b34`; cả ba E2E sau đó PASS.
4. Soft cap đã pause các run hết ngân sách và chặn retry queued. Lượt chưa chạy
   được hủy; lượt retry dùng run/ngân sách mới rõ ràng. Không tự nâng cap của run
   cũ. Ở bản 0.2, soft cap không cắt một attempt đang chạy nên tổng usage có thể
   vượt cap. Bản 0.3 bổ sung thời gian chờ và hành động dừng khi hết hạn mức.

Raw logs, receipts, operator credentials, backup trước migration và JSON evidence
ở `out/factory/`, bị Git ignore. Không commit trajectories hay thông tin đăng nhập.

## Dùng tiếp trên chính repo này

1. Lưu checkpoint đã kiểm tra trên branch phát triển; mirror không chứa source
   chưa commit. Chọn repo Agensh và base branch đó khi kết nối project.
2. Tạo Run `Agensh ACP / Codex`, worker1 ban đầu, timeout/budget có giới hạn và
   acceptance commands backend/web phù hợp với task. Để trống model dùng native
   default đã đăng nhập trên host.
3. Chia backlog thành task nhỏ với criteria rõ ràng; task phụ thuộc cần task
   trước đã accepted. Agent sửa trong clone riêng, không dùng checkout đang chạy
   API/worker làm workspace. Chuẩn bị dependencies cho clone trên host khi cần.
4. Xem checks/SHA/diff/receipt/usage rồi nghiệm thu. Native completion không tự
   tạo done. Không bỏ qua failed/unknown để tiếp tục pipeline.
5. Nghiệm thu cập nhật base trong mirror; operator review rồi fetch/fast-forward
   vào checkout sạch. Backup DB trước schema upgrade, dừng services khi không
   còn queued/running/unknown, migrate/build rồi restart và kiểm readiness.

Sử dụng **Đồng bộ nguồn** để yêu cầu kiểm tra commit mới. Đối chiếu
source, base và SHA trước khi duyệt. Factory chỉ tiến nhánh tích hợp
trong mirror riêng. Việc đưa commit về checkout phát triển là một bước
Git riêng. Không bật tự duyệt cho agent.

## Lần chạy F37c ngày 23 tháng 12 năm 2026

Bản đồng bộ đầu tiên bằng API nguồn mới nhập từ `319bd8f` tới `dc13f83`. Worker
chạy pytest, Ruff check và format, npm ci, build và Playwright rồi chủ dự án
duyệt SHA này. Cơ sở dữ liệu phiên trước ở 0003 được sao lưu, kiểm tra
integrity trước khi nâng lên 0005.

Run `99debbfe` giao task `73e6f72e`, attempt `274dc2ff` chạy Agensh ACP với
Codex CLI 0.180.0, một slot. Chủ máy chuẩn bị venv từ lock trong clone của
attempt. Commit `f6829a4` gồm API phân trang task, run, event, quyền và test.
Sáu lệnh acceptance đều qua, trong đó pytest có 71 pass, một integration
Gitea không bật. Playwright có năm pass, một Gitea không bật. Kiểm tra bổ sung
`test_history.py` trên SQLite/MySQL đạt 20/20. Kiểm tra Gitea riêng dùng image
1.22.6. Sau review, merge local `62bbd9a` giữ nguyên commit của Factory Worker.
Hai suite history/commands chạy lại trên hai DB đạt 24/24.

Run hoàn thành với 16 bản ghi usage. Input 696.440, cache nằm trong input
651.288, output 6.637, tổng ngân sách 703.077 token. Hạn mềm do người điều hành
đặt trong bài thử là 500.000 token. Run chuyển pausing rồi paused, chờ lượt
đã cấp kết thúc, sau đó nhận lệnh stop và xác nhận stopped. Phần vượt 203.077
cho thấy admission sau request cần reservation và đối soát số liệu thật. Đây
là phép đo adapter native trước F34/F35, không phải chi phí thanh toán.

## F17a qua chính Factory

Ngày 23 tháng 12 năm 2026, sau khi thay đổi scheduler, lần sync đầu bị
chặn vì fixture số liệu lịch sử để lại một assignment đang chạy thiếu
slot. Sửa bằng cách cấp rồi thu hồi slot trong fixture. Không nới quy tắc
bảo vệ assignment thực. Lần sync mới `bf0eeba638a44b23b126ea7053a65257`
qua sáu checks với head `2a12dc7` trước khi được duyệt.

Project Agensh nhận task `d57e882ccdf4495f98a41760353caf27`, run
`8fd7bb525d2543708d671e814cdd71d8`, attempt
`2dfae1232978440ab4c0a654f1165a53` qua Agensh ACP. Dùng Codex CLI 0.180.0,
model `gpt-6.3-astra`, một worker, deadline 1.800 giây và giới hạn mềm 950.000
token, giữ chỗ 250.000, stop khi vượt hạn. Khi usage đạt 38.037, giữ chỗ còn
211.963 và lượng có thể cấp là 700.000. Sau khi chạy, 9 bản ghi đầy đủ,
260.610 token tổng, 233.333 token cache nằm trong input, lượng có thể cấp
còn 689.390. Không còn giữ chỗ. Không phát sinh ước tính khi chưa có đơn giá.

Agent sửa đúng `process_stats.py` và test cùng tên. Host xác nhận cả sáu
bước trên head `29f4b1782ceb367ebaaa8f4642cca222f77a8d4c` (117 backend và
8 E2E qua, các ca Gitea và Codex opt-in chạy riêng). Kiểm tra thêm 30 cases
độc lập SQLite/MySQL với API ghép nối, xem diff rồi duyệt trong mirror.
Checkout phát triển nhận commit bằng fast-forward. Run đã gửi lệnh stop,
không đẩy source lên remote.

## F42b với Codex trực tiếp

Ngày 23 tháng 12 năm 2026, sau khi đồng bộ `758c3db` qua sáu bước kiểm
tra, Factory giao task `aea31afa` trên run `2cb5f25c` bằng `codex exec`.
Mục tiêu là cho phép công cụ render tìm đúng Docker Compose khi tách
HOME khỏi người dùng. Không chuyển tài khoản Docker vào nơi render.

| Attempt | Head | Token | Kết quả |
| --- | --- | ---: | --- |
| `87b7ca46` | `3fa8d14` | 163.723 | Ruff format báo lỗi bố cục file test. Lượt này giữ trạng thái failed |
| `2d3b3763` | `3ec729b` | 70.873 | Sửa định dạng trong clone mới, qua đủ sáu bước và được duyệt |

Hai lần chạy có hai generation, mỗi lần một turn. Tổng cộng 234.596
token. So sánh hai patch cho thấy phần triển khai giống nhau, file test
khớp từng byte với kết quả định dạng độc lập. Trên SHA được duyệt có
248 ca pytest và bốn subtest qua, 21 ca opt-in bỏ qua. Ruff check,
Ruff format, npm ci, build và 18 E2E qua. Hai E2E Gitea chạy riêng.

Sau khi kiểm tra receipt, SHA và diff, API ghi nhận accepted. Run đã
dừng, mirror và checkout nhận đúng commit bằng fast-forward. Khi so
render với `1d454dc` trên Docker Desktop macOS và trong Linux ARM64
dùng Compose plugin 5.1.4, cả hai chỉ thêm `stacks/software_factory`.
Các prompt, profile và stack benchmark có sẵn đều giữ nguyên.

## F42e9 và bản xuất Git

Ngày 23 tháng 12 năm 2026, tại mirror `3ec729b`, `factory export` trả
đúng HEAD nhưng kèm 21 ref, gồm cả commit F42b đã trượt kiểm tra
`3fa8d14`. Bản xuất có 2.778 Git object trong khi lịch sử của nhánh
cơ sở chỉ cần 1.826. Remote và reflog chứa đường dẫn mirror nội bộ.

Factory giao F42e9 trên run `56c42fe5` qua Agensh ACP. Lượt
`578da62a` viết file test rồi bị hủy do vượt ngưỡng token. Khi chạm
260.000 token, run ngừng cấp thêm việc và chờ 60 giây theo cấu hình.
Tổng cuối là 481.427 token, gồm 478.311 input và 3.116 output. Phần
446.608 đọc cache đã nằm trong input. Đã đối chiếu trạng thái paused,
sau đó dừng run. Không tăng hạn mức hay tự gọi lại model. Khi cần dừng
sớm hơn, đặt thời gian chờ ngắn hơn hoặc chọn hành động dừng. Ngưỡng
vẫn có thể bị vượt khi model đang thực hiện yêu cầu.

Lượt bị hủy vẫn còn workspace và không có commit bàn giao. Sau review
file test, đưa file này vào checkout phát triển và chạy trên hai DB.
Cả 10 ca đều thất bại trên mã cũ. Hoàn thiện phần sửa tại checkout
phát triển ở `9e7c2ae`. Cả 10 ca qua. Trên cùng mirror, bản xuất mới
giữ đúng SHA và một nhánh với đủ 1.826 object. Đã so tập object với
`git rev-list --objects` và chạy `git fsck --full`. Không có remote,
tag, commit bị từ chối hoặc đường dẫn mirror trong metadata Git.

Sau đó, chính Factory đồng bộ `9e7c2ae` bằng lượt `250e529f`. Đã kiểm
tra diff và sáu kết quả cùng SHA trước khi nghiệm thu. Xuất lại từ
mirror mới, so sánh đủ 1.961 Git object, kiểm tra HEAD và một nhánh
duy nhất. Giao lại task F42e9 ở chế độ kiểm tra trên mã đã tích hợp
bằng lượt `574ecc2f`. Cả hai lượt đều qua 260 test, bốn subtest, Ruff,
cài dependency, build và 19 ca Playwright. Các ca cần Docker hoặc
model chạy riêng. Task trỏ tới lượt kiểm tra đã được duyệt. Lượt ACP
ban đầu giữ nguyên trạng thái cancelled. Run `b557fbfb` đã dừng.
