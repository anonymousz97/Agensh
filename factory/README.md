# SWE-Agent-Factory 0.2

Control plane cục bộ cho repository tin cậy: giao task, chạy acceptance/Codex
trong clone riêng, review revision và tích hợp vào mirror của Factory. Có đủ
sáu màn hình Giao việc, Tiến độ, Git tree, Sessions, Token burn và Conflicts.

Bản local này triển khai từng phần của [kế hoạch](../tasks/plan.md). Đã nối
Codex thật qua ACP của Agensh; chưa điều phối toàn bộ stack Gitea/Mattermost/
Docker và chưa hoàn thành toàn bộ 42 ticket.
Phạm vi đã chạy và phần còn lại: [implementation report](../docs/factory-implementation.md).

## Chạy từ repository root

Cần Python >=3.11, uv, Git >=2.38 và Node >=22.12. Codex CLI là tùy chọn; phải
cài và đăng nhập trên máy chạy worker nếu muốn giao task cho model. Không cần
model key để chạy acceptance baseline hoặc các test fixture.

```bash
uv sync --project factory --locked
npm ci --prefix factory/web
npm run build --prefix factory/web

# Tạo operator; nhập password tại terminal, không đưa password vào Git.
uv run --project factory factory init
uv run --project factory factory migrate

# Terminal thứ nhất
uv run --project factory factory serve

# Terminal thứ hai
uv run --project factory factory worker
```

Mở <http://127.0.0.1:8787>. Hoặc dùng `bash factory/dev.sh` để build và chạy cả
API/worker. CLI mặc định bind loopback. Khi cấu hình reverse proxy cho truy cập
từ xa, bật TLS và `FACTORY_SECURE_COOKIE=1`; bản này chỉ có một operator owner,
không cung cấp phân quyền nhiều người dùng theo project.

Trong phiên triển khai đầu tiên, operator đã được tạo với password ngẫu nhiên.
Credential nằm ở `out/factory/operator-login.txt`, permission 0600. File này là
dữ liệu cục bộ bị Git ignore, không phải tài khoản mặc định của source code.

## Luồng sử dụng

1. **Kết nối dự án:** chọn root repository dưới thư mục server cho phép, base
   branch và acceptance commands dạng JSON argv. Factory tạo bare mirror riêng,
   không sửa `.git`, branch hay working tree của repository nguồn.
2. **Tạo task:** nhập mục tiêu, acceptance criteria, priority và dependencies.
   Task có dependency chưa nghiệm thu không được dispatch.
3. **Tạo Project Run:** chọn `Agensh ACP / Codex` (mặc định), model hoặc native
   default, số worker, timeout, thời hạn và soft token cap. Acceptance commands
   được snapshot. Bấm Start và chờ runner xác nhận preflight. Chọn run này khi
   giao task; session/usage/progress được lọc theo run. Task/Git vẫn theo project.
   `Kiểm tra baseline` chỉ dùng cho runtime checks. Codex exec trực tiếp vẫn có
   sẵn; API chỉ xếp hàng, worker riêng mới thực thi.
4. **Review:** mở attempt, xem SHA/checks/diff. Nghiệm thu hoặc yêu cầu sửa có
   lý do; mỗi lần retry tạo attempt/generation mới. `turn.end` không tự tạo done.
5. **Tích hợp:** nghiệm thu chỉ fast-forward base branch trong mirror khi head,
   base và acceptance evidence còn hợp lệ. Không tự push upstream hay mở PR.
6. **Theo dõi:** Sessions tải từng trang 50 attempt bằng cursor, có nút tải thêm,
   lỗi/retry và chỉ số theo các dòng đã tải. Polling/refresh giữ lịch sử đã mở;
   đổi project/run sẽ reset đúng scope. Xem thêm event timeline, Git graph,
   usage và merge check. Khi không có usage, UI hiển thị unavailable thay vì zero.

Acceptance commands được chạy trực tiếp bằng argv, không qua shell. Ví dụ:

```json
[["python3", "-m", "compileall", "-q", "libs/contracts/src"]]
```

Commands chạy với quyền của operator trên local host. Clone riêng bảo vệ
checkout nguồn khỏi thao tác Git thông thường; nó không phải sandbox bảo mật
cho mã không tin cậy. Codex dùng native `workspace-write`, không bật subagents, giữ
model mặc định nếu không chọn override. ACP dùng native Codex auth/config trên
worker host; Codex exec trực tiếp dùng `--ignore-user-config`. Factory tái sử
dụng AcpClient, EventTap và Codex ACP adapter của Agensh bằng profile riêng;
profile benchmark mặc định được giữ nguyên.

