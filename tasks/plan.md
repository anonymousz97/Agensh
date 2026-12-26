# Implementation plan: SWE-Agent-Factory

Ngày lập 23 tháng 12 năm 2026, dựa trên source
`b1b4a11e67d5dae759240b56c2babbbbf1344f73`.
Các mục 1–5 và 8 ghi thiết kế cùng rủi ro ban đầu. Mục 6, 7 và 9 mô tả
bản 0.3 đã triển khai. Xem [kiến trúc](../docs/factory-implementation.md),
[hợp đồng](../docs/factory-contracts.md) và
[kết quả nghiệm thu](../docs/factory-release.md).

Yêu cầu lấy từ [AGENTS.md](../AGENTS.md), [định hướng sản phẩm](../docs/swe-agent-factory.md)
và [đánh giá source ban đầu](../docs/source-assessment.md).
Theo dõi các ticket và checkpoint trong [backlog](todo.md).

## 1. Đầu ra sản phẩm

Một người điều hành có thể đăng ký repository, tạo project/run, nhập công việc,
giao agent, xem tiến độ và chi phí, kiểm tra nhánh/conflict, nghiệm thu và tích
hợp kết quả. Mọi task truy ngược được tới lần thử, session, commit/PR và kết quả
CI/review. Sáu tab có dữ liệu thật, quyền thao tác và trạng thái freshness.

Giả định triển khai đầu tiên:

- Self-host cho một nhóm, một Docker host Linux; web truy cập từ trình duyệt.
  Máy phát triển có thể dùng Docker Desktop nhưng phải kiểm thử runtime trên
  Linux trước khi công bố hỗ trợ. Chưa hứa hỗ trợ worker phân tán nhiều host.
- Thiết kế dữ liệu có nhiều project ngay từ đầu. Bắt đầu kiểm chứng với một
  project và một worker, sau đó bốn worker; đây là mục tiêu test, không phải
  năng lực đã đo. Hạn mức toàn host phải ngăn các project tranh tài nguyên.
- Tích hợp Gitea/Mattermost/board hiện có; tiếp tục hỗ trợ harness adapters của
  Agensh. Dùng một harness được cấu hình để chứng minh E2E đầu tiên, chạy matrix
  compatibility riêng trước khi tuyên bố tương đương trên mọi harness.
- Giữ model/provider/credential là cấu hình server. Không giả định người dùng
  đã cung cấp model key, image hay Docker daemon phù hợp.
- Run có thời hạn, ngân sách và lifecycle rõ ràng. Service factory sống lâu dài,
  không gắn vòng đời database quản lý vào stack tạm của một run.

Đưa sau bản vận hành đầu tiên: SaaS billing, tenant thù địch chung host,
Kubernetes, worker nhiều host, marketplace agent và tự động phân rã yêu cầu bằng
LLM. Task thủ công có dependencies phải chạy ổn trước khi thêm planner agent.

## 2. Kiến trúc và lựa chọn kỹ thuật

| Thành phần | Quyết định | Lý do và ranh giới |
|---|---|---|
| API | FastAPI/Python, service mới | Cùng hệ sinh thái repo; module hóa project/task/run/query, không mở rộng board thành toàn bộ factory |
| Web | React + TypeScript + Vite, SPA | Dashboard nội bộ không cần SSR; routing, cache/query và UI states phải được thiết kế rõ |
| State | MySQL riêng cho factory + migrations có version | Dùng công nghệ repo đã có; không mất task/audit khi xóa stack run |
| Commands | Transactional outbox + worker Python | Không chạy launch/merge trong request API; trạng thái lệnh tồn tại qua restart |
| Runtime | Agensh worker/router/skills | Tái sử dụng execution layer và event queue, bổ sung assignment protocol |
| Telemetry | Collectors + read models trong factory DB | Index sự kiện, usage, Git/CI; reconcile với nguồn khi mất event |
| Updates | Polling có cursor trước; stream sau khi cần | Đạt độ tin cậy và phân trang trước khi thêm kết nối dài |
| Deploy | Docker Compose self-host | Một entrypoint tài liệu hóa; API không giữ Docker socket; runner là thành phần có quyền runtime |

Không khóa version framework trong kế hoạch. Khi scaffold phải kiểm tra compatibility,
pin version/lockfile, dùng môi trường dependency riêng cho factory và giữ nguyên
toolchain benchmark. ORM/migration/auth/UI libraries chọn ở F01–F04 dựa trên
compatibility và nhu cầu; không tự viết thuật toán bảo mật hoặc migration engine.
Không thêm broker ngoài MySQL trước khi đo được nhu cầu.

