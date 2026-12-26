# SWE-Agent-Factory — implementation backlog

Các mục F01–F42 theo [kế hoạch](plan.md) mô tả yêu cầu ban đầu và bằng
chứng triển khai. Xem [trạng thái sản phẩm](../docs/factory-implementation.md)
và [nghiệm thu 0.3](../docs/factory-release.md) để biết phạm vi hỗ trợ
hôm nay. Đường dẫn trong mục **Files dự kiến** và tên test ở các ticket
ban đầu là phác thảo. Mã Python nằm trong `factory/src/agensh_factory`.

`UT(name)` chỉ nhóm pytest tương ứng trong `factory/tests`. Chạy theo
file thực tế, ví dụ `uv run --project factory --locked pytest -c factory/pyproject.toml factory/tests/test_control_plane.py`.
`WEB` tương ứng `make -C factory web`, `UI(name)` là kịch bản Playwright
trong `factory/web/e2e`. Xem [các lệnh kiểm tra](../factory/README.md#kiểm-tra)
để chọn DB, Docker và các bài thử cần tài khoản Codex.

## M0 — Nền quản trị

### [x] F01 — Chốt hợp đồng dữ liệu và capability

**Mô tả:** Ghi ADR về source of truth, auth/deploy mode, task/run transitions,
dispatch receipts và harness capability; xác định model/image cho smoke đầu tiên.
**Acceptance:** Contract có scope/version/idempotency; xác định cách bootstrap
operator; map từng integration vào code nguồn và điều kiện môi trường.
**Verification:** Review contract với các negative cases trong plan; mọi blocker
có cách phát hiện preflight và trạng thái fallback rõ ràng.
**Dependencies:** Không.
**Tài liệu:** [Hợp đồng và quyết định thiết kế](../docs/factory-contracts.md).
**Scope:** S.

### [x] F02 — Bootstrap factory API

**Mô tả:** Tạo package/service Python riêng và health/readiness endpoint, dependency
lock và cấu hình môi trường không chứa bí mật; khởi tạo test command.
**Acceptance:** API chạy độc lập với benchmark; readiness phân biệt DB chưa sẵn
sàng; lỗi cấu hình không in secret.
**Verification:** `UT(api_bootstrap)`; import/start/stop smoke không gọi model.
**Dependencies:** F01.
**Files dự kiến:** `factory/pyproject.toml`, lockfile, `factory/__init__.py`,
`factory/api/app.py`, `factory/tests/test_api_bootstrap.py`.
**Scope:** M.

### [x] F03 — Factory database và migrations

**Mô tả:** Kết nối MySQL lâu dài, tạo schema project/run/audit ban đầu và migration
workflow; tách quyền DB với schema của stack run.
**Acceptance:** Fresh install và upgrade có dữ liệu đều chạy; restart không mất
project; schema version mismatch có lỗi rõ ràng.
**Verification:** `UT(storage)` trên MySQL thật; migration từ revision trước với fixture.
**Dependencies:** F02.
**Files dự kiến:** `factory/storage/database.py`, migration config + revision,
`factory/storage/projects.py`, `factory/tests/test_storage.py`.
**Scope:** M.

### Checkpoint C01 — F01–F03

- [x] API/database smoke qua; đã chốt identity/runtime contracts.
- [x] Không thay behavior benchmark; lưu command output kiểm chứng.

### [x] F04 — Operator identity và project permissions

**Mô tả:** Dùng thư viện auth được duy trì cho bootstrap/login/session và roles
owner/operator/viewer; chặn mặc định trước khi có membership.
**Acceptance:** API mutation bắt buộc identity và quyền; request sai project bị
chặn; session/logout/CSRF policy có test, không tin header identity từ client.
**Verification:** `UT(auth)` với impersonation/cross-project/missing-auth cases.
**Dependencies:** F03.
**Files dự kiến:** `factory/api/auth.py`, `factory/api/permissions.py`, membership
migration, `factory/storage/identities.py`, `factory/tests/test_auth.py`.
**Scope:** M.

#### [x] F04a — Định danh, session và API

Migration tài khoản, membership và session thu hồi được. CLI cấp tài khoản,
dependency chặn theo project, kiểm thử giả danh, thu hồi, CSRF và truy cập chéo.
2026-12-23, `test_auth.py`, `test_attempt_pages.py`, `test_runs.py` và
`test_control_plane.py` qua 62 cases trên SQLite/MySQL. Phiên trước 0005 cần
đăng nhập lại. Tài khoản bootstrap vẫn lấy từ file quyền 0600.

#### [x] F04b — Phân quyền trên giao diện

Lọc dự án, cấp/thu hồi quyền, hiển thị vai trò và ẩn thao tác vượt quyền trong
sáu tab. Kiểm tra Playwright bằng tài khoản giới hạn quyền.
2026-12-23, backend `d5591a7`. `npm run build --prefix factory/web` và toàn bộ
5 Playwright qua. `permissions.spec.ts` dùng hai phiên đăng nhập thực, kiểm tra
thay đổi quyền giữa phiên và đóng form khi mất quyền.

### [x] F05 — Web shell với sáu tab

**Mô tả:** Scaffold React/TypeScript, login state, project/run selector và sáu route;
thiết kế compact dashboard, error boundary và data-mode/freshness indicators.
**Acceptance:** URL/deep-link hoạt động; keyboard và màn hình hẹp dùng được;
tab chưa nối hiện unavailable, không sinh số liệu giả.
**Verification:** `WEB`; `UI(shell)` ở 320/768/1024/1440px; bàn phím/focus review.
**Dependencies:** F02, F04.
**Files dự kiến:** `factory/web/` scaffold/config, shell, routes, design tokens,
`factory/web/e2e/shell.spec.ts` — tách scaffolding khỏi UI nếu diff lớn.
**Scope:** M.

### [x] F06 — Đăng ký và chọn project

**Mô tả:** API/UI tạo project với repository/base branch, acceptance policy và
server-side credential reference; thêm read-only project details.
**Acceptance:** Refresh/restart còn project; không trả credential cho browser;
project selector chỉ hiện project được phép xem, validate URL theo host policy.
**Verification:** `UT(projects)`; `UI(project-registration)` với persistence/auth cases.
**Dependencies:** F03, F04, F05.
**Files dự kiến:** `factory/api/projects.py`, `factory/domain/projects.py`,
`factory/web/src/features/projects.tsx`, API client, `factory/tests/test_projects.py`.
**Scope:** M.

#### [x] F06a — Nguồn Git do máy chủ cấu hình

Thêm danh sách nguồn theo alias và endpoint cho phép, Git clone và fetch có
xác thực, lưu mapping bất biến. Kiểm tra nguồn cục bộ, URL bị cấm, credential
và clone từ Gitea riêng.
2026-12-23, `FACTORY_TEST_GITEA=1` chạy `test_projects.py` và `test_source_sync.py`
trên SQLite/MySQL, 20 cases qua với Gitea 1.22.6 loopback, gồm thu hồi credential.

#### [x] F06b — Chọn nguồn trên giao diện

Đăng ký dự án qua danh sách, lưu branch và policy. Xem lại chi tiết đã lưu
trong hộp thoại dự án. Kiểm tra reload và quyền giới hạn.
2026-12-23, `FACTORY_TEST_GITEA=1 npm run test:e2e --prefix factory/web -- project.spec.ts`
qua với backend `e392e6d`, Gitea private và Chrome headless. Server thử nghiệm thu
hồi container sau khi Playwright dừng.

### Checkpoint C02 — M0

- [x] Login → create/select project → reload hoạt động; project isolation có test.
- [x] Web build/typecheck và API tests qua; chụp trạng thái shell/live-unavailable.

## M1 — Giao việc và run

### [x] F07 — Task CRUD và tab Giao việc

**Mô tả:** Lưu title/description/criteria/priority/status, API list/detail và UI
tạo/sửa task; optimistic concurrency cho hai operator cùng chỉnh.
**Acceptance:** Criteria thiếu không được ready; revision cũ không ghi đè;
list có pagination/filter, mọi mutation có audit.
**Verification:** `UT(tasks)`; `UI(task-crud)` và dữ liệu còn sau restart.
**Dependencies:** F06.
**Files dự kiến:** task migration, `factory/domain/tasks.py`, `factory/api/tasks.py`,
`factory/web/src/features/tasks.tsx`, `factory/tests/test_tasks.py`.
**Scope:** M.

### [x] F08 — Dependencies và assignment lease

**Mô tả:** Thêm dependency DAG, attempts và transaction cấp owner duy nhất;
lease/version tách khỏi board CLAIM.
**Acceptance:** Từ chối cycle/cross-project dependency; task chưa sẵn sàng không
được giao; hai claim đồng thời chỉ có một lease hợp lệ, stale result bị từ chối.
**Verification:** `UT(assignments)` trên MySQL với cạnh tranh thật và lease expiry.
**Dependencies:** F07.
**Files dự kiến:** assignment migration, `factory/domain/assignments.py`,
`factory/storage/assignments.py`, `factory/api/task_actions.py`, test suite.
**Scope:** M.

#### [x] F08a — Lease có version và điểm chặn kết quả cũ

Giữ attempt làm lệnh giao việc, ghim phiên bản task và actor. Runner ghi lease
theo generation và slot, chặn kết quả sau expiry, recovery hoặc thay đổi version.
Kiểm thử tranh chấp thật, expiry trước khi chạy và trong lúc kiểm tra.
2026-12-23, 72 cases gồm `test_assignments.py`, `test_runs.py`, `test_acp_integration.py`,
`test_runner_failures.py`, `test_lifecycle.py`, `test_attempt_pages.py` qua trên
SQLite/MySQL. Cả ba trường hợp lệch lease, version và generation không tạo ref bàn giao.

#### [x] F08b — Bằng chứng lệnh và trạng thái sở hữu

Dùng chung truy vấn với F09. Hiển thị owner, slot và hạn lease ở chi tiết attempt,
phân biệt yêu cầu hủy với xác nhận kết thúc.

### [x] F09 — Command outbox và audit trạng thái

**Mô tả:** Lưu command/outbox cùng transaction assignment; worker claim theo lease,
idempotency key và API xem pending/accepted/running/succeeded/failed/unknown.
**Acceptance:** Retry HTTP không tạo command thứ hai; crash sau commit vẫn xử lý
được; audit ghi actor, target, correlation và outcome không chứa secret.
**Verification:** `UT(commands)` với kill/replay và command bị timeout không rõ kết quả.
**Dependencies:** F08.
**Files dự kiến:** command migration, `factory/domain/commands.py`,
`factory/runner/commands.py`, `factory/api/commands.py`, test suite.
**Scope:** M.

2026-12-23, F08b/F09. Lệnh giao việc dùng ID của attempt, trạng thái dispatch
riêng với nghiệm thu và slot lịch sử từ session.begin. Trên `a051f7d` và phần
API/UI kế tiếp, 42 cases SQLite/MySQL qua (`test_commands`, `test_assignments`,
`test_auth`, `test_control_plane`), build và hai Playwright factory/source qua.
Hai lệnh hủy đồng thời có một audit. Lệnh ở hàng đợi tiếp tục sau restart.
Lease quá hạn giữ slot để đối soát, chưa tự chạy lại.

### Checkpoint C03 — F07–F09

- [x] Task/dependency/assignment/outbox hoạt động với MySQL thật.
- [x] Chứng minh concurrent request và restart không cấp task sai/trùng.

### [x] F10 — Runtime preflight

**Mô tả:** Kiểm tra Docker host, image/harness/version, resources, repository access,
secret references và acceptance configuration trước khi launch.
**Acceptance:** Thiếu image/key/quyền báo lỗi actionable; preflight không sinh model
request; log che thông tin bí mật và không đọc tùy ý URL/path do client gửi.
**Verification:** `UT(preflight)` với fake runtime; một preflight trên host dự kiến.
**Dependencies:** F06, F09.
**Files dự kiến:** `factory/adapters/runtime.py`, `factory/runner/preflight.py`,
`factory/api/runtime.py`, web preflight panel, test suite.
**Scope:** M.

#### [x] F10a — Kiểm tra trên host runner

Kiểm tra mirror, quyền đọc source, command, ổ đĩa, Codex và phiên bản.
Khi chạy chế độ PR kiểm thêm Docker, Compose, image Gitea và CI có sẵn.
Không gọi model. Bảng kết quả và lệnh kiểm tra riêng nằm trong F12b.

2026-12-23, tám cases preflight trên hai DB và probe trực tiếp repo Agensh
với sáu lệnh. Codex CLI 0.180.0 đã đăng nhập, Docker 29.7.2, Compose 5.5.1,
hai image có sẵn. Không thực thi model trong preflight.

### [x] F11 — Prepare một run

**Mô tả:** Runner điều khiển prepare/render/provision/seed qua helper Agensh; lưu
run policy snapshot, directory và Compose project riêng.
**Acceptance:** Run API chỉ enqueue; runner lease ngăn prepare đồng thời; lỗi giữa
các bước được reconcile, không xóa output/stack của project khác.
**Verification:** `UT(run_prepare)`; fake-stack prepare/retry; kiểm tra rendered diff.
**Dependencies:** F09, F10.
**Files dự kiến:** run migration, `factory/runner/prepare.py`, project lifecycle
adapter, `factory/api/runs.py`, test suite.
**Scope:** M; tách từng adapter nếu cần quá năm file nghiệp vụ.

#### [x] F11a — Lease và checkpoint

Điều khiển theo run/version, chỉ ghi nhận kết quả của lease hiện tại. Tách
I/O khỏi DB transaction, giữ cấu hình chạy và kiểm tra trên cả hai DB.

#### [x] F11b — Compose Gitea và seed

Mỗi run PR dùng Gitea riêng trên loopback, cấu hình từ profile với image ID,
network, volume và nhãn ownership. Chỉ push từ mirror tới repository riêng
của run. Dừng/khởi động lại giữ volume để đối soát.

2026-12-23, kiểm tra với Gitea 1.22.6 và Docker Compose thật trên cả hai
DB. Bốn ca qua, gồm từ chối tài nguyên không đúng nhãn, đối chiếu SHA sau
khi chỉ mục Gitea bắt kịp, resume đúng container và dừng có xác minh.
Chế độ PR bật trong giao diện sau khi nối các gate F19–F21.

### [x] F12 — Điều khiển lifecycle run

**Mô tả:** API/UI start/pause/resume/stop; phân biệt desired/observed state và lưu
checkpoint, grace deadline, stop reason; UI theo dõi command result.
**Acceptance:** Start chưa đủ điều kiện bị chặn; pause ngừng dispatch mới; stop
chỉ succeeded khi đã đối soát runtime, không tự coi HTTP timeout là dừng xong.
**Verification:** `UT(run_control)` với fake worker và crash giữa lifecycle steps;
`UI(run-controls)` thể hiện pending/failed/unknown.
**Dependencies:** F11.
**Files dự kiến:** `factory/domain/runs.py`, `factory/runner/control.py`, run actions
API, web run controls, test suite.
**Scope:** M.

#### [x] F12a — Lifecycle và grace

Khi pause cho phép lượt hiện tại hoàn tất trong thời gian có hạn. Dừng
chờ xác minh stack và xử lý command pending/unknown qua restart.

2026-12-23, migration 0013, 62 cases prepare/control/usage/history qua trên
hai DB. Bổ sung kiểm tra crash sau render và pause với grace bằng 0, cả
năm cases chuẩn bị đều qua SQLite. Scope F11a và F12a cùng chuỗi trạng
thái, migration và test nên cập nhật trong một commit.

#### [x] F12b — Run controls

Cấu hình chính sách bàn giao và grace. Xem preflight, trạng thái mong muốn
và thực tế, checkpoint, lỗi và kết quả lệnh trên UI.

2026-12-23, Playwright factory.spec.ts và budget.spec.ts qua. Kiểm tra
riêng trước start, xem checkpoint và các lệnh pause/resume/stop qua sáu
tab. Thêm case alias macOS và chống chuyển hướng dưới runs, 12 cases
hai DB. Selector Gitea có cùng release với nghiệm thu PR ở F21.

### Checkpoint C04 — M1

- [x] Prepare/control có evidence trên stack thật và qua fault injection.
- [x] Run state và commands sống qua restart; failure paths hiển thị đúng trên web.

## M2 — Agent thực thi và sessions

### [x] F13 — Factory-mode assignment policy

**Mô tả:** Tạo skill pack/profile cho factory, prompt có assignment IDs và delivery
contract; tắt nhánh sync CLAIM→assignment cho task do factory quản lý.
**Acceptance:** Worker chỉ nhận task hợp lệ qua factory protocol; board claim không
đổi owner chính thức; benchmark pack cũ tiếp tục validate/render như trước.
**Verification:** `UT(factory_policy)`; validate pack mới + ba pack cũ; render-diff.
**Dependencies:** F08, F11.
**Files dự kiến:** `tasks/software_factory/skill_pack.py`, `compose_profile.py`,
assignment helper trong `skills/`, prompt/contract fixture, test suite.
**Scope:** M.

#### [x] F13a — Profile và hợp đồng giao việc

Dùng chung prompt có định danh cho Codex trực tiếp và Agensh ACP. Pack chỉ
đăng ký token budget và vai trò worker, bỏ các nguồn tự cấp việc.

### [x] F14 — Dispatch receiver và receipts

**Mô tả:** Mở rộng đường gửi/nhận lệnh để truyền command/attempt/generation,
kiểm chứng assignment authority, lưu durable receipt và reconcile trước retry.
**Acceptance:** Lệnh gửi lại được dedup; wrong/stale generation bị từ chối;
crash sau send/trước ack không tự tạo attempt mới hoặc prompt chạy trùng.
**Verification:** `UT(dispatch)` và router protocol tests với crash injection;
router build và worker Python compatibility checks khi đổi code tương ứng.
**Dependencies:** F09, F12, F13.
**Files dự kiến:** `factory/runner/dispatch.py`, runtime/assignment adapter,
`core/mini-router/src/dispatcher.ts`, receipt handler, dispatch test suite.
**Scope:** M; tách receiver compatibility thành subticket nếu diff vượt ranh giới.

#### [x] F14a — Ngăn gửi từ kênh sự kiện

Khóa cả DM, retry và tự khởi động lại qua mini-router trong factory mode.
Giữ nguyên cơ chế dispatch mặc định cho ba pack cũ.

2026-12-23, bốn pack qua skills check. So sánh render với 1d454dc qua
Docker Compose thực trả 3 vì thêm đúng hai file stacks/software_factory
cho 1 và 2 worker. Không khác biệt ở stack cũ. 12 cases qua trên hai DB.
TSC và node --test core/mini-router/tests/external-dispatch.mjs qua,
bao gồm luồng sự kiện mới và retry.

#### [x] F14b — Xác nhận từ runner

Đối chiếu lệnh với lease và receipt bất biến trước prompt. Khi không nhận
đủ xác nhận, phải đối soát thủ công trước khi mở lượt mới.

2026-12-23, 38 cases giao việc/ACP/cleanup qua trên SQLite và MySQL.
Có grant một lần từ runner qua stdin được kiểm tra dưới khóa lease sau
khi thấy native session. Hai lượt Codex thật qua, 16.233 token khi bị
dừng và 49.118 token khi tạo bản bàn giao. Nguồn Git gốc không đổi.

### [x] F15 — Ingest session events

**Mô tả:** Collector đọc ACP events/activity và archives, index generations/turns,
cursor transaction với source identity/boot và reconciliation.
**Acceptance:** Reconnect không tăng generation; replay không nhân event;
rotate/missing event chuyển partial/unknown, không tạo số 0 giả.
**Verification:** `UT(session_ingestion)` gồm emitter restart, rotation, truncated
line, duplicate và container mất kết nối.
**Dependencies:** F11, F14.
**Files dự kiến:** event/session migration, `factory/collectors/acp.py`,
`factory/storage/sessions.py`, session adapter, test suite.
**Scope:** M.

#### [x] F15a — Model thực tế và counter chi tiết của Codex

Đọc model từ kết quả thread/start, tách reroute theo turn, giữ các bộ đếm
cache write/reasoning dưới dạng thành phần. Kiểm tra trên Codex cài tại host
và kiểm tra không đổi hành vi của pack benchmark.

#### [x] F15b — Timeline và độ mới

Ràng buộc emitter, generation và turn với DB. Kiểm thử truncate, replay, gap
và reconnect. API và UI Sessions chung phạm vi với F16.

2026-12-23, migration 0012, 44 cases ingestion/capacity/migration rồi 32
cases sau khi thêm chế độ archive. Trên bản sao SQLite thật, chỉ mục 390
sự kiện thuộc 10 lượt, chạy lần hai không đổi 535 event, 93 usage hay
4.175.410 token. `factory index-session ATTEMPT_ID` chỉ nhận execution đã kết
thúc và event khớp dữ liệu đã lưu. Không lấy command line vào timeline.

### Checkpoint C05 — F13–F15

- [x] Factory mode không tranh owner với backlog sync cũ.
- [x] Dispatch receipt/replay và generation identity có behavioral evidence.

### [x] F16 — Tab Sessions

**Mô tả:** Query/API/UI slot, generation, turn, idle/running/stopped/unknown,
timeline, stop reason và điều khiển theo capability.
**Acceptance:** Bộ lọc project/run đúng quyền; stale data hiện rõ; stop/retry trên
UI hiển thị command state và không coi native reconnect là session mới.
**Verification:** `UT(session_queries)`; `WEB`; `UI(sessions)` với stale/error cases.
**Dependencies:** F05, F12, F15.
**Files dự kiến:** sessions API, query repository, web Sessions view, browser test,
query test suite.
**Scope:** M.

#### [x] F16a — Chi tiết phiên và retry có kiểm soát

Lấy timeline theo attempt và điều khiển hủy hoặc retry đúng phiên bản task.
Retry tạo lượt mới trên runtime/run cũ, bắt buộc qua kiểm soát quyền, ngân
sách và trạng thái. Không khởi động lại receiver cũ.

2026-12-23, 26 cases lệnh/lease/retry/phân quyền SQLite/MySQL và 4 browser
specs. Thử lại lượt checks thất bại, hủy lượt mới, generation thay đổi và
lượt cũ giữ trạng thái failed. Chi tiết có timeline sự kiện và trạng thái
receipt độc lập với kết quả nghiệm thu.

### [x] F17 — Worker health và resource capacity

**Mô tả:** Thu container health/CPU/RAM khi có quyền, hiển thị nguồn resource và
kiểm soát concurrency slot trên host ở mức ban đầu.
**Acceptance:** Slot bận không nhận hai assignment; thiếu stats hiển thị unavailable;
không launch vượt cap cấu hình dù nhiều request đến cùng lúc.
**Verification:** `UT(capacity)` với concurrent admissions và runtime stats unavailable.
**Dependencies:** F10, F14, F16.
**Files dự kiến:** capacity policy, runtime stats adapter, capacity query/API,
web resource panel, test suite.
**Scope:** M.

#### [x] F17a — Quan sát tiến trình theo process group

Adapter read-only lấy CPU/RSS của từng process group từ ps cho macOS và Linux.
Kiểm tra group con, pid đã kết thúc, output lỗi và máy thiếu quyền. Không thu
command line hoặc biến môi trường. Chỉ thống kê group được runner cấp phát.

#### [x] F17b — Snapshot và hàng đợi

Worker ghi snapshot, API kiểm tra generation và heartbeat. Tab Sessions hiển
thị slot, lý do xếp hàng, CPU/RAM có ghi nguồn, tách unavailable khỏi zero.
Gồm F38b về quan sát capacity. Container bổ sung cùng runtime stack.

2026-12-23, F17a do Factory giao Codex thật, `29f4b17` đã nghiệm thu.
F17b và F38b ghép adapter với API và UI. Ba mươi cases qua trên hai DB và
hai E2E Sessions qua. Host báo thông tin nhóm process, worker không gửi PID
hoặc tham số dòng lệnh. [Chi tiết](../docs/factory-self-development.md).

#### [x] F17c — Container trong stack

Hiển thị CPU, RAM và sức khỏe của Gitea theo đúng run. Không suy ra đây là
chi phí của riêng agent và không đọc stats ngoài phạm vi run được cấp.

2026-12-23, 15 cases adapter Docker, Gitea và capacity (SQLite/MySQL),
ba Playwright Sessions. Đã đo được CPU/RAM của container có nhãn đúng và
health endpoint. Snapshot quá hạn hoặc thiếu quyền hiển thị chưa xác minh.

### [x] F18 — Smoke một attempt thật

**Mô tả:** Dựng fixture repository có task nhỏ; dùng một worker/harness đã cấu hình
để nhận lệnh, chạy công cụ, tạo thay đổi và kết thúc attempt quan sát được.
**Acceptance:** Lưu ref/image/harness/model và evidence; interruption/reconnect
không tạo attempt trùng; task ở review, chưa done khi delivery gate chưa có.
**Verification:** Fake-stack smoke bắt buộc; opt-in live smoke có time/token cap;
thiếu credential được ghi blocked, không ghi pass.
**Dependencies:** F13, F14, F15, F16, F17.
**Files dự kiến:** stack smoke module, live smoke module, fixture repo generator,
`docs/factory-smoke.md`.
**Scope:** M.

#### [x] F18a — Opt-in live smoke

Repo Git dùng một lần, deadline độc lập, một lượt dừng vì token và một lượt
bàn giao có thay đổi. Dùng Codex đã đăng nhập. Kiểm tra Git, receipt và usage.
Hai ca qua 2026-12-23 cùng F15a và F35. [Bằng chứng](../docs/factory-smoke.md).

#### [x] F18b — Bàn giao qua stack PR

Thực hiện cùng F24, kiểm tra session, lệnh, SHA và model khi chạy Codex
thật trên fixture có Gitea và CI cô lập.

### Checkpoint C06 — M2

- [x] Một attempt thật liên kết đúng task/session và command receipt.
- [x] Trước tăng agent, kiểm lại crash/reconnect và CPU/RAM/concurrency cap.

## M3 — Delivery, quality và tiến độ

### [x] F19 — CI policy nghiêm ngặt cho factory

**Mô tả:** Thêm factory policy unknown/pending theo main SHA, không tự lift gate
sau một giờ; chặn auto-accept khi acceptance commands rỗng.
**Acceptance:** Unknown không trả bằng chứng CI success; main lỗi tiếp tục chặn
theo policy; legacy mode giữ semantics cũ với test riêng.
**Verification:** `UT(ci_policy)` cho unknown/head change/empty commands/timeouts;
skill validation và render-diff khi thay workflow/prompt.
**Dependencies:** F01, F13.
**Files dự kiến:** `skills/library/ci_gate.py`, factory skill pack, policy adapter,
gate test suite, acceptance fixture.
**Scope:** M.

#### [x] F19a — Gate bắt buộc theo SHA

Cùng F20a, bổ sung chế độ strict cho helper cũ. Unknown, pending, thiếu
command, sai SHA và approval không còn hiệu lực đều không đủ bằng chứng.

#### [x] F19b — CI độc lập

Kiểm tra base và head trong các container dùng một lần, không có mạng hoặc
socket Docker. Mỗi kết quả gắn command, SHA, nguồn và trạng thái thực thi.

2026-12-23, hai case isolated_ci qua, chạy trực tiếp Docker Linux.
Không có route hoặc socket Docker, lệnh chạy non-root, tách file tạm và
biến môi trường, bảo toàn exit code 42. Dùng index sạch nên export-ignore
và checkout đang sửa không làm lệch nội dung.

### [x] F20 — Review theo revision và reviewer authority

**Mô tả:** Ràng buộc review với revision, protected paths và danh tính được phép;
đối chiếu stale semantics với Gitea thật trước khi bật auto-accept.
**Acceptance:** Push mới làm approval cũ mất hiệu lực theo policy; self/unauthorized
review không đủ điều kiện; bootstrap settings tương thích với factory strict mode.
**Verification:** `UT(review_policy)`; Gitea integration contract test; legacy-mode regression.
**Dependencies:** F04, F13, F19.
**Files dự kiến:** `skills/library/peer_review.py`, bootstrap protection config,
factory review adapter, unit test, Gitea integration test.
**Scope:** M.

#### [x] F20a — Ràng buộc reviewer

Tách reviewer có quyền khỏi tác giả và người yêu cầu. Lọc đúng commit,
stale/dismissed và protected paths. Giữ hành vi mặc định cho pack cũ.

2026-12-23, strict_policy và factory_policy qua, gồm các probe từ
source assessment và tương thích legacy. Bốn pack hợp lệ, render so với
1d454dc chỉ thêm stacks/software_factory, exit 3 đã kiểm tra diff.

#### [x] F20b — Gitea branch protection

Cấu hình PR, check contexts và tài khoản reviewer. Đo stale khi push mới,
kiểm tra head_commit_id và fast-forward-only trên Gitea hiện có.

2026-12-23, sáu cases Gitea/stack trên hai DB. Xác minh trực tiếp hai
cách Gitea trả stale trong lúc cập nhật. Cùng một helper chặn SHA cũ
trong cả hai trường hợp. [Thí nghiệm](../docs/factory-delivery.md).

### [x] F21 — Delivery reconciliation và nghiệm thu

**Mô tả:** Liên kết Attempt→branch/PR→checks/review→Delivery; transition task từ
review sang done chỉ khi đủ acceptance/integration policy.
**Acceptance:** Agent summary/issue close không tự done; stale attempt/head không
được accept; decision ghi actor/policy/evidence/revision và audit.
**Verification:** `UT(delivery)` với failed/unknown CI, stale approvals, cancellation
và head thay đổi giữa đọc check và accept.
**Dependencies:** F08, F14, F19, F20.
**Files dự kiến:** delivery migration, domain acceptance, Gitea delivery adapter,
accept API, test suite.
**Scope:** M.

#### [x] F21a — Projection và giao nhận

Tạo issue và PR ở forge của run, kiểm chứng trạng thái check của hai SHA,
liên kết attempt với revision và lưu trạng thái delivery qua restart.

#### [x] F21a.1 — Chính sách dự án và dữ liệu bàn giao

Thêm delivery, khóa dự án bắt buộc PR, chặn đường giao trực tiếp và
nghiệm thu local cho run PR. Kết nối sync vào run cụ thể.

#### [x] F21a.2 — Tạo PR từ worker

Lấy snapshot hai SHA, chạy CI và phản ánh trạng thái ra issue/PR.
Kiểm tra nhánh sync cả khi kiểm thử thất bại.

2026-12-23, migration 0014, 32 cases control plane, migration và source
trên SQLite/MySQL. Hai cases delivery có Docker thật qua SQLite. Hai lần
sync tạo PR riêng, một lần fail, một lần chờ duyệt. Không đổi base và
không tự đóng issue hoặc task.

#### [x] F21b — Quyền duyệt và API

Yêu cầu duyệt gắn actor, lý do, revision và ticket tích hợp. Giữ đường
nghiệm thu mirror cho dự án local. Kiểm tra quyền khi thực thi.

#### [x] F21c — UI nghiệm thu

Chọn run Gitea, hiển thị PR, checks, quyền duyệt, hàng đợi và kết quả tích hợp.

2026-12-23, Playwright delivery.spec.ts dùng hai tài khoản đăng nhập riêng,
Gitea thật, xác nhận cả hai màn hình và mirror cùng revision. Axe qua ở
360 px. Ba spec factory, permissions, source chạy lại đều qua.

### Checkpoint C07 — F19–F21

- [x] Các probe lỗi gate của source-assessment trở thành regression tests.
- [x] Không có đường tự done từ agent claim, stale check hoặc approval sai quyền.

### [x] F22 — Tab Tiến độ

**Mô tả:** Pipeline/task blockers, event timeline và CI/review/delivery drill-down;
hiển thị completion theo accepted tasks với mẫu số rõ ràng.
**Acceptance:** Link xuyên task/session/PR/check; filter/pagination có scope;
partial source không bị hiển thị thành toàn dự án khỏe mạnh.
**Verification:** `UT(progress)`; `WEB`; `UI(progress)` với mixed succeeded/blocked/stale tasks.
**Dependencies:** F07, F15, F21.
**Files dự kiến:** progress queries, API, web Progress view, browser test, query tests.
**Scope:** M.

#### [x] F22a — Tổng hợp và truy vấn pipeline

Đếm một hàng mỗi task theo scope và liệt kê task theo cursor có lọc.
Chỉ tính đã nghiệm thu với bằng chứng tương ứng. Trả blockers và độ phủ.

2026-12-23, 42 cases progress, control plane và history qua hai DB. Khi
4 operator cùng đọc 20.000 task, trang 50 hàng dưới 50 ms p95 nhưng MySQL
tổng hợp p95 946 ms, vượt mốc 250 ms. F37e tối ưu trước khi bật trên web.

#### [x] F22b — Lọc và xem chi tiết trên web

Liên kết từng hàng với lượt chạy và bằng chứng. Giữ timeline và phân trang
riêng, kiểm tra khi đổi scope và khi còn thiếu dữ liệu.

2026-12-23, build và ba Playwright factory, pagination, progress qua, gồm
mẫu số 112 trên dự án và 4 trên run, cảnh báo thiếu dữ liệu, dependency,
commit check cũ, xem bằng chứng và axe ở 320 px.

### [x] F23 — Evidence và artifact access

**Mô tả:** Index test reports, diff/PR links và archive metadata; phục vụ log/artifact
đã che bí mật qua API có quyền thay vì đưa raw trajectory directory ra web.
**Acceptance:** Agent-reported và verified evidence có nhãn riêng; không path
traversal/cross-project download; artifact thiếu hoặc hết retention có trạng thái rõ.
**Verification:** `UT(artifacts)` với unauthorized/path traversal/secret fixtures;
manual mở evidence từ Progress và Sessions.
**Dependencies:** F04, F15, F21.
**Files dự kiến:** artifact migration/repository, artifact API, redaction/access
adapter, web evidence panel, test suite.
**Scope:** M.

#### [x] F23a — Kho bằng chứng và phân quyền

Chỉ mục trích đoạn log đã lọc trong DB cho owner, thời điểm và digest.
Không dùng đường dẫn file từ trình duyệt. Thiếu, hỏng hoặc hết hạn đều
không cho đọc nội dung. API có metadata cho thành viên theo quyền.

2026-12-23, 22 cases auth, progress, artifacts qua cả hai DB. Kiểm tra
truy cập chéo, thay đường dẫn, thiếu dữ liệu, digest sai và hết hạn.
Không đọc transcript, log thô hoặc tên đường dẫn client cung cấp.

#### [x] F23b — Thu thập và nâng cấp

Tách báo cáo cuối của agent khỏi transcript, đánh dấu tự báo cáo. Thu
log kiểm thử ở runner, hỗ trợ lập chỉ mục lại từ DB cũ mà không phục hồi
nội dung đã hết hạn.

##### [x] F23b1 — Runner và CLI

Chuyển output khỏi dữ liệu vận hành và chỉ xử lý các lượt đã kết thúc.

2026-12-23, 40 cases hai DB với Docker, cả run local và PR, gồm
bản ghi hết hạn, replay và CI thực. `factory index-evidence` cho dữ liệu cũ.

##### [x] F23b2 — Báo cáo agent

Chỉ lấy câu trả lời cuối trong receipt ACP hoặc sự kiện agent_message
của Codex. Không dùng nội dung này làm kết quả nghiệm thu.

2026-12-23, 22 cases SQLite và ba phiên Codex thật, [smoke 0016](../docs/factory-smoke.md).
Receipt giới hạn 64 KiB sau mã hóa, trích đoạn tối đa 4.000 ký tự.

#### [x] F23c — Đọc trong UI

Mở báo cáo và log theo SHA tại Progress và Sessions, kiểm tra quyền,
trạng thái thiếu dữ liệu và giữ gate CI khi xem evidence.

2026-12-23, build và Playwright factory, progress qua. Xem cùng output từ
lệnh Python ở Tiến độ và Sessions, kiểm tra modal với axe. Báo cáo agent
tách riêng, không thể dùng để qua gate.

### [x] F24 — E2E task tới delivery đạt nghiệm thu

**Mô tả:** Mở rộng smoke thành tạo task→dispatch→PR→CI→review→merge/accept→done
trên repository fixture, kèm một task cố ý fail acceptance.
**Acceptance:** Task đạt mới done; fail/stale/unknown không done; lưu đầy đủ trace
IDs và evidence để lặp lại kịch bản mà không đọc secret.
**Verification:** Fake-stack CI E2E và live-smoke một harness; thiếu môi trường
live giữ checkpoint pending, không dùng fixture success thay thế.
**Dependencies:** F18, F19, F20, F21, F22, F23.
**Files dự kiến:** live smoke flow, fake stack fixture, acceptance workflow fixture,
browser E2E, smoke documentation.
**Scope:** M.

2026-12-23, ba phiên Codex thật và Gitea trên Docker qua `test_live_delivery.py`.
PR đầu được chấp thuận, PR lệch base và PR trượt CI bị chặn.
`delivery.spec.ts` qua với cả case trượt CI 0/1 không có nút duyệt và
case nghiệm thu thành công. [Trace không chứa secret](../docs/factory-smoke.md).
Kiểm tra tiếp evidence khi tích hợp F22–23.

### Checkpoint C08 — M3

- [x] Có một delivery thật và một case bị gate chặn, quan sát được trên web.
- [x] Chỉ tăng số lượng worker sau khi E2E và recovery của luồng này qua.

## M4 — Git tree và conflicts

### [x] F25 — Git inventory/query API

**Mô tả:** Index refs/commit DAG/PRs, ahead/behind và worktree inventory từ nguồn
worker; pin SHAs cho diff, giới hạn fetch/query và scope credential server-side.
**Acceptance:** Branch graph đúng fixture phân nhánh/merge; worktree khác branch;
repository lớn có pagination và head đổi không trả diff sai revision.
**Verification:** `UT(git_inventory)` bằng local Git fixtures và Gitea adapter tests.
**Dependencies:** F11, F21.
**Files dự kiến:** Git adapter, Git read repository, Git API, worker inventory
adapter, test suite.
**Scope:** M.

#### [x] F25a — Snapshot Git và diff bị giới hạn

Phân trang DAG và nhánh theo snapshot. Cursor ký theo dự án, từ chối
revision expression và đổi ref giữa hai thao tác. Giới hạn thời gian, byte
và tiến trình Git. Chỉ đọc từ mirror tin cậy.

2026-12-23, 27 cases Git, usage và auth trên hai DB. Đọc đủ 207 nhánh
dù trùng tên với tag, kiểm tra cả hai parent, cursor sai và ref đổi.
Diff thử vượt 150.000 byte và chứa password được cắt và lọc đúng.

#### [x] F25b — Liên kết checkout và PR

Ghi nguồn, thời điểm và revision runner quan sát. Trả inventory checkout
theo trang, tách worktree của mirror với clone worker. Gắn task, lượt,
check và PR theo branch. Không trả đường dẫn host.

##### [x] F25b1 — Quan sát trên runner

Ghi checkout lúc tạo và khi kết thúc. CLI kiểm tra lại dữ liệu cũ, báo
rõ thư mục không có hoặc không còn tin cậy.

2026-12-23, migration 0017. 34 cases hai DB về runner, control plane và
đồng bộ source qua. CLI `factory index-checkouts` dùng trên host runner.

##### [x] F25b2 — Trình bày trong Git API

Ghép branch với attempt đúng ID và revision, thêm drill-down theo run.

2026-12-23, 18 cases về checkout, Git inventory và artifacts qua hai DB,
bao gồm clone và mirror thật, phân trang scope, path sai và symlink.

### [x] F26 — Tab Git tree

**Mô tả:** Graph + branch list + PR/checks + diff panel, liên kết task/session,
hiển thị worker worktree và source freshness.
**Acceptance:** Deep-link revision/diff; lịch sử dài không render vô hạn; keyboard
navigation và fallback list khi graph không đủ chỗ.
**Verification:** `WEB`; `UI(git-tree)` với merge commits, empty/unavailable và màn hình hẹp.
**Dependencies:** F05, F25.
**Files dự kiến:** Git view, graph component, diff component, API client, browser test.
**Scope:** M.

#### [x] F26a — Chọn và liên kết revision

Đường dẫn kèm ID dự án và cặp SHA cố định. Đối chiếu diff với SHA.
Chọn branch ngoài trang đầu, xem graph có giới hạn và lịch sử bằng bàn phím.

##### [x] F26a1 — Liên kết và diff

Chọn đúng project khi mở URL có SHA, panel so sánh chỉ hiển thị đúng
cặp đã chọn và cảnh báo khi rút gọn hoặc lọc.

2026-12-23, Playwright đọc diff Git từ URL trên fixture DAG. SHA sai
hoặc dự án không thấy đều bỏ nội dung trước đó.

##### [x] F26a2 — DAG có phân trang

Đồ thị, hai parent của merge commit, nút tải trang và lọc nhánh riêng.

2026-12-23, hai Playwright Git qua có axe 320 px, kiểm tra trực quan
1280 px. Mở trang tiếp theo, tìm nhánh, đi đến hai parent bằng bàn phím
và tải lại URL đúng revision sau merge.

#### [x] F26b — Inventory trên web

Xem được nguồn, checkout gần nhất, task và delivery. Kiểm thử giao diện
trên DAG có merge, thay đổi nhánh, lịch sử nhiều trang và màn nhỏ.

2026-12-23, 4 Playwright với Gitea, Git graph và sync qua. Xem checkout từ
branch, mở bằng chứng, xác minh cả PR fail và PR đã merge trên cùng run.

### [x] F27 — Isolated conflict checks

**Mô tả:** Worker job kiểm tra merge trong directory riêng; lưu base/head/result,
phân biệt overlap, unmerged conflict, stale result và Git execution error.
**Acceptance:** Không sửa checkout operator/worker; branch đổi làm result stale;
không gọi hook/mã dự án trong API hay coi mọi nonzero merge là conflict.
**Verification:** `UT(conflicts)` với intentional conflict/rename/binary/git error/
head change và snapshot checkout trước-sau.
**Dependencies:** F09, F25.
**Files dự kiến:** conflict migration, isolated Git runner, conflict classifier,
conflict job handler, test suite.
**Scope:** M.

#### [x] F27a — Giả lập merge cách ly

Dùng Git object directory tạm, đọc đúng SHA, không dùng config và merge driver
của checkout. Phân biệt overlap, conflict có paths, unrelated histories và lỗi Git.

2026-12-23, 29 tests Git, source và conflict qua. SHA-256 của mọi file
trong checkout kể cả .git khớp trước/sau. Git không chạy custom driver.
Kiểm cả rename/rename, tên chứa tab và newline, file binary và khác gốc.

#### [x] F27b — Hàng đợi có lease

Lưu snapshot, phiên bản, idempotency và trạng thái đối soát. Worker kiểm tra
ref trước và sau, phục hồi lệnh đã hết lease. API không chạy merge.

##### [x] F27b1 — Mô hình và worker

Migration tương thích conflict từ bản cũ. Chặn lease cũ và retry quá giới hạn.

2026-12-23, 22 cases migration, attempts, conflict jobs trên hai DB.
Hai scheduler tranh một lệnh, hết lease, branch đổi trong lúc chạy,
từ chối receipt cũ và dừng retry sau ba lượt đã qua.

##### [x] F27b2 — Action HTTP và kiểm tra nguồn

API nhận lệnh 202 theo cặp SHA. Một lần đọc refs mỗi trang. Đồng bộ nguồn
chỉ coi unmerged paths là conflict và giữ cả hai commit khi thất bại.

2026-12-23, 31 cases Git, sync và HTTP conflict qua. Kiểm tra yêu cầu
mới chỉ trả 202 và chưa chạy Git merge, SHA cũ bị chặn và replay lệnh
đã hoàn thành trả lại đúng ID cả khi branch đã bị xóa.

### Checkpoint C09 — F25–F27

- [x] Graph và isolated checks dùng SHAs thật, phân trang và classification đúng.
- [x] Chứng minh phép kiểm tra không thay đổi checkout đang làm việc.

### [x] F28 — Tab Conflicts và resolution workflow

**Mô tả:** Queue/filter/owner/evidence, thao tác assign/recheck và theo dõi xử lý
conflict; hiển thị claim collision tách biệt với Git conflict.
**Acceptance:** Không mark resolved thủ công khi chưa recheck revision mới;
overlap chỉ là potential; claim collision dùng assignment evidence, không verdict LLM duy nhất.
**Verification:** `UT(conflict_actions)`; `UI(conflicts)` tạo conflict→resolve→recheck.
**Dependencies:** F08, F26, F27.
**Files dự kiến:** conflict actions API, domain resolution, web Conflicts view,
browser test, action test suite.
**Scope:** M.

#### [x] F28a — Phân công và kiểm tra lại

Lưu owner, version, liên kết giữa các lần kiểm tra, trạng thái giải quyết
qua kết quả đã xác nhận. Phân quyền và truy vấn theo trang.

2026-12-23, 14 cases hai DB. Bản sửa merge sạch ở SHA mới đóng conflict
cũ. Xác nhận lại sau khi nhánh đổi, chặn owner không hợp lệ và retry lặp
trên nhánh thay thế không chứa commit gốc.

#### [x] F28b — Tranh chấp quyền nhận việc

Ghi audit khi có hai lệnh khác nhau cùng nhận một task. Tách khỏi kết quả
merge-tree. Chỉ ra lệnh đang sở hữu task và trạng thái hiện tại.

##### [x] F28b1 — Bằng chứng tranh chấp

Ghi nhận xung đột trong cùng giao dịch với việc từ chối claim. Không ghi
khóa thô hay sinh hai event khi gửi lại. Phân trang theo dự án.

2026-12-23, 34 cases cả hai DB. Hai tài khoản HTTP cạnh tranh giao cùng
task. Một attempt, một collision audit dù gửi lại lệnh của cả hai phía.
Khi hủy thành công, lịch sử giữ bằng chứng và đánh dấu không còn giữ task.

##### [x] F28b2 — Index và bộ lọc

Index timeline theo loại sự kiện. Kiểm tra query plan khi đo F37.

2026-12-23, 28 cases về lịch sử, scope và collision qua hai DB với
index timeline mới 0019.

#### [x] F28c — Giao diện xử lý

Bộ lọc, thông tin người phụ trách, thao tác recheck và xem diff với SHA
đã ghi. Kiểm thử browser từ conflict thật tới revision mới merge sạch.

##### [x] F28c1 — Tổng hợp và tìm branch

Theo dõi hàng đợi và lỗi trên cả dự án. Giữ được lịch sử kể cả khi
mirror không khả dụng. Chọn branch ngoài trang đầu.

2026-12-23, 12 cases API, action và collision qua, gồm kiểm tra lịch sử
ở trạng thái không thể đối chiếu nhánh do mirror bị di chuyển.

##### [x] F28c2 — Thao tác trên trình duyệt

Chọn người phụ trách, lọc kết quả, xem pair đã thay đổi và recheck.
Hiển thị riêng audit tranh chấp lệnh giao việc. Thử axe và responsive.

2026-12-23, build/typecheck, Playwright `conflicts.spec.ts` và
`factory.spec.ts` qua. Conflict README hai branch Git thật, phân công,
phát hiện đổi SHA, recheck kết quả và mở diff mới. Audit giao việc ở vùng
riêng. axe và bố cục 320 px qua.

### [x] F29 — Upstream sync qua integration policy

**Mô tả:** Factory sync tạo branch/PR thay đường push thẳng main, checkout/job riêng;
ghi origin mapping và kết quả sync về factory.
**Acceptance:** Upstream conflict thành item có evidence; sync thành công vẫn
đòi checks/review; hai sync không dùng chung directory hoặc ghi đè trạng thái nhau.
**Verification:** `UT(upstream_sync)` với concurrent jobs và push-refused; fake
Gitea flow + strict-mode rendered diff.
**Dependencies:** F20, F21, F27.
**Files dự kiến:** reusable sync helper, factory upstream adapter, sync command,
factory skill pack config, test suite.
**Scope:** M.

#### [x] F29a — Đồng bộ từ checkout nguồn vào mirror

Tạo task và attempt có khóa chống lặp, lưu hai SHA. Worker fetch vào clone riêng,
kiểm tra drift, chạy checks và ghi evidence khi có conflict. Review chặn nếu
source hoặc base đã đổi. Phạm vi gồm model/migration, sync adapter, runner và API.
Kiểm tra bằng repository thật trên SQLite và MySQL.

#### [x] F29b — Điều khiển sync trên Git tree

Xem trước hai SHA, yêu cầu sync, truy cập attempt/checks/review và recheck khi
có conflict. Playwright kiểm tra đường đi từ commit nguồn tới nghiệm thu. Gitea
dùng chung policy tạo PR và hàng đợi tích hợp ở F20–F21 và F30.

Kiểm chứng 2026-12-23, F29a/b (`bbe8398` và UI kế tiếp). `test_source_sync.py`
qua 10 cases SQLite/MySQL. Build TypeScript và `source.spec.ts` qua từ commit
nguồn tới review, xem diff, kiểm tra PASS, xác nhận mirror trước và sau duyệt.
Kiểm tra nguồn đã nằm trong lịch sử mirror ngăn tạo task thừa.

### [x] F30 — Serialized integration queue

**Mô tả:** Xếp PR theo project/base branch, kiểm tra lại trước merge khi main/head
đổi; giữ merge receipt và đối soát timeout với Gitea.
**Acceptance:** Hai PR cùng base không merge bằng evidence cũ; stale/cancelled
attempt bị chặn; crash sau merge không merge lại hoặc ghi delivery sai.
**Verification:** `UT(integration_queue)` với base race, provider timeout và restart;
E2E hai branch phụ thuộc cùng base.
**Dependencies:** F09, F21, F27, F29.
**Files dự kiến:** queue migration/repository, integration worker, merge adapter,
integration command API, test suite.
**Scope:** M.

#### [x] F30a — Tích hợp và khôi phục

Mỗi dự án chỉ có một lần tích hợp. Khóa trước khi duyệt, kiểm tra lại trước
khi merge, đối soát trạng thái Gitea và Git mirror khi mất acknowledgement.

#### [x] F30b — Đồng bộ upstream có PR

Áp dụng cùng luồng trên cho branch đồng bộ, từ chối source trôi revision.

2026-12-23, F21b và F30a/b, 10 cases test_integration/test_delivery qua
trên SQLite và MySQL với Docker thật. Kiểm tra revoke reviewer sau enqueue,
confirmed protected paths, sync trôi SHA, ngắt ngay sau merge, khôi phục chỉ
đọc PR và cập nhật mirror. Có 35 cases legacy/auth/lifecycle qua SQLite.

#### [x] F30c — Hai PR chung base và trạng thái không xác định

Chứng minh khóa liên dự án, chủ động kết thúc một PR chưa merge khi worker
mất phản hồi, không nhả khóa trước khi đối soát.

2026-12-23, ca mất ACK trước merge qua trên hai DB. Lệnh withdraw chỉ
nhả khóa khi PR đã đóng không merge và base giữ nguyên. Test Codex thật
tạo PR #2 và #4 cùng base. Chỉ #2 merge, #4 yêu cầu kiểm tra lại.
[Evidence và số token](../docs/factory-smoke.md).

### Checkpoint C10 — M4

- [x] Git tree và conflict queue dùng được end to end với hai branch thật.
- [x] Upstream/task integration cùng policy; race giữa main đổi và merge được test.

## M5 — Token burn và ngân sách

### [x] F31 — Durable usage ingestion

**Mô tả:** Đọc ledger/snapshot hiện có, lưu raw usage có source position và time
buckets, xử lý rotation/replay/missing usage/final evaluation.
**Acceptance:** Replay không nhân token; snapshot/ledger không cộng trùng cùng
request; cache/reasoning không cộng hai lần, thiếu usage được giữ coverage.
**Verification:** `UT(usage_ingestion)` với fixtures Responses/Messages/Chat,
counter reset, partial JSONL và ledger unavailable.
**Dependencies:** F03, F11, F15.
**Files dự kiến:** usage migration, usage collector, source adapter, usage repository,
test suite.
**Scope:** M.

#### [x] F31a — Usage theo vị trí nguồn

Migration giữ provider, generation, vị trí, bộ đếm chuẩn hóa cho từng dòng,
cursor transaction theo file và snapshot đối chiếu. Kiểm tra truncate, dòng
thiếu, reload và final-evaluation. Snapshot không dùng làm dòng chi phí thứ hai.
2026-12-23, 31 cases qua trên SQLite/MySQL gồm `test_usage_ingestion.py`,
`test_git_and_usage.py`, `test_acp_integration.py` và upgrade/downgrade. Dữ liệu
3 API đã chuẩn hóa khớp 57 token nhóm và 19 token đánh giá cuối.

#### [x] F31b — Tổng hợp, coverage và replay

Query theo cửa sổ, bucket, nhóm và tình trạng nguồn cùng F33. Kiểm tra nguồn
không sẵn sàng, khoảng trống, counter reset và provider không có usage.

### [x] F32 — Usage attribution theo attempt/session

**Mô tả:** Truyền correlation từ assignment qua runtime đến proxy bằng mapping
server kiểm soát; thêm request identity cho chống duplicate, giữ old row compatibility.
**Acceptance:** Worker không tự đổi task để né quota; unknown attribution hiện
unattributed; nhiều session/attempt nối tiếp không bị phân bổ token sai.
**Verification:** `UT(usage_attribution)` với stale worker, forged metadata,
late response sau rotate và format ledger cũ; proxy regression smoke.
**Dependencies:** F14, F31.
**Files dự kiến:** proxy metering adapter, `core/proxy/usage_meter.py`,
`core/proxy/model_proxy.py`, runtime correlation mapping, test suite.
**Scope:** M.

#### [x] F32a — Ánh xạ server

Một proxy riêng cho mỗi generation khi bật factory mode, request ID từ máy
chủ. Giữ format mặc định. CLI và runner xác minh ràng buộc giữa file, project,
run và attempt. Trường tùy ý trong payload không cấp quyền thay đổi attribution.
2026-12-23, 21 cases `test_attribution`, `test_usage_ingestion` và `test_acp_integration`
qua, 11 cases bổ sung sau khi gắn file vào runner. Proxy HTTP chạy loopback với
response fixture, chế độ cũ giữ format. Codex thật dùng nguồn ACP, tách riêng.

### [x] F33 — Tab Token burn

**Mô tả:** Usage query/API/UI tổng và burn rate theo time window, input/output/cache,
budget còn lại, coverage và drill-down có attribution.
**Acceptance:** Mỗi biểu đồ có time window/updated-at; không vẽ zero khi mất nguồn;
team budget khác total bao gồm final-evaluation được giải thích ngay trên UI.
**Verification:** `UT(usage_queries)`; `WEB`; `UI(usage)` với missing/stale/reset data.
**Dependencies:** F05, F31, F32.
**Files dự kiến:** usage API, query repository, web Usage view/chart, browser test,
query test suite.
**Scope:** M.

### Checkpoint C11 — F31–F33

- [x] Số token trên UI đối chiếu được raw ledger, không double count.
- [x] Attribution/coverage có negative tests; không tuyên bố cost per task khi thiếu dữ liệu.

#### [x] F33a — Truy vấn usage

Tổng hợp trực tiếp bằng SQL, lọc project/run/attempt và cửa sổ, nhóm theo
generation, thời gian, model và provider. Trả độ phủ, final evaluation và trạng
thái nguồn tách biệt. Kiểm tra dữ liệu không đầy đủ và quyền truy cập.

#### [x] F33b — Giao diện Token burn

Drill-down theo attempt, chuyển cửa sổ thời gian, coverage, ngân sách và chi phí
theo đơn giá đã cấu hình. Phối hợp F36, nghiệm thu bằng trình duyệt.

2026-12-23, 52 cases usage/attribution/pricing/runs qua trên SQLite và MySQL,
10 cases truy vấn và giá sau khi bổ sung cửa sổ một phút. Build và Playwright
`usage.spec.ts`, `factory.spec.ts` qua với estimate 2,25 USD, 25 token đánh giá
cuối, nguồn rotated, thiếu usage, modal theo generation và axe. Số liệu test
đến từ ledger chuẩn hóa riêng. Xem F37c cho usage ACP từ Codex thật.

### [x] F34 — Budget admission và reservations

**Mô tả:** Quota run/project, warnings, in-flight reservation và concurrency/output
limits theo provider capability; public API nêu soft/strict semantics.
**Acceptance:** Concurrent request không vượt reservation đã cấp; usage reconcile
giải phóng reservation đúng; strict mode bị từ chối nếu không có bound kiểm chứng.
**Verification:** `UT(budget_admission)` với MySQL/concurrent requests, provider
failure/no usage, reservation expiry và restart.
**Dependencies:** F09, F17, F32, F33.
**Files dự kiến:** budget migration/repository, budget policy, proxy admission
adapter, budget API, test suite.
**Scope:** M.

#### [x] F34a — Hạn mức và cấp slot

Tách quota project, run và xưởng. Đặt trước một lượng token khi cấp lease,
cấn trừ usage đã đo và giữ phần còn lại qua restart khi trạng thái chưa rõ.
Chặn strict khi runtime chưa chứng minh được giới hạn đầu vào/đầu ra.

2026-12-23, migration 0010. 69 cases SQLite/MySQL gồm hai worker cạnh tranh,
tiêu thụ một phần, giữ slot unknown, hồi phục, giới hạn run và luồng cũ.
Giới hạn native luôn soft. Chỉ phần giữ chỗ là ràng buộc khi cấp slot.

#### [x] F34b — Giới hạn proxy

Cấp phát theo request, giới hạn số request đồng thời, ràng buộc output và
xử lý request lỗi hay thiếu usage trên proxy riêng. Kiểm tra regression chế độ cũ.

2026-12-23, 16 cases attribution, admission, ingestion qua với proxy HTTP
loopback. Request cạnh tranh, thiếu usage, lỗi provider, giữ chỗ qua restart
và ghép nhầm generation đều được kiểm tra. Cả hai loại giới hạn đều là soft.

### [x] F35 — Budget stop/pause/resume reconciliation

**Mô tả:** Nối token-budget request_stop vào run control, ngừng dispatch và đối soát
request/worker đang chạy; resume có quyết định ngân sách mới rõ ràng.
**Acceptance:** Exhausted budget không tạo attempt mới; stop giữ work-in-progress
và evidence; UI phân biệt stop requested với stopped thực tế.
**Verification:** `UT(budget_control)`; fake-stack exhaustion/restart; live smoke
cap nhỏ khi có provider báo usage phù hợp.
**Dependencies:** F12, F18, F34.
**Files dự kiến:** budget-run bridge, runner stop reconciliation, factory budget
skill config, web budget action panel, test suite.
**Scope:** M.

#### [x] F35a — Điều khiển budget

Đối soát pause/stop và lưu lý do. Tăng budget có version, quyền, lý do và
thao tác resume riêng. Kiểm tra huỷ khi đang chạy, dừng chưa xác nhận, và replay.

2026-12-23, 56 cases hai DB. Process thật ghi `wip.txt`, dừng khi vượt quota,
giữ file và failure record. 38+14 cases sau khi tách quyền và thêm advisory
lock tránh hai tiến trình test reset schema MySQL cùng lúc. Pause cần quyết định
với version mới và resume riêng, stop không mở lại run.

#### [x] F35b — UI budget và capacity

Điều chỉnh quota trên giao diện cho owner, hiển thị phần giữ chỗ, mức dùng,
tình trạng thiếu dữ liệu, cảnh báo và nguyên nhân chờ slot.

2026-12-23, build và 3 browser specs qua. Form đóng băng phiên bản lúc mở,
từ chối ghi đè thay đổi của phiên khác. Duyệt thêm token không tự chạy lại.

### [x] F36 — Chi phí tiền theo bảng giá cấu hình

**Mô tả:** Pricing version/provider/model/cache tier/currency, estimate từ usage;
giữ token report hoạt động độc lập khi chưa có đơn giá.
**Acceptance:** Không có rate hiện unavailable; rate đổi không sửa lịch sử pricing
đã gắn report; hiển thị estimate và coverage, không gọi đây là hóa đơn provider.
**Verification:** `UT(pricing)` với effective dates/cache tiers/unknown model;
manual đối chiếu một bảng tính fixture.
**Dependencies:** F31, F32, F33.
**Files dự kiến:** pricing migration/repository, cost calculator, usage API cost
extension, web cost panel, test suite.
**Scope:** M.

#### [x] F36a — Phiên bản đơn giá lưu bất biến

Quản lý bằng CLI trên host. Chọn mức giá có hiệu lực theo provider/model khi
ghi usage, tổng hợp theo tiền tệ và phiên bản. Không áp ngược vào dữ liệu cũ.
2026-12-23, `factory add-price` thử trên DB tạm. 14 cases pricing, ingestion
và roundtrip migration trên hai DB qua. Phép tính thủ công cho dữ liệu thử
600k input thường, 300k đọc, 100k ghi và 100k output ở giá 2/0,5/3/6 cho mỗi
triệu token cho kết quả 2,25 USD, khớp 100% với API.

### Checkpoint C12 — MVP có đủ sáu tab

- [x] M0–M5 đều có evidence; sáu tab phản ánh live data hoặc unavailable rõ ràng.
- [x] Một task delivery thật, conflict thật và budget-control scenario đã chạy.
- [x] Demo/live tách nguồn; không coi số tiền estimate là actual billing.

## M6 — Vận hành nhóm và release

### [x] F37 — Query performance và cập nhật UI

**Mô tả:** Tối ưu cursor/index/pagination/polling jitter/cache; thêm stream cursor
nếu polling không đạt mục tiêu đã đo; backpressure cho collectors.
**Acceptance:** Không full-scan mỗi worker/mỗi tab; refresh không làm mất scope;
reconnect/cursor hết retention có resnapshot hợp lệ và không lộ project khác.
**Verification:** `UT(updates)`; UI reconnect test; benchmark có dataset, worker
count, host spec, p95 và mục tiêu được ghi trước khi chạy.
**Dependencies:** F22, F26, F28, F33.
**Files dự kiến:** query indexes migration, update API, collector scheduler,
web subscription/query layer, performance harness.
**Scope:** M.

### [x] F37a — Session history cursor API (local slice)

**Scope:** Bổ sung `GET /api/projects/{project_id}/attempts/page`, giữ nguyên API
list cũ. Keyset cursor ổn định theo `(created_at DESC, id DESC)`, page size 1–100,
response `{items, next_cursor}`. Cursor phải validate và bind project/run; không
lộ attempt ngoài scope hoặc bỏ/trùng row khi timestamp bằng nhau hay có insert
mới. Thêm composite indexes/migration và regression tests SQLite/MySQL với
hơn 100 rows, invalid cursor và cross-scope. Chưa tuyên bố hoàn tất toàn F37.
**Files:** API/query helper, models/index migration, backend tests (tối đa năm
file nghiệp vụ; test/docs riêng). **Verification:** focused/full backend suite,
migration roundtrip, Ruff. **Delivery:** real Codex qua Factory, operator review.

### [x] F37b — Sessions tải thêm trên UI (local slice)

**Dependencies:** F37a đã kiểm chứng và tích hợp vào mirror.
**Scope:** Sessions dùng cursor API, nút tải thêm có pending/error/retry/end;
không duplicate/mất các trang đã tải khi polling, refresh hoặc đổi tab. Reset
đúng khi đổi project/run; bỏ response muộn từ scope cũ. Metrics phải ghi rõ
phạm vi dữ liệu đã tải. Giữ task/progress behavior hiện có. Browser kiểm hơn
100 attempts, polling và chuyển run. **Files:** Sessions data hook/component,
Views/types và browser fixture/test; không đổi runtime ACP.
**Verification:** TypeScript/build, browser E2E/axe/responsive, review diff.
**Delivery:** real Codex qua Factory rồi review trước tích hợp.

### [x] F37c — Cursor cho tasks, runs và events

Giao Codex trên chính Factory, giữ tương thích API cũ. Cần phân trang theo
created_at/id và cursor ký, giữ scope project/run/filter, không lộ thông tin
ngoài quyền. Đo lại sau khi thêm index cho các truy vấn này.
2026-12-23, Codex thật giao `f6829a4`, merge `62bbd9a`, `test_history.py` 20/20.
Xem [bằng chứng và mức vượt hạn mềm](../docs/factory-self-development.md).

### [x] F37d — Tải dữ liệu theo tab và phân trang UI

Chỉ gọi các truy vấn liên quan, tránh quét lại toàn bộ lịch sử mỗi lần làm mới.
Đo độ trễ với nhiều operator và xác nhận khi đổi project, run hoặc tab.

#### [x] F37d1 — Index và truy vấn bổ sung

Bổ sung index theo project, trạng thái và phiên bản, tải attempt mới nhất và
dependencies theo trang task, query theo ID cho lượt còn sống và run được chọn.
2026-12-23, 42 cases SQLite/MySQL qua gồm `test_updates`, `test_history`,
`test_attempt_pages` và migration ngược tới 0001 rồi trở lại head.

#### [x] F37d2 — Polling và phân trang trình duyệt

Chỉ đọc dữ liệu tab hiện tại. Cập nhật đầu danh sách và những lượt còn thay đổi.
Cho phép lùi trang, lọc theo trạng thái, chọn dependency và run ngoài trang đầu.

#### [x] F37d3 — Tải đồng thời

Đo 4 operator và 20.000 bản ghi mỗi loại, warmup riêng, tối thiểu 100 mẫu mỗi
truy vấn. Mục tiêu p95 local dưới 250 ms cho một trang 50 hàng của tasks, runs,
attempts và events. Ghi máy, DB, kích thước mẫu và giới hạn đo vào release report.

2026-12-23, `factory.spec.ts`, `pagination.spec.ts` và hai `sessions.spec.ts`
qua sau build. `benchmark_workspace.py` qua cả hai DB với p95 cao nhất 43,76 ms,
[phương pháp và giới hạn](../docs/factory-performance.md). Tiếp tục rà F37 sau
khi tích hợp các nguồn Git, usage và evidence.

#### [x] F37e — Tham chiếu nghiệm thu bất biến

Ghi ID lượt đã nghiệm thu trong cùng giao dịch với trạng thái done. Backfill
theo actor, SHA và receipt cho release cũ. Giảm số lần join dữ liệu check
và JSON khi tổng hợp. Đo lại p95 ở F37 và kiểm tra migration trên hai DB.

##### [x] F37e1 — Migration và hai đường nghiệm thu

Lưu ID cùng trạng thái. Kiểm tra migration với cả dữ liệu đủ và thiếu.

2026-12-23, 10 cases gồm migration, progress và Gitea thật qua hai DB.
Nâng cấp bản sao SQLite của dịch vụ ghép đủ 12/12 task cũ, integrity_check ok.

##### [x] F37e2 — Truy vấn và dependency

Tổng hợp theo tham chiếu, chỉ gỡ chặn dependency đã có bằng chứng và đo lại.

2026-12-23, 60 cases progress, updates, history, assignments, control plane qua
hai DB. Cùng 20k task và 4 operator, lần đo chẩn đoán 24 mẫu đọc tổng hợp
đạt p95 116,21 ms MySQL và 23,98 ms SQLite. Đo chuẩn 100 mẫu ở F37.

#### [x] F37f — Đo các truy vấn đã tích hợp

Chạy lại bốn API và bổ sung progress, conflict, tranh chấp giao việc, usage.
Bốn người dùng, 20k dòng mỗi loại, 100 mẫu từng API. Giữ p95 dưới 250 ms cho
trang 50 hàng và tổng hợp tiến độ. Đo riêng báo cáo token toàn kỳ với mục
tiêu p95 dưới 1 giây và chặn quét lặp khi nhiều operator cùng xem.

2026-12-23, 31 cases về usage, giá và cập nhật qua hai DB. Đạt cả chín
ngưỡng trên SQLite và MySQL. [Bảng số đo](../docs/factory-performance.md).
EXPLAIN xác nhận index 0019 trên cả hai DB.

#### [x] F37g — Tải chậm và kết nối lại

Kiểm tra backend offline, request chậm hơn nhịp poll và cursor không còn
hợp lệ. Cho phép làm mới về trang đầu mà vẫn giữ project, run, bộ lọc.

##### [x] F37g1 — Đọc trang và Git

Chỉ một lần đọc mỗi phạm vi trong lúc chờ, đổi phạm vi thì bỏ kết quả cũ.
Có nút quay về đầu khi cursor task hết hiệu lực. Kiểm tra mất kết nối.

##### [x] F37g2 — Run và session

Tránh poll ghi đè kết quả lệnh. Khôi phục đang chọn run và lịch sử session
sau khi cursor cũ bị từ chối. Đảm bảo không giữ dữ liệu sau thu hồi quyền.

2026-12-23, 9 Playwright tests qua, gồm Gitea Docker, 3 kịch bản
session, 3 kịch bản reconnect, thu hồi quyền và một lượt đủ 6 tab.
Cursor cũ được thay và giữ nguyên run được chọn ngoài trang đầu.

##### [x] F37g3 — Tách dữ liệu kiểm thử

Đảm bảo fixture pagination không đưa cả runner vào trạng thái chờ đối soát
khi test sau cần đồng bộ nguồn. Tách tài khoản dùng riêng cho revoke cuối cùng.
Kiểm tra lại với cùng một server chạy toàn bộ kịch bản.

2026-12-23, build và 9 Playwright cases qua cùng một server, gồm request chậm
hơn một vòng poll, lỗi 503, cursor 422, quyền thành viên và source sync. Ảnh
`factory-connected.png`, `factory-unavailable.png` do `reconnect.spec.ts` sinh
khi chạy trong thư mục test-results của Playwright.

### [x] F38 — Capacity scheduling nhiều project

**Mô tả:** Global/project concurrency, admission fairness và isolation namespaces;
hiển thị lý do queued/capacity-blocked cho operator.
**Acceptance:** Hai project không vượt host cap; project không chiếm hết slot
trái policy; cancellation/restart không rò lease hoặc trừ capacity sai.
**Verification:** `UT(scheduler)` với hai project, cạnh tranh slot và lease recovery;
cross-project API regression.
**Dependencies:** F04, F08, F17, F34.
**Files dự kiến:** scheduler policy, capacity repository, runner scheduler,
capacity query/UI panel, test suite.
**Scope:** M.

#### [x] F38a — Lập lịch theo project

Giới hạn slot theo project và run, luân phiên theo lần nhận gần nhất, công bố
lý do chờ. Kiểm tra hai scheduler cạnh tranh một slot và không chặn project khác
do một hàng đợi hết budget.

2026-12-23, `test_scheduler.py` qua hai DB với queue ưu tiên, luân phiên,
chống bỏ đói, hai worker đồng thời và project hết hạn mức. Slot có nguồn gốc
không rõ vẫn chặn admission, slot đã định danh được giữ ở project sở hữu.

### [x] F39 — Restart recovery matrix

**Mô tả:** Fault-injection vào API/runner/collector/receiver và các boundary
commit/send/receipt/merge; bổ sung reconciliation còn thiếu được phát hiện.
**Acceptance:** Không duplicate assignment/attempt; unknown side effects được
đối soát trước retry; interrupted generation được giữ evidence/audit.
**Verification:** `UT(recovery)` + fake-stack process kills; live run restart có
ghi rõ runtime/harness đã kiểm chứng.
**Dependencies:** F14, F15, F24, F30, F35, F38.
**Files dự kiến:** recovery scenario suite, fault-injection fixture, reconciliation
helper, `docs/factory-recovery.md`.
**Scope:** M; bug riêng phát hiện ở đây thành subticket, không gộp refactor lớn.

### [x] F39a — Chẩn đoán lỗi sau khi ACP đã completed

**Kiểm chứng 2026-12-23.** `test_runner_failures.py`, `test_lifecycle.py` và
`test_acp_integration.py` qua trên SQLite và MySQL, 28 cases. EPERM khi không
xác nhận được process group chặn retry. Phase và traceback nằm trong
`failure.json` riêng. Lượt cũ không có traceback nên chưa suy ra syscall cũ.

**Nguồn:** Self-development F37a, 2026-12-23. Native receipt completed nhưng
runner báo `Operation not permitted` trước commit/checks; chưa lưu phase/stack
đủ để xác định chính xác syscall. Không tái hiện ở các lượt retry tiếp theo.
**Scope:** Lưu phase và traceback vào private artifact; phân loại cleanup chưa
xác minh thành unknown, kiểm tra process group trước recovery/retry. Không nuốt
EPERM hoặc coi receipt completed là delivery accepted. Thêm fault injection cho
các boundary cleanup/commit/checks. Xem [evidence](../docs/factory-self-development.md).

#### [x] F39b — Mất kết nối giữa các giao dịch

Giữ runner và heartbeat còn hoạt động sau lỗi DB tạm thời hoặc collector
thất bại. Ghi lại claim mất xác nhận commit và fence trước khi nhận lệnh
kế tiếp. Không đưa lỗi SQL, tham số hoặc traceback ra HTTP.

##### [x] F39b1 — Thử lại giám sát có đối soát

Thử mất ACK sau commit thật và lỗi DB sau receipt. Ghi lỗi nội bộ tối
thiểu cho controller lỗi, tiếp tục heartbeat, giữ trạng thái chưa xác định.

2026-12-23, 54 cases hai DB qua trong recovery, runner failures, lifecycle,
control plane và assignments. Giữ slot và trạng thái unknown khi DB xác
nhận không rõ, không lộ chuỗi thử bí mật vào API hay log supervisor.

##### [x] F39b2 — Tuần tự hóa lệnh ghi SQLite

Xác minh transaction đã giữ khóa ghi trước khi kiểm tra chủ sở hữu và
cho phép receiver chạy. Dùng cùng ranh giới cho bước publish và prepare.

2026-12-23, 31 cases qua trên SQLite/MySQL. Bài thử riêng SQLite dùng
kết nối thứ hai và thấy cửa sổ mất khóa trước khi sửa ở 9 lần kiểm tra.
Sau sửa không giành được khóa nào. Bỏ qua probe SQLite trên MySQL.

#### [x] F39c — Đối soát lần chạy bị ngắt

Kiểm tra process group, generation, CI, PR và nhánh đã publish trước retry.
Nhập nốt usage khi chắc chắn receiver đã dừng. Ghi bằng chứng cho từng
bước và giữ lịch sử. Không gọi lại model hoặc merge khi phục hồi.

##### [x] F39c1 — Receiver và telemetry

Kiểm tra tệp metadata và receipt. Phát hiện sai generation hoặc dữ liệu
hỏng. Replay các event cuối khi người vận hành xác nhận đã dừng.

2026-12-23, 55 cases qua trên hai DB. Từ chối receipt lệch session, metadata
hỏng, symlink và generation khác. Khôi phục đúng 19 token từ 3 event mẫu,
giữ bản tóm tắt chưa nghiệm thu. Lệnh đối soát lần thứ hai không nhả slot mới.

##### [x] F39c2 — CI và PR

Chặn khi còn container, PR đang mở hoặc chưa rõ trạng thái. Kiểm tra
xử lý mất ACK giữa lúc publish và commit. Ghi SHA thực tế khi đã có branch.

##### [x] F39c3 — Chặn sau lỗi publish có tác dụng phụ

Giữ unknown khi mất xác nhận push hoặc việc bị hủy sau khi phát lệnh tạo
PR. Kiểm tra ngắt và lỗi ngoại lệ ở cả local và Gitea.

2026-12-23, 22 cases SQLite/MySQL với Docker Gitea và CI thật qua.
Sau mất phản hồi tạo PR, chặn khi CI còn sống và khi PR mở. Xác nhận
đóng đúng PR không merge, giữ issue, SHA và yêu cầu cấp việc lại rõ ràng.

#### [x] F39d — Dừng tiến trình và chạy lại

Thử crash thật với runner, session và server tạm. Kiểm chứng idempotency
khi client gửi lại lệnh, khởi động lại với native Codex và đối soát
bằng CLI. Diễn tập hai project cùng dùng các slot.

##### [x] F39d1 — Commit xong trước HTTP thành công

Dừng API thật ngay sau 202 làm thay đổi ID khi gửi lại lệnh. Tái hiện với
lỗi commit có chủ đích. Sửa vòng đời transaction và kiểm tra HTTP 503 khi
ghi thất bại. Không báo nhận khi chưa commit.

2026-12-23, 18 cases auth, commands, transaction và process restart qua
hai DB. Trước sửa POST có thể trả 202 trong khi commit bị từ chối. Sau sửa
trả 503 khi lỗi. Dừng ngay sau 202 rồi replay trả đúng ID ban đầu.

##### [x] F39d2 — Restart tiến trình thật

Kiểm tra fixture hai dự án với local checks, kill API và worker, sau đó
kiểm tra riêng việc khôi phục phiên Codex thật đã được phép thực thi.

2026-12-23, SIGKILL API và worker trên SQLite/MySQL, chặn nhả slot khi
process group còn sống. Project thứ hai tới review. Một lượt Codex thật
qua ACP được phục hồi 49.318 token, không chạy lại model. Xem
[ma trận recovery](../docs/factory-recovery.md).

### Checkpoint C13 — F37–F39

- [x] Có báo cáo performance và recovery, không dùng con số benchmark upstream thay bằng chứng.
- [x] Hai project cạnh tranh tài nguyên vẫn đúng quyền và không thất lạc work.

### [x] F40 — Backup, restore và retention

**Mô tả:** Backup factory DB cùng artifact/run mappings, retention policy không
xóa dữ liệu của active run; restore vào deployment mới.
**Acceptance:** Restore đọc được tasks/audit/evidence; không tự dispatch side effects
từ backup cũ; backup không vô tình công bố secret/trajectory ra browser.
**Verification:** `UT(retention)`; diễn tập backup→restore→reconcile với dữ liệu
có command pending và run đã kết thúc.
**Dependencies:** F23, F31, F39.
**Files dự kiến:** backup CLI, restore/reconcile command, retention worker,
test suite, operations documentation.
**Scope:** M.

#### [x] F40a — Chế độ bảo trì trên một host

Khóa chia sẻ cho API và worker. Khóa độc quyền cho backup, restore và
retention. Lưu ID đợt restore ở DB để chặn worker và các lệnh thay đổi
cho tới khi chủ hệ thống hoàn thành đối soát. Hiện cảnh báo trên UI.

##### [x] F40a1 — Khóa và trạng thái DB

Kiểm tra tình huống dịch vụ còn sống, nhả khóa sau crash và từ chối ghi khi
đang đối soát một đợt khôi phục.

##### [x] F40a2 — Hiển thị và công cụ quản trị

Giải thích trạng thái read-only trong shell. Không cho CLI sửa trạng thái
hoặc nâng cấp trong lúc tiến trình bảo trì khác đang thay dữ liệu.

2026-12-23, 26 cases API, migration và restart cùng 6 maintenance cases
qua trên SQLite/MySQL. Khóa từ chối khởi động song song và ngăn CLI ghi
khi restore đang chờ. Build và 5 kịch bản UI qua, gồm chế độ chỉ đọc.

#### [x] F40b — Bản sao có thể chuyển máy

Xuất hàng DB theo bảng, kèm Git bundles đầy đủ, kích thước và SHA-256.
Giữ mapping, bằng chứng đã lọc và giá. Loại bỏ browser session, mật khẩu,
credentials, raw trajectory, đường dẫn worker và dữ liệu tạm. Phát hiện
archive thiếu, bị sửa hoặc không cùng schema.

2026-12-23, 12 cases hai DB qua. Clone bundle vào mirror mới giữ SHA.
Không có mật khẩu hay phiên đăng nhập trong dump. Kiểm tra mode file,
symlink, path traversal, sửa JSONL, cắt bundle, sai schema, tránh ghi đè.

#### [x] F40c — Restore và đối soát

Chỉ nhập vào đích sạch. Xác minh Git, giữ audit và mapping, vô hiệu hóa
credential cũ. Lưu dấu lệnh pending, chặn side effect trước khi xác nhận
máy cũ đã dừng và đối soát publication. Không tự replay khi mở lại.

##### [x] F40c1 — Áp dụng trạng thái an toàn

Các chuyển đổi DB và đối soát có audit. Thử task đã xong, chưa chạy, đang
chạy hoặc chờ merge cùng dữ liệu từ máy cũ.

2026-12-23, hai test SQLite/MySQL qua. Giữ intent và SHA khi ảnh chụp
có yêu cầu merge đang gửi, một attempt queued, một start pending và một
Git check queued. Từ chối reconcile thiếu xác nhận hoặc sai archive ID.
Không có việc được phát lại kể cả sau khi bỏ pause.

##### [x] F40c2 — Restore thực tế trên hai DB

Cài đặt bundle, dữ liệu, validation và CLI. Đo lại trường hợp corrupt và
cross-database. Diễn tập từ snapshot của chính dự án.

2026-12-23, CLI chuyển SQLite → SQLite, SQLite → MySQL và MySQL → SQLite.
Bản sao máy đang dùng giữ 535 event, 51 trích đoạn, 93 dòng usage,
4.175.410 token và cả hai base SHA. API chặn bỏ pause trước đối soát.
Xem [hướng dẫn và bằng chứng](../docs/factory-backup.md).

#### [x] F40d — Dọn dữ liệu đã hết hạn

Dry-run theo project và tuổi. Chỉ xóa tệp đã biết khi người vận hành
chọn apply, có audit. Giữ run đang hoạt động, checkout chưa bàn giao,
mirror, receipt và evidence. Kiểm tra đường dẫn lạ, symlink, chạy lại.

2026-12-23, 33 tests hai DB qua trên maintenance, backup, restore, retention.
Bỏ một chiều SQLite trùng. Kiểm tra xóa bị từ chối, liên kết, FIFO, lọc
theo project, run, lease và tuổi, hết hạn trích đoạn và chạy lại. Mọi
checkout và receipt đều được giữ. Xem [runbook](../docs/factory-backup.md).

### [x] F41 — Compose packaging và operator runbook

**Mô tả:** Đóng gói API/web/DB/runner, secret references, upgrade/migrations và
one-host deployment guide; CI daemon tách khỏi host control plane.
**Acceptance:** API không có Docker socket; dữ liệu factory giữ khi xóa run;
clean deployment và upgrade có thể lặp lại từ tài liệu không có secret thật.
**Verification:** Deployment smoke trên Linux; upgrade fixture; review env/log/
ports/volumes và trình diễn bootstrap operator.
**Dependencies:** F10, F37, F38, F40.
**Files dự kiến:** `factory/deploy/compose.yml`, Docker build config, example env,
`factory/README.md`, `docs/factory-operations.md`.
**Scope:** M.

#### [x] F41a — Phân biệt API và worker

Worker báo khả năng Codex theo heartbeat. API không yêu cầu có sẵn CLI.
Đọc kết nối DB và bootstrap từ tệp được chỉ định. Kiểm tra cấu hình sai,
mất heartbeat và offline. Bảo vệ dữ liệu operator khi khởi động lại.

##### [x] F41a1 — Trạng thái harness

Báo phiên bản, đăng nhập Codex từ worker. Từ chối giao trực tiếp khi chưa
sẵn sàng nhưng vẫn tra cứu được yêu cầu cũ theo idempotency key.

2026-12-23, 58 cases hai DB qua, gồm kiểm tra Codex CLI đã đăng nhập trên
worker khi API không tìm thấy binary, snapshot stale, mất heartbeat và replay.

##### [x] F41a2 — Secret từ file

Hỗ trợ password MySQL, bootstrap bằng secret file và từ chối cấu hình mơ hồ.
Đảm bảo cấu hình sai không rò rỉ nội dung bí mật vào log.

2026-12-23, 10 cases config, auth, maintenance qua, gồm mật khẩu có ký tự
đặc biệt, file sai, nhiều nguồn và init lần hai.

##### [x] F41a3 — Hiển thị khả năng trên màn hình giao việc

Chỉ báo Codex theo worker, trạng thái chưa biết, thiếu CLI hoặc chưa đăng
nhập. Đối chiếu trên browser với dữ liệu API.

2026-12-23, build và 4 Playwright qua, gồm đối chiếu trạng thái Codex
trên giao việc với API, nghiệm thu, 6 tab, axe và lịch sử Sessions.

#### [x] F41b — Tách daemon CI

Định tuyến cùng một daemon riêng cho preflight, chạy, kiểm tra và thu hồi
CI của một run. Từ chối khi mất daemon, nhầm với control hoặc thay thế
sau preflight. Giữ cấu hình local cho host đang sử dụng.

##### [x] F41b1 — Xác nhận và lưu daemon

Chỉ chấp nhận endpoint nội bộ qua Unix socket. Kiểm tra hai ID và ảnh tại
đúng daemon, lưu kết quả cùng policy.

2026-12-23, 26 cases preflight và prepare trên hai DB qua với Docker thật
và kiểm tra endpoint hỏng, trùng daemon, ảnh sai vị trí và cấu hình đổi.

##### [x] F41b2 — Ràng buộc thực thi và thu hồi

Kiểm tra lại daemon gắn với run cho mỗi lượt CI, cleanup và recovery,
ngăn dọn nhầm container hoặc báo sạch khi endpoint bị thay đổi.

2026-12-23, 22 tests command, CI, Gitea và phục hồi khi mất ACK qua. Đã
kiểm tra mất endpoint, thay daemon và cô lập theo cả 4 label. Smoke hai
daemon độc lập được ghi ở F41d.

#### [x] F41c — Ảnh Linux và dịch vụ Compose

Build web, Python, Git và runtime worker từ input tường minh. Chỉ worker có
quyền liên lạc với hai daemon dành riêng. Gói API, DB, volumes, bootstrap và
lệnh quản trị một host, không đưa credentials vào build context.

##### [x] F41c1 — Build context và hai image

Pin đầu vào, tách web và các binary worker. Kiểm tra bản build sạch,
phiên bản CLI, module ACP và loại file ngoài phạm vi.

2026-12-23, hai image build được trên Linux ARM64, context khoảng 1 MB.
API non-root đã init, migrate và phục vụ bundle, không cài Docker hoặc
Codex. Worker import được adapter, skills, CLI Codex 0.180 và Compose.

##### [x] F41c1a — Sandbox Codex trong Linux container

Khi kiểm tra image, Codex 0.180.0 cài được nhưng Docker mặc định ngăn
bwrap mở user namespace. Giữ workspace-write, worker non-root, không cấp
capability và kiểm tra sandbox trước khi công bố sẵn sàng. Thử ghi trong
và ngoài workspace, lưu phiên bản profile và checksum.

2026-12-23, Codex sandbox Linux thật chặn ghi ra thư mục bên cạnh và ghi
được trong workspace, CapEff=0, no-new-privileges và hai lớp seccomp.
Thiếu profile thì preflight từ chối. 12 tests qua, 2 test Docker được
chạy riêng trong nhóm preflight có Gitea. Profile dùng digest cố định.

##### [x] F41c2 — Compose cho một nhóm

Gói MySQL, API cùng web tĩnh, worker, hai daemon riêng và công cụ bootstrap.
Kiểm tra secret, socket, quyền, loopback, khả năng dừng và khởi động lại.

2026-12-23, init sạch trên engine Linux ARM64 với MySQL 8.4, cổng loopback,
worker heartbeat, sandbox Codex, khóa bảo trì xuyên container. Hai daemon
Linux có ID riêng, Docker chỉ nghe qua socket, worker non-root và API
không có socket. Chưa cấp credentials model cho container thử nghiệm.

#### [x] F41d — Kiểm chứng triển khai và nâng cấp

Smoke trên engine Linux với DB mới, nạp nguồn, chạy CI thật và nâng cấp từ
schema cũ. Xác minh control plane sau khi dừng run và khởi động lại. Ghi lại
runbook và giới hạn thực tế, dọn tài nguyên thử nghiệm.

##### [x] F41d1 — Smoke và upgrade có thể chạy lại

Test nâng schema, project qua Git và Gitea thật, bảo toàn dữ liệu và
receipt khi dừng, khôi phục dịch vụ.

2026-12-23, `FACTORY_TEST_DEPLOY=1` với test_compose.py qua trong
86,4 giây. Init, 0003 → head, migration lặp, quyền, sandbox, CI tách riêng,
review PR #2 tại `1ecd2025`, xác nhận group còn sống, backup, down, start,
đối chiếu merge receipt và log. Chỉ xóa volume của fixture dùng một lần.

###### [x] F41d1a — Xử lý hàng đợi push của Gitea

Lần diễn tập sau upgrade nhận HTTP 405 khi Gitea đang lập chỉ mục push
đầu tiên của nhánh. Kiểm tra hàng đợi trước khi tạo PR, giữ kiểm tra
review và SHA. Không phát lại lệnh merge mất phản hồi.

2026-12-23, 8 cases với Gitea thật và 4 vòng Compose liên tiếp merge
đúng head. Từng vòng dừng cả Gitea và CI, kiểm tra lại mirror. Xem
[bằng chứng hàng đợi](../docs/factory-delivery.md).

###### [x] F41d1b — Đối soát đúng PID namespace

Chạy recover ngay trong worker khi dùng Compose. Xác nhận PID/PGID
và hai daemon được quan sát từ đúng namespace. Không dùng API container
để tuyên bố tiến trình của worker đã dừng.

2026-12-23, thử trên Linux với một process group sống. Container mới trả
success sai, lệnh chạy trong worker chặn đúng. Sau khi dừng group thì
recover thành công. Đã chặn đường gọi thông qua admin của API.

##### [x] F41d2 — Hướng dẫn quản trị

Ghi lệnh thực tế và giới hạn về máy chủ, vận hành nhóm, backup, recovery
và quyền runtime. Kiểm tra lệnh trên deployment thử nghiệm.

###### [x] F41d2a — Đổi mật khẩu bootstrap

Lệnh reset-password đã đổi được mật khẩu thành viên. Hỗ trợ thay đổi
mật khẩu operator sau bootstrap bằng cửa sổ bảo trì, thu hồi phiên operator
và giữ phiên của thành viên không đổi. Kiểm tra không ghi đè khi đầu vào sai.

2026-12-23, 20 tests cấu hình, auth và bảo trì SQLite/MySQL qua. Đổi
mật khẩu operator bị từ chối khi online. Offline thu hồi đúng phiên,
giữ session thành viên và ngăn đăng nhập bằng mật khẩu cũ.

###### [x] F41d2b — Restore trực tiếp trên Compose

Tạo deployment nhận backup ở chế độ offline. Tránh heartbeat và tài khoản
làm bẩn DB đích trước khi restore. Diễn tập với hai thư mục và hai bộ
volume độc lập, chỉ mở khóa khi máy cũ đã dừng.

2026-12-23, `init-offline`, `restore`, API read-only và `reconcile-restore`
qua giữa hai instance dùng MySQL độc lập. Đối chiếu 6 project, 5 PR và
10 trích đoạn. Worker mới giữ pause, mật khẩu cũ bị từ chối. Đã dọn
hai cụm và volume thử. [Hướng dẫn](../docs/factory-operations.md).

### [x] F42 — Release acceptance và compatibility matrix

**Mô tả:** Nối suite factory vào CI, chạy toàn bộ acceptance trong plan; ghi phạm
vi hỗ trợ harness/host và limitations trước khi đánh dấu release usable.
**Acceptance:** Từng tab có live evidence; security/behavioral/DB/UI suites qua;
harness chưa live-tested ghi chưa xác minh, baseline Agensh không regression.
**Verification:** Bộ CI, môi trường Gitea tạm, Codex thật theo capability,
bốn skill pack, router build và render check liên quan.
**Dependencies:** F24, F28, F30, F35, F36, F39, F40, F41.
**Files dự kiến:** `.github/workflows/ci.yml`, release acceptance runner,
compatibility fixtures, `docs/factory-release.md`, root README factory entry.
**Scope:** M.

#### [x] F42a — Tải thực và kiểm tra điều phối

Kiểm tra bốn tiến trình cùng lúc với hai project, quan sát giới hạn, thứ tự
và giải phóng slot. Kiểm tra riêng `codex exec` trên repo tạm bằng CLI thật.

Đã chạy `test_concurrent_slots.py` trên hai DB với bốn tiến trình Git/check,
hai hàng đợi, sáu generation và không còn slot bị giữ sau khi qua kiểm tra.
`test_real_direct_codex_dispatch` dùng Codex 0.180.0 đã đăng nhập ngày
23 tháng 12, một lần giao lại trả cùng attempt, commit `28bc2c0311f0`
và 53.288 token. Checkout nguồn giữ nguyên.

#### [x] F42a1 — Tranh chấp khi ghi checkpoint run

Trong lượt nghiệm thu Compose ngày 23 tháng 12, worker đã tạo Gitea nhưng
không chuyển sang running trong thời gian chờ. Kiểm tra thứ tự khóa của
supervisor và giao dịch ghi checkpoint trên MySQL, thêm test hồi quy.

Đã tái hiện MySQL 1213 khi checkpoint giữ run và cần khóa ngoại project
trong khi supervisor giữ project và cần run. Cả hai giao dịch nay hoàn tất
khi khóa project trước. Ngày 23 tháng 12, 34 ca run/transaction qua,
hai skip theo dialect. Compose sạch nâng cấp 0003, merge PR #2
`49f2d3bd2898` và qua bài thử restart.

#### [x] F42a2 — Sessions cho Codex trực tiếp

Đọc JSONL thật từ `codex exec` để ghi nhận thread, turn, hoạt động,
cache write và reasoning. Kiểm tra replay, thiếu telemetry và phân quyền.
Hiển thị nguồn/thời điểm quan sát trên web và kiểm tra bằng CLI đã đăng nhập.

Ngày 23 tháng 12, `test_codex_telemetry.py` đã thử đọc giữa dòng, rollback,
đổi thread, lỗi tiến trình, log bị viết lại và lặp completion. 24 ca qua
với các test recovery/capability trên hai DB, hai ca login opt-in chạy riêng.
Phiên thật `55832404` có một turn và 53.194 token, xem [báo cáo](../docs/factory-smoke.md).

#### [x] F42a3 — Hiển thị phiên trực tiếp

Nối tab Sessions và bằng chứng với dữ liệu direct exec, phân biệt thời điểm
worker quan sát với timestamp từ ACP. Kiểm tra qua trình duyệt khi giao F42b.

Ngày 23 tháng 12, browser mở attempt thật `87b7ca46` đang chạy. Worker
đã ghi nhận thread, một turn và 8 sự kiện khi kiểm tra. Không tràn ngang
ở 1280, 768, 320px. Axe trên dialog 320px không báo lỗi. Sau khi CLI
thoát, session chuyển sang stopped trong khi runner tiếp tục kiểm tra.

#### [x] F42b — Tương thích render

Kiểm tra render sạch trên Docker Desktop và Linux. Giữ môi trường render
tách biệt với tài khoản người dùng, review diff với baseline.

Ngày 23 tháng 12, chính Factory giao Codex trực tiếp và nghiệm thu
`3ec729b`. Kiểm tra so với `1d454dc` trên macOS và Linux chỉ thêm
`stacks/software_factory`. Xem [hai lần giao](../docs/factory-self-development.md).

#### [x] F42c — Lệnh nghiệm thu và CI

Nối Gitea, kiểm tra policy, router, web, MySQL và các lệnh opt-in vào quy
trình kiểm tra. Giữ riêng ca dùng quota Codex và ca cần Docker đặc quyền.

Ngày 23 tháng 12, `8942f6f` và `6d5bfbe`. [Workflow CI](../.github/workflows/ci.yml)
dùng `make -C factory acceptance` với MySQL thử nghiệm, Gitea và Chromium.
Đã chạy tại máy phát triển, kiểm tra workflow bằng actionlint. Không
gọi model hay chạy daemon đặc quyền trong lệnh này. Xem [các bộ kiểm tra
theo môi trường](../docs/factory-release.md#bộ-kiểm-tra-theo-môi-trường).

#### [x] F42c1 — Thư viện TestClient

Tách dependency dành riêng cho TestClient vào nhóm dev và xử lý cảnh
báo khi chạy phiên bản Starlette đang khóa.

`7b37448` dùng httpx2 cho TestClient. Ngày 23 tháng 12, 46 ca
và bốn subtest trọng tâm qua trên Python 3.11 khi coi cảnh báo
DeprecationWarning là lỗi. Bản cài wheel riêng chỉ dùng dependency runtime.

#### [x] F42d — Phiên bản và hướng dẫn

Đồng bộ phiên bản API, web và lockfile. Cập nhật hướng dẫn khởi động,
hợp đồng và sơ đồ hệ thống theo bản đã chạy.

#### [x] F42d1 — Metadata bản 0.3

Lấy phiên bản giao diện và API từ metadata gói. Cập nhật hai lockfile
và xác nhận version khi build, cài đặt và khởi động.

Ngày 23 tháng 12, `55800be`. `uv build` tạo sdist và wheel có
21 migration. Cài wheel với dependency khóa và kiểm tra hash, chạy
`uv pip check`, `migrate` hai lần trên DB mới. API báo 0.3.0, web
đăng nhập được và worker nhận Codex CLI 0.180.0.

#### [x] F42d2 — Tài liệu sử dụng và vận hành

Cập nhật README, contracts, hướng dẫn cho agent và trạng thái triển khai.
Đối chiếu lệnh và liên kết với mã nguồn phát hành.

Ngày 23 tháng 12, cập nhật [cách chạy](../factory/README.md) và
[hợp đồng](../docs/factory-contracts.md). Đã thử `bash factory/dev.sh`
hai lần trên bản sạch `aa962b9`, dừng cả hai bằng Ctrl+C. Đã kiểm tra
link, endpoint OpenAPI, tên test, đăng nhập và cài từ wheel.

#### [x] F42e — Nghiệm thu và ma trận hỗ trợ

Đối chiếu tám tình huống trong plan, bằng chứng theo tab và giới hạn hỗ trợ.
Đưa bản đã kiểm tra lên instance local và đồng bộ project Agensh qua Factory.

Ngày 23 tháng 12, instance `ae29a2a` dùng schema 0021 trên hai project.
Lượt đồng bộ `250e529f` nghiệm thu `9e7c2ae` qua sáu lệnh kiểm tra.
[Báo cáo phát hành](../docs/factory-release.md) ghi kết quả tám tình huống,
sáu tab, các lần gọi Codex thật và những môi trường chưa kiểm chứng.

#### [x] F42e1 — Tương phản và trạng thái tải trên Giao việc

Với project thật, axe báo chữ số thứ tự quá nhạt ở 1440px. Kiểm tra cả
thanh tiến độ desktop và các trạng thái chưa có dữ liệu. Cải thiện khoảng
cách trong hộp thoại phiên.

Ngày 23 tháng 12, bài thử `factory.spec.ts` bắt lỗi color-contrast
trước sửa. Sau sửa, 5 ca Playwright của Giao việc, Sessions và Usage qua.

#### [x] F42e2 — Số phiên model theo project và run

Tách số thread Codex đã ghi nhận và phiên đang mở khỏi số generation,
bao gồm tình huống baseline, thiếu ID, reconnect, mất heartbeat và thao tác
đã sang giai đoạn kiểm thử.

Ngày 23 tháng 12, 16 ca capacity, scheduler và concurrent slots qua trên
SQLite và MySQL. Mất heartbeat trả null cho số phiên đang mở.

#### [x] F42e3 — Hiển thị số phiên

Cập nhật thẻ thống kê Sessions, kiểm tra thao tác theo scope, axe, layout
và dữ liệu thực từ phiên phát triển F42b.

Ngày 23 tháng 12, `e5eee51`. Khi chạy bản `f931f48`, Agensh có 8
thread, 12 generation, 13 attempt và 0 phiên đang mở. Đã đối chiếu
project camera và Agensh, cả 48 tổ hợp project, tab và kích thước màn
hình không tràn ngang và axe không báo vi phạm.

#### [x] F42e4 — Kiểm tra tải thống kê phiên

Thêm API capacity vào phép đo hiện có với 20.000 attempts, bốn tài khoản,
100 mẫu trên mỗi DB, giới hạn p95 dưới 250 ms. Ghi kết quả và giới hạn đo.

Lần đầu đo MySQL p95 373,90 ms. Truy vấn DISTINCT tốn 215–225 ms,
tra container đang chạy tốn 73–75 ms khi lịch sử có 20.000 lần dừng.

Ngày 23 tháng 12 sau hai thay đổi dưới đây, p95 đạt 76,80 ms trên
SQLite và 183,64 ms trên MySQL khi đo riêng. Xem [kết quả và ảnh hưởng
tải đồng thời](../docs/factory-performance.md).

##### [x] F42e4a — Đếm ID theo byte

Dùng cùng quy tắc phân biệt ID trên MySQL và SQLite. Kiểm tra ID chỉ
khác chữ hoa, giữ DISTINCT với reconnect và đo lại thời gian.

Ngày 23 tháng 12, `test_capacity.py` xác nhận hai ID khác chữ hoa
được đếm riêng khi một ID xuất hiện nhiều lần trên cùng project.

##### [x] F42e4b — Index trạng thái Gitea

Thêm index cho worker và tab Sessions để bỏ qua lịch sử đã dừng, kiểm
tra migration và EXPLAIN, sau đó chạy lại benchmark.

Ngày 23 tháng 12, `00d9ee8`, migration 0021. Đã kiểm tra EXPLAIN
và chạy `benchmark_workspace.py` đủ 100 mẫu cho từng API và DB.

#### [x] F42e5 — Xác nhận tiến trình sau dừng vì ngân sách

Ngày 23 tháng 12, lượt Codex thật `9e1bf4c1` nhận stop theo token.
Sau SIGTERM và SIGKILL, phép thử `killpg(pid, 0)` trả EPERM, sau đó
trả ESRCH. Giữ slot khi không có bằng chứng. Thử lại phép quan sát
trong thời hạn hữu hạn, không gửi lại lệnh chạy hoặc cấp quyền mới.
Kiểm tra cả EPERM kéo dài, tiến trình còn sống và Codex thật.

Ngày 23 tháng 12, ba ca hồi quy thất bại trước sửa. Sau sửa,
30 ca trên hai DB qua, cùng 50 nhóm tiến trình con thật. Chạy lại
`make -C factory live`, năm ca qua gồm dừng `91679749` tại ngưỡng
mềm, không tạo commit. Xem [kết quả](../docs/factory-smoke.md).

#### [x] F42e6 — Phủ lượt cũ khi đếm phiên

Đối chiếu dữ liệu camera sau nâng cấp có một generation Codex trước
thời điểm lưu biên nhận. Có usage nhưng không có ID phiên đã xác minh.
Báo riêng mọi generation model thiếu ID, loại checks, sync và lượt chờ
chưa cấp slot. Không nhập lại token từ log. Phiên còn mở với telemetry
bị gián đoạn phải báo chưa rõ.

Ngày 23 tháng 12, tái hiện trên hai DB. 40 ca capacity, ingestion ACP
và Codex trực tiếp qua sau sửa.

#### [x] F42e7 — Phân biệt số đo 0 với thành phần thiếu

##### [x] F42e7a — Dữ liệu và chi phí

Đối chiếu số lần có từng thành phần cache, reasoning và số lượt có đủ
điều kiện tính giá. Thiếu thành phần làm thay đổi giá thì không dự toán
lượt đó. Giữ tổng ngân sách input cộng output và số liệu cũ. Kiểm tra
trên hai DB và đo lại với 20.000 dòng.

Ngày 23 tháng 12, `1fc5d2c`. Đối chiếu `test_pricing.py`,
`test_usage_queries.py` và [bài đo](../docs/factory-performance.md).
p95 báo cáo token toàn kỳ đạt 147,92 ms trên SQLite, 469,37 ms trên MySQL.

##### [x] F42e7b — Hiển thị số đo trên Token burn

Hiển thị độ phủ theo thành phần khi thiếu, số đo 0 thật và đỉnh biểu
đồ 0. Kiểm tra trình duyệt với dữ liệu đầy đủ, một phần và thiếu.

Ngày 23 tháng 12, `628b7f9`. Hai ca `usage.spec.ts` qua trên
Chromium. Camera có 15 dòng báo cache read, thiếu toàn bộ số đo
cache write và reasoning. Hai thành phần thiếu hiển thị dấu gạch.

#### [x] F42e8 — Trình duyệt với Codex thật và PR độc lập

Tách lệnh opt-in cho một lượt gọi Codex từ web trên project tạm,
mở PR và kiểm tra diff bằng tài khoản owner thứ hai. Đối chiếu slot,
session, usage, tiến độ, Git và SHA tích hợp. Không dùng quota trong CI.

Ngày 23 tháng 12, `f931f48`. `make -C factory live-browser` qua
với Codex thật. Lượt `7f350f80` có một thread, 66.114 token,
[PR #2 được duyệt đúng SHA](../docs/factory-smoke.md).

#### [x] F42e9 — Chỉ bàn giao lịch sử đã tích hợp

Ngày 23 tháng 12, chạy `factory export` tại mirror Agensh `3ec729b`.
HEAD đúng nhưng mang theo 21 ref và remote trỏ về mirror, trong đó có
commit `3fa8d14` từng trượt kiểm tra. Cần chỉ xuất nhánh đã tích hợp
và lịch sử của nhánh đó, không giữ tag khác, nhánh riêng hay remote.
Kiểm tra trên Git thật, giữ nguyên nguồn và mirror, chặn ghi đè đích
có sẵn. Đối chiếu lại bằng bản xuất của Agensh.

Ngày 23 tháng 12, `9e7c2ae`. Mười ca `test_export.py` qua trên
SQLite và MySQL sau khi tái hiện đủ mười lỗi trên mã cũ. Factory đã
đồng bộ, kiểm tra lại và nghiệm thu qua lượt `574ecc2f`. Xem
[quá trình từ hủy đến bàn giao](../docs/factory-self-development.md#f42e9-và-bản-xuất-git).

#### [x] F42e10 — Nội dung gói phát hành

Ngày 23 tháng 12, kiểm tra tar sau khi chạy web phát hiện sdist đi kèm
bảy ảnh chụp Playwright và thư mục build. Giới hạn tệp đầu vào theo
loại gói. Kiểm tra lại tar và wheel sau khi chạy trình duyệt, gồm nguồn
giao diện, các migration và metadata. Không đóng gói dữ liệu vận hành.

Ngày 23 tháng 12, `6d5bfbe`. `make -C factory package-check` phát hiện
lỗi trước sửa, qua sau sửa. Thử riêng 17 tệp phụ, bao gồm trace, ảnh,
config, log và DB. Cả sdist, wheel đóng trực tiếp và wheel từ sdist
đều loại đủ 17 tệp. Wheel có đúng 88 tệp runtime. CI kiểm tra sau E2E.

#### [x] F42e11 — Làm rõ khi nào lượt bị hủy vì hạn mức

Sau F42e9, đối chiếu lựa chọn pause với thời hạn thực tế. Hiển thị rằng
lượt đang chạy có thể bị hủy khi hết thời gian chờ. Phân biệt với stop
và nêu khả năng phát sinh token trong thời gian chờ. Kiểm tra bằng
Playwright khi tạo run và đặt hạn mức project.

Ngày 23 tháng 12, `aa962b9`. `budget.spec.ts` báo nhãn cũ trước
sửa. Sau sửa, hai ca budget và factory qua. Kiểm tra riêng trên dữ liệu
F42e9, UI hiện số đã dùng 481.427 và vượt 221.427 tại cả bốn độ rộng.
Sáu lượt quét axe ở màn hình ngân sách và chi tiết phiên bị hủy đều qua.

#### [x] F42e12 — Tách nhãn phụ trong bảng dữ liệu

Ngày 23 tháng 12, ảnh chụp Tiến độ của Agensh cho thấy số lượt dính
liền tiêu đề task, SHA dính tên người duyệt. Tách nhãn trong các ô
dữ liệu và kiểm tra vị trí thực trên trình duyệt, bao gồm bảng có
mã lượt và người duyệt thật.

Ngày 23 tháng 12, `ae29a2a`. `progress.spec.ts` phát hiện khoảng
cách âm 15 px. Sau khi tách dòng, chín ca trình duyệt liên quan qua.
Đã xem lại ảnh Agensh và kiểm tra cả 48 tổ hợp dữ liệu trên bản mới.

### Checkpoint C14 — Bản vận hành nhóm

- [x] [Tám kịch bản trong kế hoạch](../docs/factory-release.md#tám-tình-huống-nghiệm-thu) đều có kết quả, bằng chứng và phạm vi đã kiểm chứng.
- [x] [Sao lưu, khôi phục](../docs/factory-backup.md), [xử lý gián đoạn](../docs/factory-recovery.md) và cách ly nhiều project đã được diễn tập.
- [x] [Hướng dẫn cài đặt và ngân sách](../factory/README.md) cùng [runbook](../docs/factory-operations.md) có quy trình khởi động, dừng, nâng cấp và xử lý lệnh bị kẹt.

## Quy ước cập nhật tiến độ

Với thay đổi mới, tách ticket khi cần, ghi phụ thuộc và tiêu chí kiểm
tra trước khi code. Gắn ngày, ref, lệnh hoặc liên kết bằng chứng sau khi
đã kiểm tra trên đúng môi trường. Giữ bí mật và log thô ngoài Git.

Bản 0.1 có quản lý project, task và baseline. Bản 0.2 bổ sung Project Run
và các lượt Codex trên [camera-ai-application](../docs/factory-implementation.md).
Bản 0.3 mở rộng tới vận hành nhóm trên một máy. Các thay đổi do chính
Factory thực hiện, gồm cả lần phải giao lại, được ghi trong
[nhật ký tự phát triển](../docs/factory-self-development.md). Các giới
hạn về runtime, hiệu năng, deployment và ngân sách có trong
[báo cáo nghiệm thu](../docs/factory-release.md).

## F43–F48. Giao việc lớn

- [x] F43. Mục tiêu và phân quyền trong một Project Run. Kiểm tra migration,
  cô lập project, quyền operator, chống lệnh lặp và lượt Planner chỉ đọc
  bằng test API với SQLite và MySQL.
- [x] F44. Sau F43, cho Planner đọc repo, hỏi và nhận trả lời hoặc đề xuất.
  Chạy test worker cho đầu ra sai, câu hỏi, ngữ cảnh, trả slot và nhật ký.
  Kiểm tra không có task thi công trước khi duyệt.
- [x] F45. Sau F44, sửa và duyệt một lần. Kiểm tra đồ thị phụ thuộc, giao
  dịch nguyên tử và duyệt lặp bằng hai client.
- [x] F46. Sau F45, dùng hàng đợi bền vững và cổng nghiệm thu. Thử song
  song, pause, khởi động lại, mất quyền, chờ trả lời và nghiệm thu theo SHA.
  Kiểm tra giữ nguyên luồng task thường.
- [x] F47. Sau F44–F46, hoàn thiện Giao việc, tiến độ, trạng thái chờ và
  Help. Kiểm tra bàn phím, màn hình nhỏ, ba trình duyệt và build frontend.
- [x] F48. Sau F47, chạy thử bằng CLI thật trên repo tạm, kiểm tra kết quả,
  chi phí và Git. Chạy hồi quy và đối soát dữ liệu khi nâng cấp cục bộ.

Ngày 26/12/2026, F43–F44 qua 57 kiểm tra có liên quan trên SQLite, 26
trong bộ kiểm tra kế hoạch và sao lưu trên SQLite/MySQL 8.4. Codex qua
Agensh ACP đã hỏi đơn vị tiền tệ, đọc được mã dịch vụ ngẫu nhiên từ
README và đề xuất đúng hai việc theo câu trả lời. Repo thử không thay đổi.

F45–F46 qua 27 kiểm tra về kế hoạch, tiến độ, điều phối và cấu hình
trên SQLite. Bộ thử khóa, quyền, trạng thái và phụ thuộc trên SQLite cùng
MySQL 8.4 qua 29 kiểm tra. Hai yêu cầu duyệt đồng thời chỉ tạo một bộ task.
Quyền giao tiếp có thể chuyển cho operator mới, giữ nguyên người duyệt.

F47–F48 đã nối [Giao việc lớn](../docs/factory-plans.md), Help và Sessions.
Bài thử giỏ hàng qua giao diện dùng một mục tiêu, một vòng hỏi đáp và một
lần duyệt. Hai lượt Antigravity chạy chồng nhau 35,2 giây. Sau khi kiểm
tra lại nhánh cũ trên nền mới và nghiệm thu cả hai kết quả, Factory tự giao
bước tích hợp. Kết quả 3/3, dùng 325.024 token gồm 194.355 token đọc từ
cache. Git ở repo gốc sạch. Chi tiết trong [báo cáo triển khai](../docs/factory-implementation.md#giao-việc-lớn).

Bộ hồi quy với Gitea qua 374 test và 4 subtest, bỏ qua 12 trường hợp tùy
môi trường. Đã chạy riêng CLI thật, SQLite và MySQL 8.4, kiểm tra khóa
và chuyển dữ liệu. Diễn tập nâng cấp và hạ schema trên bản sao giữ nguyên
nội dung 21 bảng hiện có.
