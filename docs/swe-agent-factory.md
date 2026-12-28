# SWE-Agent-Factory — định hướng triển khai

Tài liệu này ghi định hướng ban đầu. Để chạy bản 0.3, xem
[hướng dẫn cài đặt](../factory/README.md), [kiến trúc hiện tại](factory-implementation.md)
và [ma trận hỗ trợ](factory-release.md). Một số dịch vụ dự kiến đã được
thay bằng các adapter nhẹ hơn cho mô hình vận hành trên một máy.

Xem [sáu mốc bàn giao M1–M6](factory-implementation.md#sáu-mốc-bàn-giao-m1m6)
để đối chiếu phạm vi mới và cách bật từng tính năng. Số mốc trong phần đó
thuộc đợt phát triển sau 0.3.0, tách riêng với lộ trình gốc bên dưới.

Kế hoạch code chi tiết: [tasks/plan.md](../tasks/plan.md).
Backlog thực thi và checkpoint: [tasks/todo.md](../tasks/todo.md).
Các milestone dưới đây là định hướng ban đầu; thứ tự triển khai cụ thể dùng
theo kế hoạch code.

## Mục tiêu vận hành

Biến Agensh thành công xưởng phần mềm có người điều hành: nhận yêu cầu, chia
việc, giao agent, theo dõi thực thi, kiểm thử, review và tích hợp kết quả. Mỗi
sản phẩm bàn giao phải truy ngược được tới task, session, commit, PR và kết quả
kiểm chứng. Giữ cơ chế hợp tác phân tán hiện tại; control plane bổ sung khả năng
quản lý và quan sát cho con người.

## Nền tảng đã có và phần còn thiếu

| Nhu cầu | Nguồn hiện có | Cần bổ sung |
|---|---|---|
| Giao việc | Board CLAIM, Gitea issues, `skills/library/backlog_sync.py` | Task bền vững, tiêu chí nghiệm thu, dependencies, assignment và dispatch |
| Tiến độ | Board notes, `progress_digest`, CI gate, peer review | Read model thống nhất, timeline và trạng thái delivery |
| Git tree | Repository trên Gitea và checkout riêng của worker | Adapter branches/commits/PRs, graph, inventory worktree khi có nguồn dữ liệu |
| Session | `core/agent/acp_events.py`, `worker_session.py`, archives | Ingestion, lịch sử, dedup và trạng thái freshness |
| Token burn | Proxy `/usage`, `UPSTREAM_USAGE_LOG`, `usage_meter.py` | Snapshot lịch sử, rate theo cửa sổ thời gian, budget view và pricing tùy chọn |
| Conflict | Git/Gitea, board claims, peer-review policy | Kiểm tra merge cô lập, phát hiện overlap, hàng đợi xử lý và audit |
| Chạy dự án thật | `tasks/software_project_example/skill_pack.py` | Project runner; README của example xác nhận phần này chưa có |

## Kiến trúc đề xuất

```mermaid
flowchart TD
    Operator[Người điều hành] --> Web[Factory Web]
    Web --> API[Factory API: auth, task, command, query]
    API --> Store[(Factory state + audit + read models)]
    API --> Commands[Hàng đợi lệnh bền vững]
    Commands --> Runner[Project runner / dispatch adapters]
    Runner --> Harness[Agensh workers + routers + skills]
    Sources[Gitea + Board + ACP events + Proxy usage] --> Collector[Collectors / reconciliation]
    Harness --> Sources
    Collector --> Store
    API --> Updates[Snapshot + cập nhật có cursor]
    Updates --> Web
```

Các vị trí **dự kiến**, chưa phải thành phần đã tồn tại:

- `factory/api/`: API và xác thực operator, business rules, audit.
- `factory/runner/`: lifecycle dự án, command queue, dispatch và reconciliation.
- `factory/adapters/`: Gitea, board, ACP event files, usage ledger, runtime.
- `factory/web/`: giao diện điều hành.
- `factory/tests/`: kiểm tra nghiệp vụ và tích hợp với fixtures đã loại bí mật.

Đề xuất tận dụng Python cho control plane và MySQL sẵn có, với schema/migration
riêng; frontend TypeScript. Chốt framework và cách đóng gói khi bắt đầu MVP.
Không gắn business logic factory vào per-worker mini-router. Backend giữ mọi
credential và giới hạn phạm vi project/run; trình duyệt không gọi trực tiếp
Docker hoặc các endpoint nội bộ của board.

## Hợp đồng giao diện

Một shell chung chọn project và run, hiển thị tình trạng kết nối, lần cập nhật
cuối, budget và số blocker. Sáu tab chính có URL riêng, chia sẻ bộ lọc project,
run và khoảng thời gian. Desktop ưu tiên bảng và panel chi tiết; màn hình hẹp
cuộn bảng trong vùng riêng và đưa panel thành trang chi tiết. Dùng nhãn văn bản
cho trạng thái, hỗ trợ bàn phím, tránh chỉ phân biệt bằng màu.

| Tab | Nội dung chính | Hành động và điều kiện |
|---|---|---|
| Giao việc | Backlog/Kanban; mô tả, tiêu chí nghiệm thu, priority, dependencies, owner, branch và budget | Tạo/sửa task, giao worker, dispatch khi dependencies sẵn sàng; hiện command đang chờ/đã nhận/thất bại |
| Tiến độ | Pipeline task, blockers, CI, review và timeline có link bằng chứng | Mở task/PR/check, lọc theo owner và trạng thái; hiển thị quy tắc tính tiến độ |
| Git tree | Commit graph và danh sách branch; ahead/behind, PR, diff, worktree đã biết | Xem diff và bằng chứng CI theo SHA; phân biệt branch với linked worktree |
| Sessions | Worker slots, generations, turns, activity, kết thúc và lỗi | Xem timeline; pause/resume/stop chỉ bật khi adapter hỗ trợ và báo rõ phạm vi tác động |
| Token burn | Input/output/cache, requests, coverage, tokens/phút và budget còn lại | Lọc worker/model/run; tách số đo thật với chi phí ước tính |
| Conflicts | Merge conflict xác nhận, overlap tiềm năng, claim collision, stale branch | Gán người xử lý, xem files/SHAs/evidence, kiểm tra lại trước khi đóng |

Giao diện ưu tiên mật độ thông tin và bằng chứng vận hành; không dùng số liệu
mẫu để biểu thị hoạt động thật. Có trạng thái loading, empty, error, partial,
stale và demo rõ ràng. Chưa chọn một bộ nhận diện hoặc UI framework mới.

## Mô hình và quy tắc nghiệp vụ

- `Project`, `Run`: repository, cấu hình harness/policy, revision, hạn mức và
  lifecycle. Tách cấu hình khỏi bí mật; chỉ giữ tham chiếu tới secret.
- `Task`, `TaskDependency`, `Assignment`: yêu cầu, acceptance criteria, priority,
  owner, revision và lịch sử chuyển trạng thái. Một task có thể có nhiều lần thử.
- `WorkerSlot`, `Session`, `Turn`: slot thực thi khác session generation và khác
  turn. Reconnect tiếp tục generation không được tăng số session.
- `Delivery`, `Check`, `Review`: commit/PR, test results và approval gắn với SHA.
- `UsageSample`: nguồn, khoảng thời gian, agent/model và số token; mức liên kết
  session/task có thể chưa biết, không tự phân bổ khi thiếu attribution.
- `Conflict`: loại, mức chắc chắn, hai revision liên quan, files, evidence,
  người xử lý và lần kiểm tra lại.
- `Command`, `AuditEvent`: người yêu cầu, idempotency key, trạng thái thực thi,
  kết quả và correlation ID xuyên suốt đường đi của lệnh.

Task đi theo `backlog → ready → assigned → running → review → done`; có
`blocked`, `failed`, `cancelled` và chuyển trạng thái retry được ghi nhận.
`done` đòi hỏi đạt acceptance criteria, CI/review theo policy và delivery đã
được chấp nhận tại revision tương ứng. Hoàn tất một turn không đồng nghĩa hoàn
tất task. Dependency cycle bị từ chối; claim đồng thời cần transaction/lease;
dispatch retry phải idempotent và có reconciliation khi worker restart.

Session count dựa trên identity theo run/worker/generation, không đếm socket
connections. ACP event `seq` có thể bắt đầu lại khi tiến trình emitter restart;
cursor ingestion phải bao gồm nguồn file/boot hoặc offset và identity thích
hợp, không dùng riêng `seq` làm khóa toàn hệ thống. Mất event hay mất heartbeat
chuyển sang unknown/stale, đối chiếu runtime trước khi kết luận stopped.

Token burn = chênh lệch tổng input + output trong cửa sổ thời gian / số phút.
Cache đã nằm trong input chuẩn hóa; reasoning có thể nằm trong output. Không
cộng hai lần. Phân biệt tổng báo cáo và token tính vào budget, giữ semantics
`final-evaluation` hiện có. Request thiếu usage phải hiện số lượng/coverage;
reset counter cần xử lý theo nguồn/run. Chi phí tiền chỉ là ước tính theo model,
provider, cache tier, đơn giá và ngày hiệu lực được cấu hình.

Conflict tiềm năng từ file overlap không phải merge conflict xác nhận. Kiểm tra
merge chỉ chạy trong repo/workspace tạm biệt lập và lưu base/head SHA. Nếu head
đổi, kết quả cũ trở thành stale. Không chạy mã dự án hay hook không tin cậy
trong tiến trình API. Mọi thao tác merge thực tế vẫn qua CI/review policy.

## Lộ trình có tiêu chí nghiệm thu

### M0 — Khởi tạo định hướng

Lập `AGENTS.md`, bản đồ nguồn dữ liệu và tài liệu này. Đây là phạm vi khởi tạo,
không phải dashboard đã hoạt động.

### M1 — Control plane và dashboard quan sát

Đăng ký một project/run; dựng API với adapters và sáu tab. Task CRUD lưu bền
vững; dữ liệu quan sát có mode, source và timestamp. Telemetry chưa kết nối phải
hiện unavailable. Chưa có runner thì nút dispatch phải giải thích trạng thái
chưa hỗ trợ. Demo mode độc lập với live mode.

Nghiệm thu: tạo task rồi restart vẫn còn; xem commit/branch thật từ một repo;
ingest fixture và dữ liệu run thật khi có; session không tăng do reconnect;
usage không bị nhân đôi khi replay; mọi tab có empty/error/stale states và dùng
được trên mobile/bàn phím. Chỉ công bố phần đã tích hợp.

### M2 — Dây chuyền thực thi một dự án

Viết project runner từ software-project example: prepare, render stack, seed
repository, wake workers, dispatch, giám sát, pause/resume/stop, export và
evaluate. Tận dụng backlog/CI/peer-review/token-budget skills hiện có. Liên kết
Task → Assignment → Session → Branch → PR → Check/Review → Delivery.

Nghiệm thu: giao một task sửa code nhỏ, worker tạo PR, test/review có bằng chứng,
dashboard cập nhật và task chỉ done khi đạt gate. Restart runner không dispatch
trùng. Budget stop, cancellation và lỗi provider có trạng thái quan sát được.

### M3 — Conflict và tích hợp có kiểm soát

Thêm isolated merge checks, overlap detection, ownership collision và hàng đợi
xử lý. Kết quả theo cặp SHA, vô hiệu hóa khi branch đổi; tích hợp qua cùng gate
CI/review của dự án.

Nghiệm thu: hai branch cố ý sửa cùng đoạn code xuất hiện conflict xác nhận;
file overlap vẫn được phân loại riêng; recheck sau sửa đóng conflict; quá trình
kiểm tra không thay đổi checkout của operator hay worker.

### M4 — Vận hành nhiều dự án

Phân quyền project, quota/concurrency, audit đầy đủ, retention, backup/restore,
recovery và cảnh báo budget/blocker. Đo tải trước khi chọn message broker hay
thêm tầng lưu trữ. Kiểm tra phân quyền chéo project và backpressure collectors.

## Kiểm chứng triển khai

Tập trung test vào state transitions, concurrent assignment, idempotency,
replay/restart telemetry, attribution, authorization và phân loại conflict.
Integration tests dùng fake providers hoặc stack cục bộ không cần model token;
chạy một E2E với worker thật khi đã có runtime/credential phù hợp. Báo rõ kiểm
tra nào đã chạy, nguồn nào là demo và adapter nào chưa nối.
