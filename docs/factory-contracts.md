# Hợp đồng của SWE-Agent-Factory 0.3

Phạm vi là một nhóm dùng các repository tin cậy trên một host. Mỗi
instance dùng một DB điều khiển, một thư mục dữ liệu và một dịch vụ
worker có nhiều slot. Xem [cách chạy](../factory/README.md) và
[hướng dẫn vận hành](factory-operations.md).

## Nguồn dữ liệu

| Đối tượng | Nơi xác nhận | Khi thiếu bằng chứng |
| --- | --- | --- |
| Project, quyền, task, run, lệnh và audit | DB Factory, schema Alembic 0034 | Readiness từ chối sai revision. Lỗi commit trả lỗi cho client |
| Cấu hình agent | Phiên bản chung, phiên bản dự án và bản chụp tại lúc dispatch | Giữ mặc định runtime nếu không có lựa chọn. Không dùng cấu hình để suy ra usage |
| Git và nhánh tích hợp | Bare mirror riêng theo project | Dừng tích hợp khi base hoặc head đổi |
| Checkout của worker | Quan sát theo attempt và thời điểm | Giữ lần quan sát cuối hoặc báo thiếu dữ liệu |
| Lệnh thực thi | Attempt, lease, generation, biên nhận và process group | Cô lập attempt chưa xác nhận tại `unknown` |
| Session và turn | Agensh EventTap hoặc JSONL từ Codex exec | Báo partial hoặc unknown nếu không thể xác nhận |
| Usage | Ledger đã chuẩn hóa theo nguồn | Giữ bản ghi thiếu dữ liệu, tách phần chưa gán |
| CI và review PR | CI Docker local, bằng chứng theo SHA trên Gitea hoặc GitHub | Check bắt buộc phải đạt. Kết quả GitHub tham khảo không cấp quyền nghiệm thu |
| Nghiệm thu | Trạng thái accepted gắn với task, commit và quyết định | Chưa tính hoàn tất khi chỉ có thông báo của agent |

## Quyền và giao thức HTTP

- FastAPI và web dùng cùng origin. Đăng nhập cấp cookie HttpOnly có chữ ký
  và phiên có thể thu hồi. Gửi `X-Factory-Request: 1` với request thay đổi
  dữ liệu. Tài khoản khởi tạo trên server quản lý instance. Các tài khoản
  khác cần membership cho từng project. API kiểm tra quyền ở từng route.
- Viewer đọc phạm vi đã cấp. Operator thêm quyền tạo task, chạy và dừng
  công việc. Owner quản lý thành viên, hạn mức, review và nội dung bằng
  chứng. Các route mới mặc định yêu cầu quyền owner. Xem
  [permissions.py](../factory/src/agensh_factory/permissions.py).
- Danh tính đến từ phiên đã xác thực. Trình duyệt không nhận thông tin
  xác thực của Git, Docker hay model. Không đưa bí mật vào tiêu chí, lệnh
  kiểm thử, patch hoặc nội dung task. Bộ lọc trích đoạn chỉ giảm nguy cơ
  hiển thị dữ liệu nhạy cảm.
- Mọi mutation dùng schema đầu vào, các thao tác có version kiểm tra lại
  revision. Sau khi mất kết nối, tra cứu biên nhận hoặc gửi lại cùng
  idempotency key và payload. Xung đột trạng thái trả 409, thiếu quyền
  trả 403. Client không được suy ra kết quả từ lỗi mạng.

## Từ task đến attempt

1. Task có tiêu chí nghiệm thu, độ ưu tiên và dependencies trong cùng
   project. Cấm chu trình. Phụ thuộc cần `accepted_attempt_id`, trừ bước
   cùng kế hoạch tích hợp đã có `staged_attempt_id` qua kiểm chứng.
2. Dispatch kiểm tra version, quyền, runtime, run và budget. Giao dịch
   chuyển task sang `assigned` và lưu attempt `queued`. Attempt là lệnh
   chờ xử lý bền vững. Một idempotency key gắn với task và bộ tham số
   gốc. Tranh chấp quyền nhận task được ghi vào Conflicts.
3. Worker khóa quyền cấp việc, kiểm tra số slot, hạn mức ba cấp và chọn
   hàng đợi theo lượt project, ưu tiên và tuổi của lệnh. Gán generation,
   phiên bản yêu cầu và slot. Một slot chỉ có một attempt. Receiver ghi
   biên nhận trước khi gọi agent. Agensh ACP cần thêm xác nhận cấp quyền
   qua stdin. Board CLAIM không cấp quyền chạy.
   Ngay trước khi gọi agent, worker xác minh thư mục của lượt chạy,
   nhánh `factory/<attempt_id>` và commit khởi đầu. Với lượt sửa hoặc ghép,
   commit này có thể khác nhánh nền. Nếu không xác minh được, worker dừng
   ở bước `checkout` trước khi mở phiên. Khi giao lại, agent dùng nhánh
   của lượt mới dù lịch sử trao đổi còn nhắc đến nhánh cũ.
