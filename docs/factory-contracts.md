# Factory 0.2 — contracts và quyết định triển khai

Phạm vi release đầu: một operator, một host, nhiều project cục bộ tin cậy,
Project Runs, Codex qua Agensh ACP hoặc native exec/checks và integration vào mirror riêng. Đây là slice hoạt động
đầu tiên; [plan](../tasks/plan.md) vẫn bao gồm Agensh stack runner, project RBAC
và các khả năng vận hành chưa được triển khai.

## Quyết định

| Chủ đề | Lựa chọn thực tế |
|---|---|
| Package | `factory/src/agensh_factory`, môi trường/lockfile uv riêng |
| API/web | FastAPI và React/TypeScript/Vite; API và static web cùng origin |
| DB | SQLAlchemy + Alembic; SQLite WAL để chạy cục bộ ngay, MySQL 8.4 có integration tests |
| Auth | Một owner khởi tạo trên server, Argon2 qua pwdlib, signed cookie qua itsdangerous; custom header chống cross-origin mutations |
| Command | Attempt queued là outbox thực thi; CAS task revision, worker riêng, single-runner file lock |
| Runtime | Codex thật qua AcpClient/EventTap/Agensh adapter, direct Codex exec hoặc checks argv; không tự build benchmark images |
| Dữ liệu | Factory DB là nguồn task state; bare mirror là nguồn Git của factory project |
| Delivery | Operator review SHA + checks; compare-and-swap base ref trong mirror, không push upstream |
| Updates | Polling có giới hạn; errors/stale/unavailable được hiển thị |

SQLite là lựa chọn chạy local để không bắt buộc Docker cho bước dùng đầu tiên;
không thay MySQL trong runtime Agensh. SQL API dùng transaction ghi IMMEDIATE
trên SQLite và READ COMMITTED/row locks trên MySQL. Schema migrations chung đã
được chạy bằng suite trên cả hai backend. Một runner duy nhất dùng cùng data
directory/database là giới hạn triển khai hiện tại.

## Task/attempt state

`backlog → assigned → running → review → done`, với failed/cancelled/blocked.
Attempt dùng queued/running/review/accepted/rejected/failed/cancelled/unknown.
Task retry tạo attempt mới với idempotency key mới và revision hiện tại.
Task ở review/done/blocked không được tự dispatch lại.

Dependency được kiểm tra cùng project và chống cycle. Assignment đổi trạng
thái bằng conditional UPDATE theo version; hai dispatch đồng thời chỉ cấp một
attempt hợp lệ. Replay cùng key trả attempt cũ. Không coi board CLAIM là quyền
thực thi. Chưa có distributed assignment lease hay multi-host fencing.

Session generation là identity được fenced của assignment; native_session là
ID session Codex thật, nhận từ ACP. Hai identity được lưu riêng, không suy đoán
identity mới khi reconnect. Một receiver không được mở session thứ hai; receipt
được fsync trước session/prompt và không tái sử dụng assignment directory.
Chưa cung cấp native inventory cho toàn bộ Docker stack Agensh. Checks baseline là execution session
không dùng model. Native Codex JSON completion cung cấp usage aggregate theo
turn, không phải thống kê từng gateway request. Proxy ledger thì ghi theo request.

## Review và integration

Checks phải có exit code 0 và head SHA bằng revision được review. Checkout bị
check thay đổi sẽ làm evidence invalid. Review chấp nhận/từ chối có actor/reason.
Acceptance giữ claim giao dịch trước khi cập nhật ref. Base đổi thì yêu cầu
lượt thử/kiểm chứng mới; thao tác đã cập nhật ref trước DB commit có thể đối soát
bằng head hiện tại. Không tự mở PR hay dùng review policy Gitea trong release này.

## Failure và recovery

Pause chỉ chặn admission; cancel có requested state rồi worker dừng process
group. Timeout/output limit làm attempt failed. Crash khi đang chạy tạo unknown
và ngừng toàn bộ admission: không retry mù hay giả định process đã dừng.
Operator kiểm tra process metadata rồi dùng recovery CLI, có audit; CLI chặn
khi process group đã lưu vẫn sống. Local process isolation chưa thay thế Docker
sandbox hoặc bảo đảm quản lý mọi process tự detach.

## Usage và capability

Native completion hoặc proxy ledger được index với stable source key. Cache đã
nằm trong input. Một native failure không có completion được ghi missing usage.
Ledger thiếu task correlation giữ unattributed. Không ước tính tiền khi không
có bảng giá. Global cap là soft admission limit từ usage đã ghi, chưa có in-flight
reservation và chưa thể cam kết không vượt ngưỡng.

Repository registration chỉ chấp nhận local root dưới allowlist server, mirror
không hardlink, hooks/global Git config bị vô hiệu hóa cho các Git operations.
Live source không tự refresh sau registration. Diff/conflict/graph có giới hạn;
Git queries hiện chạy bounded subprocess trong API threadpool, chưa là job service.

## Project Runs và ACP

Run lưu snapshot harness/model/workers/timeout/duration/budget/checks. Lệnh
start/pause/resume/stop có CAS version, idempotency key và receipt state riêng.
API chỉ ghi desired state; runner xác nhận observed state sau preflight/drain.
Pause đợi việc đang chạy kết thúc; Stop hủy queued/running, unknown giữ blocked.
Deadline tính cả pause; soft cap chặn admission khi usage đã ghi vượt ngưỡng,
không hứa ngăn request đang chạy vượt cap. Run chưa hỗ trợ sửa snapshot.

Agensh ACP feed được đọc có giới hạn, khóa theo assignment generation và
transaction cursor/event/usage. Dedup dùng attempt/generation/seq; counter
Codex cộng dồn được chuyển delta, không cộng cache lần hai. Feed rotation,
truncation, malformed events và counter reset báo telemetry partial. Run scope
được kiểm tra tại API; hiện mọi project vẫn thuộc một operator owner.
Task/Git là project scope; attempt/event/usage/progress có run filter.

## Thực thi tiếp theo

Ưu tiên theo backlog: full stack orchestration, project membership/RBAC,
CI/peer review theo SHA, integration queue và distributed capacity/recovery. Không đổi nghĩa
local `done` thành upstream merged khi chưa có adapter và evidence tương ứng.

## Session history cursor API

`GET /api/projects/{id}/attempts/page?limit=50&run_id=...&cursor=...` trả
`{items, next_cursor}`. Limit 1–100; `next_cursor=null` là hết lịch sử. Cursor
có chữ ký với salt riêng, bind chính xác project/run, thứ tự created_at DESC rồi
id DESC. Cursor sai/tamper/cross-scope trả 422; run sai scope bị chặn trước khi
query attempts. Refresh không cursor để thấy insert mới. API attempts cũ giữ
nguyên list response và limit100 để tương thích. UI giữ các trang đã tải, refresh
qua toàn bộ horizon để cập nhật attempt cũ; metrics ghi rõ phạm vi đã tải.