Nút **Cấu hình** cho phép đổi global soft token cap và acceptance commands.
Không đổi acceptance policy khi project có attempt queued/running/review/unknown.
Run có Start/Pause/Resume/Stop và durable command receipts. Pause ngừng cấp
việc mới, chờ attempt đang chạy kết thúc mới xác nhận paused; Stop hủy việc
đang chờ/chạy, trạng thái unknown phải được đối soát trước khi xác nhận stopped.
Thời hạn tính từ lần start đầu, bao gồm lúc pause. Global pause cũng chỉ ngừng
admission; hủy từng attempt để dừng process group của lượt đó. Native tool tự detach process nằm ngoài bảo đảm của
local runner; dùng container isolation trước khi hỗ trợ repository không tin cậy.

## Persistence và cấu hình

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `FACTORY_DATA` | `out/factory` | DB local, operator config, mirrors, attempts và private logs |
| `FACTORY_DATABASE_URL` | SQLite dưới data directory | Có thể dùng `mysql+pymysql://...` cho MySQL |
| `FACTORY_REPOSITORY_ROOT` | Thư mục cha của cwd | Allowlist root cho local repositories; chạy CLI từ repo root |
| `FACTORY_MAX_WORKERS` | `2` | Slot cap cho một runner process |
| `FACTORY_TASK_TIMEOUT` | `300` giây mỗi process | Giới hạn thời gian Codex hoặc từng acceptance command |
| `FACTORY_CODEX_BINARY` | `codex` | Executable trên worker host |
| `FACTORY_AGENSH_ROOT` | Agensh root trong editable install | Source chứa AcpClient, EventTap và Codex adapter; đặt rõ khi cài wheel |
| `FACTORY_SECURE_COOKIE` | `0` | Đặt `1` khi phục vụ HTTPS |
| `FACTORY_WEB_DIST` | `factory/web/dist` trong editable install | Override đường dẫn built web khi đóng gói |

MySQL được kiểm thử bằng integration suite trên MySQL 8.4. SQLite dùng WAL và
transaction ghi được serialize; MySQL dùng READ COMMITTED và row locks. Schema
được quản lý bằng Alembic. API readiness kiểm revision schema, không tự migrate
trong request. Chạy một worker duy nhất với cùng database/data directory trên
một host; chưa hỗ trợ hai runner khác data directory cùng điều khiển một DB.

## Recovery và bàn giao

Nếu worker crash, attempt đang chạy chuyển `unknown`, task bị blocked và runner
ngừng cấp việc mới. Không tự retry vì process cũ có thể vẫn sống. Kiểm tra
`out/factory/attempts/<attempt>/process.json` và process group trên host trước:

```bash
uv run --project factory factory recover ATTEMPT_ID \
  --reason 'Đã kiểm tra process group dừng và giữ lại workspace/evidence' \
  --confirm-stopped
```

CLI từ chối nếu process group được lưu vẫn sống. Recovery đưa attempt cũ về
failed, giữ audit/evidence; retry từ UI tạo attempt mới. Nếu process metadata
không tồn tại, operator phải tự đối soát trước khi xác nhận.

Export base branch đã nghiệm thu ra một thư mục **chưa tồn tại**:

```bash
uv run --project factory factory export PROJECT_ID /path/to/new/delivery-checkout
```

Không có thao tác push/deploy tự động. Mirror là snapshot khi đăng ký project;
chưa tự đồng bộ upstream thay đổi sau đó. Backup/restore tự động và retention
chưa triển khai; giữ toàn bộ data directory và DB, ngừng API/worker trước khi
sao lưu thủ công. Private logs có thể chứa nội dung dự án và chỉ dành cho owner.

## Usage từ Agensh

Với runtime Agensh ACP, EventTap lifecycle và native Codex tokenUsage được thu
trực tiếp vào đúng project/run/attempt/generation. Counter cộng dồn được đổi
thành delta; cursor/event keys/usage commit trong cùng transaction. Replay
không cộng trùng; file bị rotate/truncate hoặc counter reset báo partial.
Native Codex exec completion cũng được ghi usage vào đúng attempt. Để nhập ledger JSONL
đã chuẩn hóa của proxy Agensh:

```bash
uv run --project factory factory import-usage PROJECT_ID /path/to/usage.jsonl \
  --source-id RUN_ID-PROXY_BOOT_ID
```

Giữ cùng source ID cho cùng file generation khi import lại; đổi source ID cho
generation khác. Không cộng snapshot `/usage` vào cùng ledger. Import proxy ledger vẫn là
CLI batch; ACP EventTap là collector live riêng. Không nhập lại cùng usage
qua proxy và native ACP vì chúng là hai nguồn đo của cùng hoạt động. Ledger không có task correlation
được báo unattributed. Input đã gồm cache; reasoning không cộng thêm output.
Final evaluation không cộng vào ngân sách nhóm. Với proxy riêng của từng
generation, đặt `UPSTREAM_FACTORY_ASSIGNMENT` trỏ tới file `proxy-binding.json`
do runner cấp, chỉ mount đọc cho proxy. Truyền `--attempt-id ID --generation GEN`
khi import. Thêm `--snapshot PATH` để đối chiếu số liệu. Lượt bị mất dữ liệu,
file đã rotate và bản ghi không có usage được báo riêng trên tab **Token burn**.