4. Worker gia hạn lease khi giám sát tiến trình. Mỗi bước bàn giao kiểm
   tra lại quyền của generation. Khi lease hết hoặc worker mất xác nhận,
   attempt chuyển `unknown`, task bị chặn. Giữ slot đến khi đối soát.
   Retry tạo clone, nhánh, attempt và generation mới. Xem
   [quy trình khôi phục](factory-recovery.md).
5. `review` yêu cầu bằng chứng kiểm tra. Khi bị từ chối, attempt giữ lý do
   và task có thể sửa để giao lại. Khi chấp nhận đúng revision, task mới
   chuyển `done`. Progress chỉ tính kết quả nghiệm thu được liên kết.

SQLite dùng WAL và `BEGIN IMMEDIATE` cho các thao tác cần khóa ghi trước
khi đọc. MySQL 8.4 dùng READ COMMITTED và khóa hàng. Supervisor khóa project
trước run. Giao dịch kết thúc prepare cũng cần khóa project trước, vì
ghi sự kiện checkpoint phải kiểm tra khóa ngoại tới project.

## Cấu hình quy trình và phản hồi

Các đường dẫn sau dùng tiền tố `/api/projects/{project_id}`. Alembic
`0026` bổ sung tùy chọn chuẩn bị, trạng thái ghép tạm và liên kết giữa
các lượt. Run cũ giữ `manual`. Downgrade từ chối nếu làm mất dữ liệu mới.

`0027` thêm `Run.auto_recover`, `Attempt.waiting` và `Attempt.recovery`.
Không hạ schema khi đã có run dùng `parallel`, bật tự phục hồi hoặc
còn bản ghi chờ và cấp lại. Nâng cấp API, worker, web và mã tác vụ cùng lúc.

`0028` thêm `Run.renewed_at`. Trường `deadline_at` trên API là thời điểm
gia hạn gần nhất cộng `duration`. Trước khi gia hạn, mốc tính là `started_at`.
Chưa khởi chạy thì cả hai mốc có thể là `null`. Không hạ schema khi đã có gia hạn.

`0029` thêm `Project.github_config`, `Run.github_config`, `Delivery.external`
và `Delivery.next_sync_at`. Các trường đều nullable, không tự bật cho dự
án cũ. Downgrade từ chối làm mất cấu hình, run hoặc bằng chứng GitHub.