Nguồn đối chiếu kỹ thuật đã đọc:
[FastAPI modular applications](https://fastapi.tiangolo.com/tutorial/bigger-applications/),
[React SPA và Vite](https://react.dev/learn/build-a-react-app-from-scratch).

```mermaid
flowchart LR
    Browser[Factory Web: 6 tabs] --> API[Factory API + auth]
    API --> DB[(Factory DB: tasks, commands, audit, read models)]
    DB --> Runner[Runner + outbox consumer]
    Runner --> Stack[Agensh stack per run]
    Stack --> Sources[ACP + Board + Gitea + Usage]
    Sources --> Collector[Collectors + reconciliation]
    Collector --> DB
    Runner --> Merge[Isolated integration jobs]
    Merge --> Sources
```

## 3. Quyền sở hữu dữ liệu và hợp đồng thực thi

### Task và dispatch

Factory là nguồn chính thức của task state, assignment, dependencies và nghiệm
thu. Gitea issue là projection có external ID và revision; cập nhật ngược chỉ
qua mapping/transition hợp lệ, tránh vòng lặp sync. Trong factory mode, skill
backlog hiện tại không được tự ghi đè assignment của factory. Board tiếp tục
chia sẻ ngữ cảnh; CLAIM là đề xuất/thông tin, không cấp quyền thực thi.

Nhóm đối tượng tối thiểu:

- `Project`, `ProjectMembership`, `Run`, `RunPolicySnapshot`.
- `Task`, `TaskDependency`, `Attempt`, `AssignmentLease`.
- `WorkerSlot`, `SessionGeneration`, `Turn`, `RuntimeObservation`.
- `Delivery`, `CheckResult`, `ReviewDecision`, `Conflict`.
- `Command`, `OutboxEntry`, `CommandReceipt`, `AuditEvent`.
- `EventCursor`, `UsageRecord`, `UsageBucket`, `BudgetPolicy`, `ArtifactRef`.

Schema được thêm theo từng slice, không tạo toàn bộ model chưa dùng ở đầu dự án.
Task chuyển `backlog → ready → assigned → running → review → done`, có
`blocked/failed/cancelled`. Mỗi lần retry tạo Attempt riêng. Completion, lease
expiry, cancellation và acceptance là sự kiện khác nhau. Task chưa có acceptance
không được chuyển ready. Dependency cycle bị từ chối; task lỗi không tự giải
phóng dependency của task sau.

Dispatch mang `project_id`, `run_id`, `task_id`, `attempt_id`, `command_id`,
assignment version và expected worker generation. Assignment transaction và
outbox commit cùng nhau. Receiver lưu receipt và kiểm version trước khi chạy.
Không dùng shared secret hoặc tên agent tự khai như quyền của một attempt.

Không tuyên bố exactly-once cho tác động ngoài DB. Nếu crash sau khi gửi mà
chưa nhận receipt, runner phải đối soát; giữ trạng thái `unknown/reconciling`
và không tạo attempt mới mù quáng. Fencing bảo vệ cả cập nhật kết quả lẫn đường
tích hợp PR. Branch của attempt có tên duy nhất, retry không dùng lại workspace
cũ đang có tiến trình sống.

### Run và session

Run có `draft/preparing/ready/running/pausing/paused/stopping/stopped/evaluating/
completed/failed` và lỗi có retry policy. Trạng thái yêu cầu khác trạng thái
quan sát được. Pause ngừng cấp việc mới, kết thúc/interrupt lượt hiện tại theo
grace policy rồi lưu checkpoint; resume khôi phục công việc chưa kết thúc qua
attempt/generation phù hợp, không hứa giữ nguyên native conversation.

Mỗi run có directory/Compose project/network riêng, cấu hình immutable và
tham chiếu secret. Runner lease ngăn hai process cùng điều khiển một run.
Không suy ra stopped từ timeout HTTP. Stop phải xác nhận tiến trình đã kết thúc,
archive/checkpoint và các command liên quan đã được reconcile.

### Delivery và quality

- `done` cần acceptance của task, kết quả CI/review đúng revision, delivery được
  chấp nhận và kết quả tích hợp theo policy. Agent nói xong/turn.end/issue closed
  riêng lẻ không đáp ứng điều kiện này.
- Health gate có unknown/pending, không tự xanh khi thiếu check; mặc định không
  tự bỏ chặn main lỗi. Approval có hiệu lực theo revision và quyền reviewer.
- Chế độ factory bắt buộc acceptance commands hoặc manual acceptance policy rõ
  ràng. Manual approval giữ tên người duyệt, lý do và evidence.
- Upstream sync và merge task đi qua cùng integration policy. Khi main đổi sau
  kiểm thử, kết quả integration phải kiểm tra lại hoặc được chứng minh còn hợp
  lệ theo policy; không lấy check của SHA cũ để duyệt SHA mới.

### Telemetry, Git và chi phí

Event envelope có scope, source identity/boot, source position, observed/source
timestamp và schema version. Ingestion dedup và cập nhật cursor/read model
atomically. Lịch sử session được giữ cả khi file nguồn rotate; API trả freshness,
coverage và trạng thái unavailable/partial thay vì số 0 giả.

Git graph lấy refs/commit DAG thật và phân trang. Worktree inventory là dữ liệu
checkout của từng worker, không đồng nhất với branch trên Gitea. Conflict check
chạy biệt lập, không chạy hook/mã dự án trong API, lưu base/head SHAs, phân biệt
overlap, confirmed conflict, stale branch và git error. Mark resolved chỉ sau
recheck; quá trình kiểm tra không thay đổi checkout đang làm việc.

Usage gốc giữ request ID, agent/model và correlation được xác minh; request
thiếu attribution phải hiện unattributed. Budget = input + output; cached input
và reasoning không cộng thêm. Burn rate dùng cửa sổ thời gian nêu rõ, giữ
final-evaluation tách biệt. Tiền là estimate với pricing version/currency và
coverage. Ngân sách ban đầu là soft limit như source, hiển thị khả năng vượt do
in-flight; reservation chỉ được gọi strict trong các adapter có upper bound
kiểm chứng được. Không biết bound input thì từ chối strict mode, không hứa sai.

## 4. Hợp đồng giao diện

Shell hiển thị project/run, trạng thái kết nối, thời điểm dữ liệu, budget và
blockers. Sáu route: `tasks`, `progress`, `git`, `sessions`, `usage`, `conflicts`.
Dashboard vận hành gọn, có bảng lọc và panel chi tiết, bàn phím và responsive.
Mỗi màn hình có loading/empty/error/partial/stale và quyền thao tác rõ ràng.

| Tab | Tiêu chí bàn giao |
|---|---|
| Giao việc | Tạo/sửa backlog, criteria, dependency, priority, assign/retry/cancel; command chưa xong không hiện thành công |
| Tiến độ | Pipeline, blocker, timeline, CI/review và delivery evidence; progress dựa trên task accepted với mẫu số rõ |
| Git tree | DAG, branches, PRs, ahead/behind, diff, worktree được biết và độ mới dữ liệu |
| Sessions | Slot/generation/turn, active/idle/unknown/stopped, timeline, lỗi, log đã che bí mật, điều khiển đúng capability |
| Token burn | Tổng, rate, input/output/cache, budget, coverage; drill-down project/run/worker/model/task khi đủ attribution |
| Conflicts | Phân loại, files/SHAs, owner, trạng thái, evidence và recheck; không coi overlap là merge conflict |

Demo mode dùng database/fixtures riêng và nhãn cố định. Live mode không fallback
sang số liệu mẫu. Mọi tab dùng cùng scope/filter, dữ liệu được phép có freshness
khác nhau nhưng phải công bố timestamp nguồn.

## 5. Milestones và đường găng

| Mốc | Tickets | Kết quả có thể trình diễn | Điều kiện qua mốc |
|---|---|---|---|
| M0: nền quản trị | F01–F06 | Đăng nhập, tạo/chọn project, shell sáu tab | Persistence, migrations và project authorization có test |
| M1: giao việc và run | F07–F12 | Tạo task/dependency; prepare run và kiểm soát lifecycle | Concurrent claim/command retry không làm phát sinh assignment sai |
| M2: agent thực thi | F13–F18 | Giao một attempt; xem session thật và trạng thái lệnh | Restart/reconnect không tạo lượt dispatch/session giả |
| M3: bàn giao đạt chuẩn | F19–F24 | Task → PR → CI/review → done, theo dõi ở Progress | E2E worker thật và negative paths có evidence |
| M4: Git và conflict | F25–F30 | Git tree, conflict queue, integration có kiểm soát | Conflict/recheck theo SHAs; merge đúng policy và branch mới nhất |
| M5: token và ngân sách | F31–F36 | Token burn, attribution, budget control, money estimate tùy chọn | Replay không nhân usage; overshoot semantics được test và công bố |
| M6: vận hành nhóm | F37–F42 | Multi-project capacity, recovery, backup, đóng gói release | Restore/restart/isolation và compatibility matrix đạt mục tiêu |

MVP vận hành giới hạn = M0–M5: đủ sáu tab, một host, capacity giới hạn, có operator
giám sát. M6 là gate để vận hành nhóm thường xuyên. Có thể demo sau từng mốc;
không công bố factory hoàn chỉnh ở mốc chỉ có UI hoặc agent chưa qua nghiệm thu.

```mermaid
flowchart TD
    M0[M0: identity + project] --> M1[M1: task + run]
    M1 --> M2[M2: dispatch + session]
    M2 --> M3[M3: delivery + progress]
    M3 --> M4[M4: Git + conflict + integration]
    M2 --> M5[M5: usage + budget]
    M4 --> M6[M6: recovery + scale + release]
    M5 --> M6
```

M5 được làm sau M4 trong thứ tự mặc định; chỉ tách nhánh công việc sau khi chốt
event/correlation contracts và giữ migrations tuần tự. Backlog ghi dependency
chính xác. Không gộp nhiều ticket thành một lần thay đổi lớn. Ưu tiên chạy và
review mỗi 2–3 ticket, không chờ hết milestone mới kiểm chứng.

## 6. Cấu trúc đã triển khai

```text
factory/
  src/agensh_factory/  # API, nghiệp vụ, worker, adapters, Alembic
  web/                 # React, TypeScript, Playwright
  tests/               # pytest, tích hợp, hiệu năng, live smoke
  deploy/              # Compose, Dockerfile, CLI vận hành
tasks/software_factory/
  assignment.py        # Prompt và định danh assignment
  skill_pack.py        # Policy khi chạy Factory
  compose_profile.py   # Cấu hình Gitea theo run
skills/library/revision_gate.py
```

Chia module theo chức năng trong một gói Python để API và worker dùng chung
hợp đồng giao dịch. Cấu hình nghiêm ngặt dành cho Factory được bật riêng.
Đo regression benchmark bằng render diff và kiểm tra skill pack.

## 7. Kiểm chứng và tiêu chuẩn hoàn tất

Chạy từ root theo [hướng dẫn kiểm tra](../factory/README.md#kiểm-tra).

- `make -C factory setup check test` cài dependency từ lock, lint, kiểm tra
  định dạng và chạy pytest. Giới hạn collection trong `factory/tests`.
- `make -C factory e2e` kiểm tra kiểu, build và mở trình duyệt trên deployment tạm.
- `make -C factory acceptance` cần MySQL thử nghiệm, Docker, image Gitea,
  Python CI và Chromium. Bao gồm SQLite, MySQL và browser. Không gọi model.
- `make -C factory compose-smoke` thử toàn cụm trên máy riêng. Cần quyền
  chạy hai daemon Docker đặc quyền.
- `make -C factory live` chạy các ca Codex qua API. Dùng thêm
  `make -C factory live-browser` để giao việc và duyệt PR bằng hai tài khoản
  trên Chromium. Cả hai lệnh cần Codex đã đăng nhập và dùng quota thật.

Kiểm tra bốn skill pack, mini-router, tương thích Python và shell, render
diff khi thay profile, prompt hoặc Compose. Kiểm tra quyền và concurrency
trên hai DB. Dùng fault injection để kiểm tra các lỗi khó tạo theo yêu cầu.
Đối chiếu riêng các lượt gọi model thật. UI được kiểm tra bằng bàn phím,
axe và bốn độ rộng 320, 768, 1024, 1440px.

Kịch bản nghiệm thu toàn sản phẩm:

1. Project A và B tồn tại; người chỉ có quyền A không đọc/điều khiển B.
2. Tạo task có dependency và criteria; hai dispatch đồng thời chỉ cấp một owner
   hợp lệ; không giao task còn dependency chưa đạt.
3. Agent thật tạo PR cho task; dashboard liên kết session/branch/check/review.
4. Push mới sau review làm approval/check cũ mất hiệu lực theo policy; lỗi CI,
   unknown CI và thiếu criteria không thể biến task thành done.
5. Hai branch gây conflict được phát hiện; sửa rồi recheck mới được tích hợp;
   checkout operator/worker không bị phép kiểm tra thay đổi.
6. Usage replay/restart không nhân đôi; cache không cộng hai lần, request thiếu
   số liệu được hiển thị; budget stop có trạng thái cuối đã đối soát.
7. Kill runner/API/collector tại các điểm lỗi rồi khôi phục: task/commands/audit
   còn, không tự tạo attempt trùng; backup restore không làm mất mapping run.
8. Hủy run không xóa việc/nhánh chưa bàn giao; lưu archive/evidence theo retention.

## 8. Rủi ro và cách xử lý

| Rủi ro | Cách xử lý trong plan |
|---|---|
| Prompt tự tổ chức nhận việc ngoài assignment | Factory-mode skill và enforcement ở nhận lệnh/nhận kết quả; board claim không cấp quyền |
| Crash giữa DB và gửi ACP | Outbox + receipts + fencing + reconciliation; trạng thái unknown thay vì retry mù |
| Policy sửa làm benchmark đổi behavior | Tách cấu hình factory, kiểm tra cả hai mode và render diff |
| Gitea review API/stale semantics khác giả định | Contract tests với deployment thực tế trước bật auto-accept |
| Native harness restart khác nhau | Capability matrix, fake protocol tests và live smoke từng harness |
| Docker/Linux/image/credential chưa sẵn | Preflight có lỗi actionable; tiếp tục fake-stack tests; chỉ ghi live pass khi chạy thật |
| Event thiếu/replay và cost attribution nhầm | Cursor transaction, source identity, coverage và unattributed bucket |
| Budget vượt do in-flight/provider thiếu bound | Soft/strict capability rõ; concurrency cap/reservation và test failure paths |
| CI của dự án có quyền quá rộng | CI daemon riêng, API không có socket; không hứa isolation multi-tenant đối nghịch |
| Scale collectors và Git checks | Poll có giới hạn/jitter, incremental fetch, queues và load test có cấu hình máy |

## 9. Phạm vi bản 0.3

Sáu tab dùng API và dữ liệu thật. Nền vận hành là một host, một dịch vụ
worker nhiều slot, project có phân quyền. Runtime gồm baseline, Codex qua
Agensh ACP và Codex trực tiếp. Điều phối dùng hàng đợi bền vững trong DB
và biên nhận của worker. Bản này không tự dựng cụm Mattermost, board và
mini-router cho từng project. Chế độ PR dùng Gitea riêng với kiểm tra
cô lập và quyết định độc lập. Local dùng mirror riêng và review theo SHA.

Các điểm cần xem trước khi triển khai là quyền của Docker-in-Docker, giới
hạn của môi trường CI offline, ngưỡng token mềm và trách nhiệm đồng bộ
nguồn. Đối chiếu từng tình huống ở mục 7 trong
[báo cáo bản 0.3](../docs/factory-release.md) và xem
[runbook](../docs/factory-operations.md) để nâng cấp hoặc phục hồi.

## 10. Giao việc lớn, hỏi đáp và duyệt kế hoạch

Người vận hành chọn Project Run rồi nhập một mục tiêu. Planner đọc bản
checkout cô lập của repo, ghi lại commit và trả về câu hỏi hoặc một đề
xuất gồm các việc có tiêu chí kiểm chứng. Khi chưa đủ thông tin, người
dùng trả lời ngay tại Giao việc. Lượt tiếp theo dùng câu trả lời đã lưu.
Trong khi chờ, worker trả slot cho hàng đợi.

- [x] F43–F44. Lưu mục tiêu và lượt đọc repo. Kiểm tra dữ liệu có cấu trúc
  và chỉ cho phép đề nghị công việc hoặc hỏi. Không nhận lệnh từ đề xuất.
- [x] F45–F46. Cho sửa và duyệt toàn bộ đề xuất một lần. Tạo task theo
  giao dịch, xếp việc độc lập qua bộ điều phối hiện có và chờ nghiệm thu
  trước khi mở phụ thuộc. Task con cũng được hỏi và chờ riêng.
- [ ] F47–F48. Nối giao diện với API, hướng dẫn sử dụng, chạy thử repo
  dùng một lần, kiểm thử hồi quy và xác nhận bản cài trên máy.

Giữ giới hạn theo run, slot, vai trò, ngân sách và quyền dự án. Duyệt
kế hoạch không cấp quyền merge. Tách trạng thái lập kế hoạch và hỏi đáp
khỏi kết quả nghiệm thu code. Phải ngăn hai lệnh đồng thời tạo trùng việc,
tránh phát lại sau khởi động lại và không sửa checkout gốc. Theo dõi
từng bước và bằng chứng tại [backlog](todo.md#f43f48-giao-việc-lớn).