`GET /api/projects/{project_id}/usage` nhận bộ lọc `run_id`, `attempt_id`,
`window_minutes` (0 lấy toàn bộ, tối đa 10.080 phút). Biểu đồ mặc định là 24
giờ, không nội suy thời gian thiếu. Mức đốt token nhóm lấy tối đa 5 phút gần
nhất. Chi phí ước tính chỉ xuất hiện cho các bản ghi có đơn giá khớp tại lúc
ghi nhận. Ví dụ bảng giá thử với đơn vị USD trên một triệu token mỗi loại

```bash
uv run --project factory factory add-price --provider proxy --model sample \
  --version demo-1 --currency USD --effective-at 2026-01-01T00:00:00+00:00 \
  --input-rate 2 --read-rate 0.5 --write-rate 3 --output-rate 6
```

Token đọc và ghi cache được tách khỏi input thường khi tính tiền. Mỗi bản
ghi giữ nguyên phiên bản giá ban đầu. UI tách từng loại tiền, hiển thị độ
phủ và để trống phần chưa xác định. Đây là ước tính theo cấu hình nội bộ.
Giới hạn mềm có thể bị vượt trong khi request đang chạy.

## Hạn mức và số lượt đồng thời

Trong **Token burn**, owner mở **Hạn mức dự án** để đặt token, số slot, mức
giữ chỗ và cách xử lý khi hết ngân sách. Cấu hình toàn xưởng thuộc tài khoản
quản trị. Giới hạn 0 không đặt trần riêng. Khi tạo run, đặt thêm mức giữ chỗ
hoặc hạn mức thấp hơn. Một lượt gọi model giữ mức lớn hơn của run và dự án.
Checks và đồng bộ Git không giữ chỗ. Worker tính phần đã đo cộng phần giữ chỗ
còn lại tại cả ba cấp trước khi giao việc. Trạng thái unknown giữ nguyên slot
đến khi đối soát. Phần chưa đo được hiển thị riêng.

**Tạm dừng** đợi lượt đang chạy kết thúc. **Dừng** gửi lệnh hủy và giữ clone
cùng log để kiểm tra. Run chỉ chuyển sang stopped khi đã đối soát. Để tiếp tục
một run paused đã hết hạn mức, owner dùng **Tăng ngân sách run**, nhập lý do,
rồi người vận hành bấm **Resume run**. Cần còn hạn mức ở mọi cấp. API
`GET /api/projects/{id}/budget` nhận `run_id` tùy chọn. Cập nhật dự án bằng
`PUT /api/projects/{id}/budget`, cấp thêm cho run bằng
`PUT /api/projects/{id}/runs/{run_id}/budget`. Cả hai yêu cầu version hiện tại.
Runtime chưa bảo đảm được trần input sẽ từ chối strict. Xem thêm
[chính sách proxy riêng](../core/proxy/README.md#dedicated-factory-proxy).

## Kiểm tra

```bash
# Dùng đường dẫn/config rõ ràng để không collect test trong clone của dự án khác.
uv run --project factory pytest -c factory/pyproject.toml factory/tests -q
uv run --project factory ruff check factory/src factory/tests
uv run --project factory ruff format --check factory/src factory/tests
npm run build --prefix factory/web

# Browser fixture deployment riêng, không dùng data/operator thật.
cd factory/web
npx playwright install chromium
npm run test:e2e
```

Để chạy lại cùng suite trên cả SQLite và MySQL, cung cấp
`FACTORY_TEST_MYSQL_URL=mysql+pymysql://USER:PASSWORD@HOST:PORT/factory_test`.
Suite xóa/tạo lại schema **factory_test** cho mỗi case; dùng database test riêng.
Browser test đi qua create/start run→task→dispatch→checks→review→done,
pause/resume/stop, Git/conflict, các tab và
responsive 320/768/1024/1440px; axe kiểm accessibility. Test fixture không dùng
model. Live smoke trên camera dùng Codex thật, gồm hai session ACP đồng thời,
acceptance cú pháp và thay đổi tài liệu có phạm vi; không kiểm chứng camera/GPU/production runtime.

## Factory tự phát triển chính nó

Đã thực thi F37a/F37b bằng Codex thật qua Factory trên clone repo Agensh,
review và nghiệm thu từng task trước khi nhận task phụ thuộc. Quy trình,
kiểm chứng và những lỗi đã gặp: [self-development report](../docs/factory-self-development.md).
Factory lấy source từ commit trong mirror; source checkout chưa commit và các
commit thêm sau registration không tự xuất hiện trong run mới. Nghiệm thu chỉ
cập nhật mirror; operator vẫn review và tích hợp vào checkout phát triển.

Benchmark API Sessions trên DB tạm riêng, không dùng operator data:

```bash
uv run --project factory python factory/tests/benchmark_attempt_pages.py
```

Dataset 20.000 attempt, trang 50, warm-up 5, 100 request nối tiếp cho từng scope.
Mục tiêu p95 <100 ms; kết quả phụ thuộc máy, không thay thế load test đồng thời.