Các hợp đồng [M1–M6](factory-implementation.md#sáu-mốc-bàn-giao-m1m6)
dùng cùng tài khoản, phân quyền dự án và tiền tố `/api/projects/{id}`.
Các bản nâng cấp từ `0030` đến `0034` chặn hạ cấp khi có nguy cơ mất
chính sách hoặc bằng chứng thuộc bản đó.

| Schema | Dữ liệu và thao tác |
| --- | --- |
| `0030` | [Affected CI](factory-affected-ci.md) lưu lựa chọn theo dự án, bản chụp trên run và kết quả sớm trên attempt. Chỉ `checks` tạo bằng chứng nghiệm thu |
| `0031` | [Checkpoint](factory-checkpoints.md#api-và-bằng-chứng) lưu commit và tiến độ với generation. `POST /attempts/{attempt}/resume-checkpoint` trả cùng lượt mới khi phát lại hợp lệ |
| `0032` | [Định tuyến](factory-routing.md#api-và-kiểm-tra) dùng `quota_pools`, `quota_claims`, `Run.quota_pool_id` và `Attempt.routing`. Xem đề xuất chưa tạo lệnh hay giữ chỗ |
| `0033` | [Nghiệm thu sản phẩm](factory-product-acceptance.md#bằng-chứng-và-api) chụp cờ chính sách khi tạo run. `product_reviews` giữ từng phiên bản theo attempt. `accept` đối chiếu `product_version` khi bật |
| `0034` | [Bài học](factory-learning.md#api-chủ-dự-án) lưu đề xuất và trạng thái tại `lessons`. `lesson_uses` liên kết lần cấp tới attempt và phiên bản nguồn |
| Không thêm bảng | [Gói bàn giao](factory-artifacts.md#api-cho-chủ-dự-án) dựng từ Git và bằng chứng đã lưu. Xem theo hai SHA, tải theo SHA-256. Mỗi lần cấp gói có audit |

| Yêu cầu | Hành vi |
| --- | --- |
| `PUT /github` | Chỉ admin. Gửi `previous` và `config` gồm `repo`, `remote` (mặc định `origin`), `draft_pr` (mặc định true), `required_checks` (mặc định rỗng). Dùng null cho cấu hình chưa có hoặc cần tắt. Cấu hình cũ sai trả 409 |
| `GET /attempts/{id}/github/commits?head_sha=...` | Owner xem tối đa 256 commit đi ra từ base, gồm SHA, cha, thời gian và tiêu đề đã lọc. Chỉ đọc mirror của đúng dự án và revision |
| `POST /attempts/{id}/github/sync` | Owner gửi `head_sha`. Trả 202 và gộp yêu cầu làm mới theo delivery. Trạng thái `pending` hoặc `deferred` kèm `retry_at` (giây Unix) khi GitHub giới hạn lượt gọi. Không phát lệnh merge |
| `POST /attempts/{id}/reject` | Với PR GitHub đã merge nhưng chưa nghiệm thu, owner gửi `head_sha`, `merged_sha` và `reason` để kết thúc lượt. Chặn khi sai SHA, đang áp dụng hoặc yêu cầu giao sửa. Không cập nhật mirror |
| `GET /workspace` | Trả `timeout`, `duration`, `samples` của dự án và gợi ý từ lockfile cho owner. Không chạy lệnh |
| `PUT /checks` | Owner gửi `checks` và tùy chọn `setup` dạng mảng argv, `affected_ci`, `require_product_acceptance`. Bỏ trường tùy chọn để giữ nguyên, gửi `setup: []` để xóa lệnh chuẩn bị. Truyền `checks_revision` đã đọc vào `previous_revision` để nhận 409 nếu cấu hình đã đổi. Run chụp chính sách khi tạo |
| `POST /runs` | Chọn `workflow` lúc tạo. API mặc định `manual` và `auto_recover: false`. Có thể bỏ hoặc gửi null cho `timeout` và `duration` để tự tính. Run chỉ chạy checks dùng `manual` |
| `POST /runs/{run_id}/commands` | Với `action=renew`, gửi `version` và `idempotency_key`. Chỉ owner được gia hạn run local đã dừng vì `deadline`. Phải còn ngân sách, giữ chính sách nghiệm thu và không còn lượt chờ đối soát. Theo dõi lệnh tới khi worker xác nhận |
| `GET /readiness` | So Git và đánh giá bộ lệnh hiện có. Có thể lọc `run_id`, `task_id` hoặc `attempt_id`. Nếu có attempt thì đối chiếu cùng task, run và dự án, dùng phạm vi diff khi đọc được. Không liên hệ remote hay khởi chạy lệnh |
| `POST /readiness/preview` | Xem trước theo `goal`, tùy chọn `run_id`. Chỉ owner được gửi mảng `checks` dự kiến và không kèm `run_id`. Không ghi cấu hình hoặc trả lại argv |
| `GET /autonomy` | Tối đa 200 mục tiêu gần nhất. Tham số `limit` từ 1 đến 200 và `run_id` tùy chọn. Trả `summary`, `goals` và `truncated`. Không tính sync và task chỉ chạy lệnh |
| `GET /goal-estimate` | Cần `run_id` dùng agent. Tùy chọn `plan_id` của run và `steps` từ 1 đến 21. Trả trung vị, P90 khi đủ mẫu, số đã dùng và dự báo. Giá trị chưa biết là null. Không đặt trước token |
| `POST /tasks/{id}/dispatch` | Ngoài run, Codex hỗ trợ `independent_qa: true`. Mặc định API là false. Trong run dùng quy trình cố định |
| `GET /attempts/{id}/question` | Operator hoặc owner đọc câu hỏi của task đơn khi còn hiệu lực. Chuông chung `GET /api/pending-plan-questions` ghi `kind=clarify` cho các task này |
| `POST /attempts/{id}/question` | Gửi `attempt_id` cùng `answer`. Lặp cùng người và nội dung trả thành công, không tạo thêm lượt. Đóng bằng `POST /attempts/{id}/cancel` |
| `POST /attempts/{id}/reject` | Owner gửi `head_sha` và `reason` từ 5 đến 2000 ký tự. Khi `can_revise` cho phép, thêm `revision: true` để tạo lượt nối tiếp trong cùng giao dịch và trả về lượt đó |
| `POST /attempts/{id}/retry` | Gửi `version` từ `command.retry_version` cùng `idempotency_key`. Với agent vừa bị từ chối, mặc định giữ commit và phản hồi. Nếu đã chỉnh sửa task sau khi từ chối thì phải dùng `fresh: true`. Khi `retry_stage` là `qa` hoặc `qa_fix`, thao tác mặc định chạy Tester hoặc sửa theo phản hồi Tester trên đúng commit đã lưu. Chọn `fresh: true` để bắt đầu lại |

Hai API readiness trả `check_paths`, mỗi mục gồm `position` tính từ 1 và
ba số đếm `present`, `missing`, `unverified`. Chỉ lệnh có ít nhất một đích
tương đối tĩnh nhận diện được mới có mục. Đích mơ hồ trong lệnh đó có
thể được tính vào `unverified`. Không trả tên tệp hoặc tham số lệnh.
Khi xem trước hoặc xem cấu hình, Factory đọc cây Git tại SHA quan sát
được của mirror. Với `attempt_id`, chỉ dùng lệnh có bằng chứng cùng
`head_sha`, giữ vị trí gốc và không thay bằng bộ lệnh hiện hành.

Việc đọc cây không chạy lệnh nghiệm thu, không fetch và không đi theo
liên kết tượng trưng. Giới hạn chung là 2 giây, 32 tiến trình Git và
1 MiB metadata. Phần vượt giới hạn được tính vào `unverified`.
`checks.warnings` có thể chứa `pytest_selection_gap` nếu các lệnh pytest
nhận diện được đều có đích cụ thể và một tệp `test_*.py` hoặc `*_test.py`
trong phạm vi công việc nằm ngoài tất cả các đích này. Cảnh báo chỉ hỗ trợ
rà soát. Bước chuẩn bị có thể tạo tệp và quy tắc thu thập test có thể khác.

Lệnh cấp lượt kiểm tra lại quyền operator, model bị khóa, giới hạn và
biên nhận. `attempts.flow.kind` mang giá trị `revision`, `qa`, `qa_fix`
hoặc `stage`. API công khai liên kết lượt gốc và SHA, loại bỏ phản hồi
nội bộ. `tested` là kết quả đã qua lệnh kiểm tra và chờ xác minh độc lập.
Tester chỉ đọc trong phiên khác, phải có hoạt động kiểm tra và trả đối tượng
gồm `verdict` (`pass`, `fail` hoặc `needs_checks`), `summary` và 1–6 dòng `evidence`, hoặc
một `question`. Lỗi định dạng báo cáo hoặc đề xuất được thử lại một lần.
Kết luận đạt vẫn cần CI đúng SHA và quyền duyệt.

Với `GET /tasks/page?with_delivery=true`, `delivery.retry_stage` dùng cùng
quy tắc phiên bản như chi tiết lượt. Việc hủy trước khi worker nhận chỉ
tăng phiên bản hai lần. Hủy sau khi đã nhận tăng ba lần, kể cả khi chưa
mở phiên model. Khi đối soát hoặc đóng câu hỏi của Tester, Factory lưu
phiên bản ngay sau khi đổi trạng thái. Với bản ghi cũ thiếu phiên bản này,
Factory chỉ tính thêm một lần đổi trạng thái khi nhật ký của đúng dự án
và lượt chạy có sự kiện `attempt.recovered` hoặc `task.question_closed`
tương ứng. Trường `delivery.tester_handoff_sha` cho biết commit cần
kiểm tra tiếp. Nếu `delivery.retry_requires_fresh` là `true`, chỉ giao
lại từ nhánh gốc. Cần có `command.retry_version` hợp lệ trước khi gọi
`/retry`. Nếu yêu cầu đã đổi sau khi Tester gián đoạn, người giao phải
chọn `fresh: true` để làm lại. Khi đổi run cho task đang chờ Tester,
hãy dùng `verified`, `integrated` hoặc `parallel` để giữ kiểm tra độc lập.

`POST /tasks/{id}/dispatch` và `POST /plans` nhận `expected_base_sha`
của mirror đã xem trước. Nếu sai, API từ chối. Worker đối chiếu lần nữa
trước khi chuẩn bị checkout. Cảnh báo về bản ghi upstream có thể dựa trên
dữ liệu cũ. Thời điểm ref đổi không phải thời điểm fetch.

## Kế hoạch trong một Project Run

Các đường dẫn dưới đây có tiền tố `/api/projects/{project_id}/plans`.
Xem [thao tác trên UI](factory-plans.md) và
[kiểu dữ liệu](../factory/src/agensh_factory/plan_protocol.py).

| Thao tác | Ràng buộc và kết quả |
| --- | --- |
| `POST` tại tiền tố | Operator hoặc owner gửi `run_id`, `goal` và `idempotency_key`. Lặp cùng người, khóa và nội dung trả cùng kế hoạch. Chỉ tạo bước 0 với quyền đọc |
| `GET` tại tiền tố hoặc `GET /{id}` | Danh sách tối đa 100 kế hoạch, có thể lọc bằng `run_id`. Trả `delivery` và `run_state`, ưu tiên kế hoạch đang hoạt động và bản ghép nội bộ còn chờ duyệt, kể cả khi run đã dừng. Chi tiết có trạng thái run, các bước, ID attempt mới nhất và số liệu token của toàn bộ lượt thuộc kế hoạch. Viewer không thấy hội thoại hoặc các bước chưa duyệt |
| `POST /{id}/answers` | Operator hoặc owner gửi `attempt_id` đang hỏi và `answer`. Chấp nhận một câu trả lời, xếp một lượt mới trên cùng run. Lặp cùng lời đáp và người gửi không tạo thêm lượt |
| `POST /{id}/approve` | Gửi `proposal_id`, `summary`, `steps` đã xem lại. Chỉ nhận đúng đề xuất đang chờ, kiểm tra tất cả vai trò và phụ thuộc, tạo task và giao bước đủ điều kiện trong một giao dịch. Duyệt lặp cùng nội dung và người duyệt trả cùng kết quả |
| `POST /{id}/discard` | Gửi `proposal_id` của đề xuất chưa duyệt. Không tạo task con |
| `POST /{id}/resume` | Người có quyền giao việc tiếp quản kế hoạch bị chặn. Giữ nguyên người duyệt ban đầu |
| `POST /{id}/recheck` | Owner gửi `attempt_id`, `base_sha`, `head_sha` của lần bàn giao local đã cũ. Thêm `verify: true` để xác nhận Tester ở `verified` hoặc `adaptive`. Ghép trên bản sao, chạy lại checks và duyệt SHA mới. Không dùng với `integrated` |

`work_plans` đi qua `planning → review → running → completed` hoặc
`review → discarded`. `tasks.plan_step` bắt đầu từ 0, duy nhất trong
kế hoạch. Step 0 và lượt kết thúc bằng `question` hay `planned` không
đóng góp vào số việc đã nghiệm thu. Worker nhận JSON từ thông điệp cuối
của agent. Chỉ chấp nhận một câu hỏi hoặc 1–20 bước có tiêu chí,
tên riêng và `depends_on` gồm số thứ tự bắt đầu từ 1 của bước trước.
Cấu hình model, quyền, lệnh chạy và phê duyệt không thuộc giao thức này.

Với `integrated`, mỗi bước được cấp theo thứ tự. Sau CI và Tester,
bước trung gian giữ trạng thái `staged`, nhánh riêng và liên kết
`staged_attempt_id`. Worker dùng đúng commit của bước trước. Khi duyệt
bước cuối, Factory kiểm tra lại đề xuất, phụ thuộc, SHA, quan hệ tổ tiên,
bằng chứng, người duyệt và nhánh gốc. Sau khi tích hợp mới chuyển tất cả
các bước sang `done` với `integration_id` chung. Với Gitea và GitHub, chỉ PR cuối
qua cổng duyệt độc lập. Các lượt đã ghép vào PR có biên nhận `included`.

Với `parallel`, các bước chỉ chờ phụ thuộc đã khai báo. Mỗi nhánh phải
được Tester xác nhận trước khi tham gia bước sau. Khi có nhiều bước cuối
độc lập, gửi `combine_leaves: true` trong yêu cầu duyệt. Factory tự thêm
một bước tích hợp sau danh sách đã duyệt. Thiếu xác nhận hoặc xác nhận
khi không cần tích hợp đều bị từ chối. Mỗi đầu vào có mã nguồn, nhánh
và SHA ghim trong `flow` của bước kế tiếp. Cổng duyệt cuối và nguyên tắc
ghi nhận nghiệm thu giống `integrated`.

Với delivery `local` trong `integrated` hoặc `parallel`, nếu bước cuối là
`tester` hoặc `reviewer` chỉ đọc và có đầu vào trực tiếp do `developer` có
quyền ghi phụ trách, người duyệt có thể gửi `repair_integration: true`
trong `approve`. Mặc định của API là `false`. UI hiển thị lựa chọn đã bật
cho đề xuất đủ điều kiện. Chi tiết đề xuất liệt kê các vai trò chỉ đọc phù
hợp trong `repair_readers`. Cờ này nằm ngoài `steps` và Planner không được
tự đặt. Giá trị sau khi duyệt nằm trong `repair_integration` của kế hoạch.

Khi Tester độc lập báo lỗi, Factory mở một lượt sửa mới từ đúng SHA bản
ghép. `flow.finding_id` trỏ đến báo cáo đầu tiên và `flow.writer_id` trỏ
đến lượt Developer đã qua kiểm thử ở đầu vào. Quyền và cấu hình của
Developer phải còn khớp. Tester giữ quyền đọc. Nếu chưa cho phép, mục
đang hỏi có `can_route_repair: true`. Người dùng có thể xác nhận một lần
bằng `repair_integration: true` trong `answers` cùng câu trả lời cho
`attempt_id` đó. Câu trả lời dạng văn bản không cấp quyền. Gửi lại cùng
yêu cầu không tạo thêm lượt. Lượt sửa giữ giới hạn chung hai lần, cần
một Tester độc lập mới xác nhận và vẫn chờ chủ dự án duyệt bản ghép cuối.

Khi chưa đủ bằng chứng, Tester có thể trả `verdict: "needs_checks"` kèm
`summary` và `evidence`. Với mirror nội bộ, nếu chưa thử lại, Runner chạy
lại bộ lệnh hiện tại trên cùng SHA rồi chuyển kết quả đạt sang một lượt
Tester chỉ đọc (`flow.evidence_retry_id`). Không nhận lệnh do agent đề xuất.
Lỗi định dạng và yêu cầu thêm bằng chứng dùng chung một lượt thử lại.
Yêu cầu còn thiếu bằng chứng hoặc đang dùng PR sẽ chuyển sang câu hỏi.
Chỉ `pass` cùng bằng chứng kiểm thử hợp lệ mới được chuyển sang duyệt.

Khi `can_reverify` là `true` trên câu hỏi task đơn hoặc bước kế hoạch,
operator có thể gửi `reverify: true` cùng `answer` và `attempt_id` cho
`/question` hoặc `/answers`. Tùy chọn này loại trừ `repair_integration: true`,
giữ nguyên bộ đếm sửa và tạo một phiên Tester chỉ đọc (`flow.recheck_id`).
Nếu còn lỗi, hệ thống chờ chỉ dẫn mới. Đổi lựa chọn khi gửi lại cùng câu
trả lời đã xử lý bị từ chối.

Với `verified`, `adaptive` hoặc `manual`, worker tự giao các bước backlog
sau khi kiểm tra quyền và từng liên kết nghiệm thu đúng task, project và
run. Hai chế độ đầu thêm Tester cho từng bản giao. `adaptive` có ngoại lệ
hẹp theo [loại việc và nội dung thay đổi](factory-plans.md). Lượt triển khai trượt kiểm thử có
thể vào luồng tự sửa bên dưới. Từ chối, hủy và câu hỏi cần người dùng xử
lý. Với recheck thất bại, lệnh retry phải có `use_agent: true` để xác nhận gọi lại model.
Downgrade từ `0024` bị từ chối khi còn kế hoạch trong DB.

## Tự sửa sau khi trượt kiểm thử

- Giao dịch kết thúc lưu kiểm thử theo SHA, nhả slot và cấp tối đa một
  lượt kế tiếp qua hàng đợi. Attempt tiếp theo giữ `repair.previous_id`,
  `repair.source_id`, base, head, số lượt và dấu tiếp tục theo chỉ dẫn.
  Tester báo lỗi tạo lượt `qa_fix` trên bản đã qua kiểm tra. Hai loại
  cùng dùng tối đa hai lượt tự sửa. Khi cần, agent hỏi qua kênh hiện có.
- Luồng `GET /api/pending-plan-questions` thêm `kind=repair` cho câu
  hỏi của Factory. Operator và owner đọc chi tiết qua `GET
  /api/projects/{project_id}/attempts/{attempt_id}/repair-question`. Dùng
  `POST` cùng địa chỉ với `attempt_id` và `answer` để cấp lượt tiếp tục.
  Với bước trong kế hoạch, endpoint trả lời cũ cũng hỗ trợ câu hỏi này.
- Hàng đợi kiểm tra quyền cấp việc, trạng thái run, ngân sách và slot.
  Worker kiểm tra lại ref đã ghim và bộ lệnh trước khi chạy agent. Bản
  trượt Gitea cần base đạt và PR đã được đóng xác nhận. Bản trượt GitHub
  phải ở lại trong mirror, chưa mở PR. Mọi bản đạt vẫn cần review theo SHA.
- Khóa model toàn Factory áp dụng khi xếp hàng tự sửa, khi trả lời và
  khi worker cấp lượt. Nếu khóa model đã ghim, Factory giữ bằng chứng
  bản trượt và giữ câu hỏi chưa trả lời nếu có. Lượt sửa đã xếp hàng mà
  chưa gọi model sẽ bị hủy khi worker kiểm tra khóa.
- Worker lưu trích đoạn đã lọc và giới hạn độ dài cho từng lệnh. Owner
  có thể đọc bản log đã lọc trong giới hạn 1 MiB khi tệp khớp với đoạn
  đã ghi nhận. Trong lúc lệnh chạy, worker cập nhật bản lọc theo các dòng
  hoàn chỉnh và giữ ảnh chụp cuối khi tiến trình worker dừng đột ngột.
  Chuông và audit giữ định danh cùng trạng thái. Các bản khôi phục giữ
  lịch sử và yêu cầu đối soát trước khi giao lại.

## Hồ sơ và định tuyến

Quản trị viên ghi cấu hình chung, owner ghi cấu hình dự án. Mỗi thay đổi
có version, actor và thời gian. [Agents & Models](factory-agents.md) mô tả
thứ tự ưu tiên, API và quyền. Run `auto` giữ nguyên chế độ chọn theo vai trò,
còn attempt lưu runtime đã chọn, phiên bản cấu hình, model, reasoning và
giới hạn. Giao lại với cùng idempotency key vẫn trả kết quả ban đầu.
Retry tạo một lệnh mới. Lượt chỉ kiểm tra và đồng bộ không lấy hồ sơ.

## Run, session và worker

Với `auto_recover`, `waiting.reason` có thể là `provider_check`,
`harness_unavailable`, `model_unavailable` hoặc `quota_exhausted`.
Lệnh vẫn `queued`, chưa chiếm slot. `reset_at` chỉ là gợi ý. Sau sự cố
trước khi nhận lệnh, `recovery` của lệnh mới ghi `origin_id`,
`previous_id`, `round` và `reason`. Dùng khóa cũ vẫn truy ra lệnh gốc.
Xem [giới hạn tự phục hồi](factory-recovery.md).

Run giữ cấu hình lúc tạo, gồm runtime, model, số slot, thời gian chờ,
lệnh kiểm tra, thời hạn và kiểu bàn giao.
`preflight/start/pause/resume/stop` có lệnh và trạng thái riêng.
Runner xác nhận trạng thái sau khi hoàn tất các bước cần thiết. Thời hạn
tính cả lúc pause. Pause ngừng cấp việc và áp dụng grace period. Stop hủy
việc chờ và yêu cầu dừng nhóm tiến trình. Khi còn publication chưa rõ
kết quả, cần đối soát trước khi xác nhận dừng.

Chủ dự án dùng `PUT /api/projects/{id}/runs/{run_id}/budget` khi cả trạng thái
hiện tại và trạng thái yêu cầu đều là `paused`, run đang có hạn mức hữu hạn.
Gửi `version` hiện tại, `reason` một dòng dài 5–500 ký tự và `token_limit`
cao hơn, đủ cho lượt tiếp theo. Để bỏ trần, gửi đồng thời `token_limit: 0`
và `remove_limit: true`. Số 0 đơn lẻ bị từ chối. Cập nhật tăng version,
ghi `run.budget_increased` hoặc `run.budget_limit_removed` kèm người duyệt,
lý do, mức cũ và mức mới. Run vẫn tạm dừng. Lệnh `resume` kiểm tra lại các
hạn mức còn hiệu lực và thời hạn. Lượt đã bị hủy cần một lần giao việc mới.

`attempt_id`, generation và ID phiên native là ba định danh riêng.
Một attempt chạy checks hoặc sync có thể dùng slot mà không mở phiên
model. Reconnect cùng ID không làm tăng số thread. ID phiên đã ghi nhận
được đếm riêng trong từng phạm vi và so sánh theo byte. Mỗi generation
Codex, Antigravity hoặc ACP thiếu ID được báo riêng, kể cả dữ liệu cũ chưa có biên
nhận. Lượt chưa cấp generation, checks và sync không được cộng vào số
này. Số phiên đang mở trả về null khi mất heartbeat hoặc thiếu dữ liệu
cần thiết để xác nhận phiên vẫn hoạt động.

Agensh ACP ghi sự kiện có sequence và thời gian nguồn. Codex trực tiếp
chạy một prompt tạm thời, dùng thời gian worker đọc sự kiện và tổng
usage cuối lượt. Antigravity tạo một phiên `agy --no-server` cho mỗi
attempt. Worker xác thực model và workspace khi khởi tạo, kiểm tra
`conversation_id` trên từng sự kiện và chỉ công nhận một kết quả thành
công khi CLI thoát với mã 0. Các bước có usage được ghi theo ID attempt
và chỉ số bước. Kết quả lũy kế chỉ bổ sung phần chênh lệch chưa ghi.
Dữ liệu hiển thị trên web loại bỏ nội dung lệnh của
tool và transcript. Không suy đoán model từ cấu hình nếu CLI không
trả tên model. Xem [kiểm chứng Codex](factory-smoke.md).

## Hoạt động của agent

Các yêu cầu dưới đây chỉ đọc, yêu cầu quyền owner của dự án và dùng cùng
đường dẫn gốc `/api/projects/{project_id}/tasks/{task_id}/logs/{attempt_id}/activity`.

- `GET` tại đường dẫn gốc trả các cập nhật công khai mới nhất trước, trạng thái
  dữ liệu và phần cuối lệnh kiểm thử hiện thời khi đọc được. Chỉ ghi thông báo
  công khai đã hoàn tất, kế hoạch, thông tin sửa file và kết quả lệnh.
  Dấu `[PLAN]` trong cập nhật là các bước đề xuất. `[DECISION]` là
  giải thích công khai. Trạng thái bước từ công cụ lập kế hoạch do agent cung cấp.
  API không đọc transcript, suy nghĩ riêng hoặc lệnh shell đầy đủ.
- `GET …/changes` liệt kê tối đa 250 file, bỏ qua đường dẫn nhạy cảm.
  `live` chỉ dùng clone có lease còn hiệu lực, đối chiếu với SHA gốc.
  Bao gồm file chưa được Git theo dõi nếu chưa bị ignore. Di chuyển file
  có thể hiện thành một file xóa và một file thêm. Khi có đủ SHA, `revision`
  lấy cả hai phiên bản từ mirror. `unavailable` nghĩa là chưa thể so sánh.
- `GET …/changes/{file_id}` chỉ nhận mã từ danh sách cùng lượt. API xác minh
  danh sách lại khi mở file. Không đọc qua liên kết trong clone. Giới hạn
  1 MiB mỗi bản văn và 150.000 byte mỗi bản so sánh, lọc nội dung trước khi
  tính diff. Thống kê của phần xem trước chỉ đếm các dòng hiển thị.

Đầu ra từ một số lệnh kiểm tra thông dụng được lọc trước khi giới hạn 3.000
ký tự cuối. Với kiểm thử đang chạy, chỉ đọc dòng hoàn chỉnh và hiển thị tối đa
4.000 ký tự cuối. Bộ lọc không nhận biết mọi dạng bí mật. Chỉ chạy repo tin cậy.
Mỗi lượt mới lưu tối đa 64 cập nhật trong `activity.json` riêng của worker, ưu tiên
kế hoạch mới nhất. Dữ liệu này gắn với dự án, task, run, attempt, generation và
phiên native. File thuộc chính sách dọn log và không có trong backup DB/mirror.
Không dựng lại hoạt động từ transcript khi file thiếu, hỏng hoặc đã bị dọn.
Sự kiện vận hành, bằng chứng kiểm thử và số đo token có nguồn riêng.

## Git và tích hợp

Trong `/api/projects/{project_id}/conflicts`, `GET /summary` có thêm
`merge_attempts`, số lần ghép từ ba đầu vào phát sinh xung đột trong các
kế hoạch đã duyệt. `GET /merges` nhận `cursor` và `limit`. Trường
`step_status` phản ánh trạng thái hiện tại, còn `inputs` lưu các commit
đã dùng lúc ghép. Số này nằm riêng với hàng đợi so từng cặp nhánh vì
bản ghép trung gian chỉ tồn tại trong clone tạm. Tiền tố `parallel:` của
khóa lệnh xung đột dành cho Factory.

- Mỗi attempt dùng clone tách biệt. Đọc DAG, refs và diff theo SHA trong
  mirror. Merge check chạy ngoài request, dùng Git object directory tạm.
  Chạm cùng file và merge conflict là hai trạng thái riêng. Recheck chỉ
  giải quyết xung đột khi xác nhận đúng lịch sử và revision đã sửa.
- Đồng bộ nguồn ghim cả source SHA lẫn base. Nếu cần merge, tạo kết quả
  trong clone của attempt rồi chạy lại kiểm tra. Chặn khi nguồn thay đổi.
  Chỉ run GitHub có quyền tạo nhánh trên đích đã ghim.
- Local yêu cầu exit code 0 của từng lệnh, checkout sạch và review đúng
  SHA. Tích hợp bằng cập nhật ref có kiểm tra giá trị cũ. PR mode thêm CI
  cô lập cho base và head, phê duyệt từ owner khác người giao, xác nhận
  thay đổi đường dẫn được bảo vệ. Trên Gitea, `accepting` chỉ biểu thị đã nhận lệnh.
- Với `delivery="github"`, `POST /attempts/{id}/accept` ghi quyết định
  độc lập và trả 202. Attempt tiếp tục ở `review` đến khi worker xác
  nhận merge và toàn bộ điều kiện. `external.state` là trạng thái PR,
  `external.checks.state` là kết quả quan sát, `external.checks.gate`
  là điều kiện bổ sung của run. Giá trị `local` dùng riêng CI Docker,
  `success` chỉ rõ mọi check được yêu cầu trên GitHub đều đạt. Cả hai
  vẫn cần review đúng head. Xem [gate và biên nhận](factory-delivery.md).

## Lịch sử, chi phí và lưu trữ

`GET /api/projects/{id}/attempts/page?limit=50&run_id=...&cursor=...`
trả `{items, next_cursor}`, giới hạn 1–100. Cursor có chữ ký, ràng buộc
project và run, theo thứ tự thời gian rồi ID giảm dần. Cursor sai phạm
vi trả 422. `next_cursor=null` kết thúc lịch sử. Endpoint `/attempts` cũ
vẫn trả tối đa 100 dòng. Tab Sessions dùng `with_task_title=true` trên
`/attempts/page` và `/attempts/live` để nhận thêm `task_title` trong cùng
truy vấn. Nếu thiếu task tương ứng trong dự án, API trả null cho trường này
và giao diện dùng mã ngắn của task. Dữ liệu đang chạy và số liệu tổng hợp truy vấn
riêng. Backlog và Git dùng phạm vi project. Các tab có bộ lọc run ghi
rõ phạm vi trên giao diện.

Tổng budget bằng input cộng output. Cache thuộc input, reasoning thuộc
output. Final evaluation đi theo sổ riêng. Lưu đơn giá theo phiên bản và
loại tiền. `component_records` cho biết số bản ghi có từng thành phần
đọc cache, ghi cache và reasoning từ nguồn chuẩn hóa. Trả null khi
không có số đo thành phần. Thiếu chi tiết cache có thể làm thay đổi
đơn giá thì loại dòng đó khỏi ước tính. Reservation hạn chế nhận
việc đồng thời, mức trần vẫn là giới hạn mềm. Proxy ledger dùng CLI
import gia tăng. Không nhập trùng một hoạt động qua nhiều nguồn.

Khi sao lưu, giữ mapping, ledger, metadata và Git bundle theo project.
Bản khôi phục yêu cầu đối soát và tiếp tục giữ pause sau khi mở khóa.
Xem [hợp đồng dữ liệu và loại trừ](factory-backup.md).
