# SWE-Agent-Factory 0.3

Factory phục vụ một nhóm trên một máy. Người điều hành giao task, theo
dõi phiên Codex và Antigravity, kiểm tra nhánh, xét bằng chứng và duyệt đúng commit.
Mỗi project có thành viên, mirror Git, lịch sử và hạn mức riêng. Bên
cạnh tích hợp cục bộ và Gitea riêng của run, nhánh phát triển hỗ trợ
[PR GitHub.com](decisions/ADR-002-github-pr-delivery.md) cho clone local
đã được quản trị viên cho phép trên máy worker tin cậy.

- [Chạy trên máy cá nhân](../factory/README.md) với SQLite và worker local.
- [Cài cho nhóm](factory-operations.md) với Compose, MySQL và hai daemon Docker.
- [Cấu hình agent và model](factory-agents.md) theo vai trò và dự án.
- [Tối ưu token và đọc chi phí trên mỗi task đã duyệt](factory-token-optimization.md).
- [Đối chiếu nghiệm thu bản 0.3.0](factory-release.md) theo sáu tab gốc và tám kịch bản.
- [Kiểm tra hợp đồng](factory-contracts.md) về quyền, vòng đời và tính usage.

## Từ thao tác đến kết quả

```mermaid
flowchart LR
    UI[Web 8 tab] --> API[FastAPI]
    API --> DB[(SQLite hoặc MySQL)]
    API --> Git[(Mirror mỗi project)]
    Worker[Worker nhiều slot] <--> DB
    Worker --> Clone[Clone mỗi attempt]
    Git --> Clone
    Clone --> Agent[Agensh ACP, Codex exec hoặc Antigravity CLI]
    Agent --> Evidence[Biên nhận và telemetry]
    Evidence --> Worker
    Clone --> Local[Checks trên host]
    Clone --> PR[Gitea và CI riêng]
    Clone --> Hosted[CI Docker local và PR GitHub]
    Hosted --> Human[Review và merge trên GitHub]
    Human --> Review
    Local --> Review[Review theo SHA]
    PR --> Review
    Review --> Worker
    Worker --> Git
```

Trình duyệt chỉ dùng API. API kiểm tra quyền và lưu lệnh trước khi xác
nhận đã nhận. Worker đọc hàng đợi, đặt trước ngân sách rồi cấp slot.
Mỗi lượt có generation, thời hạn giữ slot và biên nhận. Khi mất liên
lạc, hệ thống giữ việc chưa rõ kết quả để đối soát. Mỗi thay đổi trạng
thái nghiệm thu cần bằng chứng tương ứng. Bảng tiến độ chỉ cộng task
đã liên kết với attempt được duyệt.

| Tab | Dữ liệu và thao tác chính |
| --- | --- |
| Giao việc | Mục tiêu lớn, câu hỏi, kế hoạch, duyệt và tự giao theo phụ thuộc, task đơn, run, hủy và thử lại |
| Tiến độ | Pipeline, số task nghiệm thu, nguyên nhân chặn, timeline, check, PR và người duyệt |
| Git tree | DAG, branch, ahead/behind, diff theo commit, checkout, trạng thái nguồn và yêu cầu đồng bộ |
| Sessions | Slot, generation, ID phiên, turn, hoạt động, heartbeat, CPU/RAM và lý do xếp hàng |
| Token burn | Input, output, cache, độ phủ, burn rate, phần dự trữ, chi phí khi có bảng giá và giới hạn từng cấp |
| Agents & Models | Danh sách từ worker, model và quyền từng vai trò, cấu hình repo, quy tắc giao việc và giới hạn |
| Conflicts | Khả năng đụng file, merge conflict xác nhận, tranh chấp giao việc, nhánh cũ, người xử lý và recheck |
| Help | Tra cứu hướng dẫn theo từng bước, xem trạng thái worker và repo, chạy thử, cấu hình agent, nghiệm thu, xuất mã và xử lý sự cố |

### Bảng công việc trên desktop

[Kanban và Danh sách](../factory/README.md#bảng-công-việc) dùng chung dữ
liệu phân trang và quyền của dự án. [Bảng Kanban](../factory/web/src/TaskBoard.tsx)
chỉ sắp xếp thẻ cục bộ. Các lệnh chuyển trạng thái tiếp tục đi qua API
hiện có. Khi mở một việc từ thanh tìm nhanh, màn hình đọc lại theo mã đầy
đủ trong đúng dự án. Nút giao việc chờ kết quả đối chiếu mirror và gửi
`expected_base_sha` để máy chủ từ chối khi commit đã thay đổi.

[Thanh bên](../factory/web/src/WorkspaceContext.tsx) dùng dữ liệu kế hoạch,
tiến độ và slot. [Xem nhanh](../factory/web/src/DeskPreviews.tsx) liên kết
đến các màn hình đầy đủ. Nếu chưa đọc được số liệu, giao diện để trống
chỉ số hoặc báo chưa có dữ liệu. Mỗi lượt chạy có thể có nhiều lệnh kiểm tra.
Thẻ chỉ đếm các kết quả khớp SHA, còn tiến độ dựa trên biên nhận nghiệm thu.

Các bài thử [desktop](../factory/web/e2e/desktop.spec.ts) và
[kéo thả](../factory/web/e2e/kanban.spec.ts) chạy với API và worker tạm.
Chúng kiểm tra điều hướng bằng bàn phím, quyền giao việc, lỗi đọc Git,
gửi lệnh đồng thời, tải lại và duyệt baseline. Kiểu tương tác lấy cảm hứng
từ macOS. Ứng dụng vẫn chạy trên trình duyệt.

## Vị trí triển khai

| Thành phần | Mã nguồn |
| --- | --- |
| API, worker, storage, adapters và migrations | [agensh_factory](../factory/src/agensh_factory/) |
| React, TypeScript và browser tests | [web](../factory/web/) |
| Prompt và chính sách giao việc | [software_factory](../tasks/software_factory/) |
| Điều kiện nghiệm thu theo revision | [revision_gate.py](../skills/library/revision_gate.py) |
| Cài đặt, nâng cấp và cô lập CI | [deploy](../factory/deploy/) |
| Thử nghiệm tích hợp và hiệu năng | [tests](../factory/tests/) |

Chế độ Agensh dùng AcpClient, EventTap và Codex adapter từ core. Profile
Factory dùng lệnh giao việc riêng. Gitea chỉ được tạo cho run Gitea.
Không cần khởi động Mattermost, board-service hoặc toàn bộ cụm benchmark
để điều phối. Cấu hình mặc định của benchmark vẫn được kiểm tra riêng.

## Sáu mốc bàn giao M1–M6

Đợt phát triển sau 0.3.0 tiếp tục dùng một API, một worker nhiều slot và
mirror riêng theo dự án. Mỗi hàng dưới đây dẫn tới hướng dẫn vận hành và
giới hạn. Có thể dùng từng tính năng độc lập.

| Mốc | Điểm bắt đầu | Điều cần kiểm chứng |
| --- | --- | --- |
| M1 · [Affected CI](factory-affected-ci.md) | Chủ dự án bật trong Cấu hình | Ưu tiên lệnh liên quan trên Agensh. Xem kết quả sớm theo SHA. Vẫn cần mọi biên nhận, kể cả base và head của PR |
| M2 · [Checkpoint của worker](factory-checkpoints.md) | Mở lượt viết mã bị ngắt trong Sessions | Giữ commit sạch, kiểm tra lại trên clone mới, không gọi lại lượt viết mã. Nếu cần Tester, cấp lượt độc lập mới |
| M3 · [Định tuyến và quỹ token](factory-routing.md) | Chủ dự án tạo quỹ trong Agents & Models | Chọn giữa các run cùng chính sách, kiểm tra quyền và số dư, xác nhận trước khi giao. Các lượt chưa rõ kết quả vẫn giữ chỗ |
| M4 · [Nghiệm thu sản phẩm](factory-product-acceptance.md) | Chủ dự án bật trong Cấu hình | Mỗi dòng tiêu chí cần kết quả đạt kèm quan sát của người duyệt. Bản cuối của kế hoạch tích hợp bao gồm các bước trước |
| M5 · [Bài học đã xác minh](factory-learning.md) | Mở lượt cuối đã nghiệm thu và chọn lệnh minh chứng | Chủ dự án xác minh riêng. Chỉ cấp cho lượt viết phù hợp, có lịch sử sử dụng và thao tác ngừng cấp |
| M6 · [Gói bàn giao](factory-artifacts.md) | Chủ dự án mở Thay đổi code ở lượt chờ duyệt hoặc đã nghiệm thu | Đọc diff tĩnh, đối chiếu SHA và tải ZIP kèm mã kiểm tra nếu đủ tệp an toàn. Tải gói không đổi trạng thái |

### Nâng cấp và kiểm tra

Trước khi nâng cấp, [sao lưu](factory-backup.md) bằng phiên bản đang chạy.
Dừng API và worker, cập nhật cả backend và web rồi chạy
`uv run --project factory --locked factory migrate` với đúng môi trường cũ.
Với [Compose](factory-operations.md), dùng quy trình bootstrap của stack.
Schema đích là `0034`. Dự án cũ không tự bật Affected CI hay nghiệm thu
theo tiêu chí, không tự gắn quỹ và chưa có bài học. Tạo run mới để nhận
chính sách mới. Mở **Help** và tìm tên tính năng nếu cần hướng dẫn trong UI.

[Ca kiểm tra liên thông](../factory/tests/test_roadmap.py) đi từ chọn run,
ngắt sau lệnh ưu tiên và kiểm tra lại đủ bộ đến duyệt, xác minh bài học
và tải bản vá. [Ca khôi phục](../factory/tests/test_delivery_restore.py)
kiểm tra số dư, lượt nhận gợi ý, phiên bản đánh giá và checksum sau khi
chuyển máy. Các ca này chạy trên repo Git tạm với CLI tất định.

[CI của Agensh](../.github/workflows/ci.yml) chia toàn bộ pytest thành
ba nhóm theo tên test, giữ các biến thể của cùng test trong một nhóm.
[Bộ chọn](../factory/tests/conftest.py) chỉ hoạt động khi truyền
`--factory-part`. Nhóm thứ tư chạy lint, build, Chromium và kiểm tra gói.
Mỗi nhóm có MySQL riêng. Job `factory` giữ tên cũ và chỉ đạt nếu cả ma trận
thành công. Xem [ma trận GitHub](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax)
và [kết quả của job phụ thuộc](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts).
Chạy trọn bộ trên một máy theo [hướng dẫn kiểm tra](../factory/README.md#kiểm-tra).

## PR GitHub.com trên nhánh phát triển

Schema `0029` thêm đích GitHub theo dự án, bản chụp theo run và theo dõi
PR trên delivery. [Worker](../factory/src/agensh_factory/github_sync.py)
ghi ý định trước khi push và mở PR, kiểm tra review, cập nhật mirror rồi
chốt task. [Điều kiện nghiệm thu](factory-delivery.md#pr-githubcom) luôn
bao gồm test local trên base và head. Chỉ tên check được liệt kê khi tạo
run mới thêm điều kiện CI GitHub.

[Kiểm thử workflow](../factory/tests/test_github_workflows.py),
[đối soát](../factory/tests/test_github_reconcile.py) và
[kiểm thử trình duyệt](../factory/web/e2e/github.spec.ts) dùng API GitHub
giả lập với repo Git tạm. Ngày 28/12/2026, nhóm `test_github_*.py` qua
184 ca trên ma trận SQLite và MySQL 8.4, gồm kiểm tra Docker ngoại tuyến
và Git HTTP có xác thực trên loopback. Chromium qua 87 ca toàn Factory,
bỏ qua một ca gọi Codex tính phí. Xem [phạm vi của smoke test](factory-delivery.md#kiểm-chứng-github).
Báo cáo phát hành 0.3.0 chỉ mô tả ma trận đã kiểm chứng cho phiên bản đó.

### Đánh giá CI cho chính Agensh

Ngày 28/12/2026, worker mở [PR nháp #1 trên Agensh](https://github.com/anonymousz97/Agensh/pull/1)
với thay đổi `skills check --format json`. Run `checks` đồng bộ nguồn
từ `dev/github-pr-delivery`, qua 5/5 lệnh Docker ngoại tuyến trên cả
base `d012338` và head `a7e5aad`. Hai tài khoản Factory thử nghiệm
kiểm tra bước duyệt trước khi push. Đồng bộ lại sau khi khởi động lại
worker vẫn trả về cùng một PR. Lượt này dừng ở bước chờ review, chưa
kiểm chứng review, merge và nghiệm thu trên GitHub thật.

[GitHub Actions](https://github.com/anonymousz97/Agensh/actions/runs/52213840040)
báo 7/8 job đạt trên head. [Job `factory`](https://github.com/anonymousz97/Agensh/actions/runs/52213840040/job/161463726608)
trượt ở test chờ hạn mức API. MySQL 8.4 đọc cùng một mốc thời gian
từ JSON và DOUBLE lệch nhau khoảng 0,24 micro giây. Worker nay làm tròn
lên đến giây trước khi lưu. Riêng pytest mất 42 phút 47 giây. Job dừng
vì test trượt trước khi chạy Chromium và đóng gói, còn khoảng một phút
trong [giới hạn 45 phút](../.github/workflows/ci.yml).

Trên chính head đó, khi `required_checks=[]`, Factory hiện cảnh báo
riêng và vẫn yêu cầu test local. Thử đánh giá cùng dữ liệu với danh
sách `python`, `scripts`, `worker-python` cho kết quả đạt. Yêu cầu
`factory` thì bị chặn, yêu cầu tên chưa có thì tiếp tục chờ. Nên chọn
các job liên quan có kết quả ổn định trên đúng head. Nếu workflow chỉ
báo trên bản ghép thử, có thể giữ điều kiện đó trong quy tắc bảo vệ
nhánh của GitHub.

## Giao việc lớn

Từ `0028`, owner có thể [gia hạn run nội bộ đã hết giờ](factory-recovery.md#khi-máy-ngủ-hoặc-run-hết-giờ).
[Kiểm thử](../factory/tests/test_deadline_recovery.py) đối chiếu thời hạn,
quyền, cấu hình, lịch sử, ngân sách và lệnh lặp.

Từ `0027`, chế độ `parallel` cho phép ghép nhiều nhánh đã qua Tester
và nghiệm thu một lần. Xem [quyết định thiết kế](decisions/ADR-001-factory-plan-handoff.md)
và [các tình huống Git](../factory/tests/test_parallel_plan.py).

Từ schema `0026`, [quy trình](factory-plans.md) có thể ghép tạm
các bước trên nhánh riêng và yêu cầu chủ dự án duyệt đúng một bản cuối.
Các kiểm tra tập trung ở [verification.py](../factory/src/agensh_factory/verification.py)
và [staging.py](../factory/src/agensh_factory/staging.py).
[Bài thử thật với Gitea](../factory/tests/test_live_integrated_plan.py)
dùng Codex, CI Docker và hai tài khoản chủ dự án. Ba tình huống gồm
nghiệm thu hai bước bằng một PR, từ chối bản gốc lỗi trước khi gọi agent
và trả lại PR cho Developer rồi duyệt trên bản mới.
[Bài thử qua trình duyệt](../factory/web/e2e/live.spec.ts) đi từ giao việc
tới duyệt PR, kiểm tra hai phiên độc lập và đối chiếu mức dùng token.

Ngày 26/12/2026, [Codex qua Agensh ACP](../factory/tests/test_live_plans.py)
đã đọc một giá trị ngẫu nhiên trong README của repo tạm, hỏi đơn vị tiền
tệ và lập kế hoạch hai việc theo câu trả lời. Không có commit mới trước
khi duyệt. [Các test của API](../factory/tests/test_plans.py) kiểm tra
quyền, câu hỏi khi đang làm, duyệt đồng thời, chống giao lặp, thứ tự
phụ thuộc và số liệu token.

Trong một bài thử khác trên macOS, operator giao một mục tiêu tính tiền
giỏ hàng qua UI cho Antigravity `gemini-4-carbon-low` dùng một profile mgy.
Agent đã hỏi phí vận chuyển. Sau câu trả lời, người thử sửa tên một bước
và duyệt một lần. Hai lượt thực hiện độc lập chạy chồng nhau 35,2 giây.
Sau khi nghiệm thu việc đầu, owner [kiểm tra lại](../factory/tests/test_plan_recheck.py)
việc còn lại trên nền mới. Worker tự giao việc thứ ba khi cả hai SHA đã
được duyệt. Ba việc được nghiệm thu trong mirror. Repo gốc vẫn sạch.

Tổng của bài thử giỏ hàng là 325.024 token, gồm 194.355 token đọc từ
cache qua 5 lượt agent. Một lượt kiểm tra trên nền mới không gọi model.
Số đo thuộc riêng repo thử, không dùng để ước tính chi phí của repo khác.
Xem [hướng dẫn sử dụng](factory-plans.md).

## Antigravity với hai tài khoản mgy

Ngày 26/12/2026, [kiểm thử tích hợp](../factory/tests/test_live_antigravity.py)
đã chạy hai Project Run song song bằng `agy 1.6.4` trên macOS, mỗi run
gắn với một profile mgy. Hai task dùng cùng model `gemini-4-carbon-low`
và hai clone của một repo tạm. Worker ghi hai ID phiên khác nhau.

| Nhiệm vụ | Kết quả | Input và output chuẩn hóa | Trong đó đọc cache |
| --- | --- | ---: | ---: |
| Tạo tệp có nội dung yêu cầu | Tạo đúng tệp, thay đổi commit | 53.379 | 33.154 |
| Đọc dòng đầu README | Giữ nguyên commit và checkout | 26.773 | 10.943 |

Cả hai qua kiểm tra và dừng ở bước chờ duyệt. Kiểm tra thêm trên trình
duyệt đã xác nhận báo cáo, timeline, hoạt động và diff. Phát lại log theo
từng đoạn vẫn cho cùng số token. Đây là số đo của hai lượt thử trên
mirror nội bộ. Xem [quyền, phạm vi và cách dùng](factory-agents.md#antigravity-và-mgy).

## Những lần Factory tự phát triển

Các task F37a–c bổ sung phân trang, F17a đo tài nguyên tiến trình, F42b
sửa cách công cụ render tìm Compose. Codex chạy trong clone của chính
Agensh. Các lần sửa chỉ được đưa về nhánh `factory/self-development`
sau khi kiểm tra, xem diff và duyệt SHA trong mirror. Xem
[lịch sử và các lần thất bại](factory-self-development.md),
[kịch bản dùng Codex thật](factory-smoke.md) và
[kết quả với 20.000 lượt](factory-performance.md).

## Kiểm tra trên camera-ai-application ở bản 0.2

- Repository nguồn: checkout local `camera-ai-application`, branch
  `production_rtx5060ti`, HEAD `e2154365f34eb0f5d469ae11798c3149bbe7d10a`.
- Task baseline: `python3 -m compileall -q libs/contracts/src` PASS trong clone
  riêng; review rồi accepted. Đây là kiểm tra cú pháp, không phải full camera suite.
- Task native Codex: thêm ghi chú kiểm tra cú pháp vào trang tài liệu hiện có
  `docs/development/working-on-this-repo.md`. Diff đúng một file, sáu dòng thêm.
- Acceptance PASS và diff được kiểm tra trước khi review/accept. Delivery SHA
  trong mirror: `31719ac6` (xem full SHA trong local attempt record).
- Native usage được ghi nhận: input 87.972, output 515, cache 77.555 nằm trong
  input; budget 88.487 token. Model không được CLI báo rõ nên giữ `unknown`.
- Source checkout vẫn sạch và HEAD nguyên vẹn sau kiểm tra. Không push, deploy
  hay thay đổi dữ liệu camera/GPU. Private logs nằm dưới data directory bị Git ignore.

## Agensh ACP và Codex trên camera ở bản 0.2

Dùng Codex CLI 0.180.0 đã cài và đăng nhập trên host, native default model;
không thay Codex bằng fake executable. Chạy qua chính AcpClient, EventTap và
Codex ACP adapter của source Agensh, trong clone camera riêng:

- Một lượt ACP đọc README: native session `01a2a1cd-5321-75e0-98f9-5592e8c06f33`,
  receipt completed, checks PASS, empty diff, đã nghiệm thu; 57.296 input+output tokens.
- Run `d73ad497b6fe493494004c939d8e623f`, workers=2: hai lượt Codex thật có
  thời gian chạy giao nhau, native sessions riêng:
  `01a2a1d4-c19c-73c0-a941-8bb97039c293` và
  `01a2a1d4-c6c5-70c1-b471-36bcea362b3d`.
- Cả hai đọc file được giao, receipt completed, compile contracts PASS, empty
  diff và clean clone. Đã kiểm tra checks/SHA/receipt rồi nghiệm thu cả hai.
- Tổng usage của run: 169.432 input+output tokens; telemetry_error null ở cả
  hai attempt. Không tính cache lần hai, không đoán model/chi phí khi CLI không báo.
- Sau restart API/worker bằng code 0.2 đã chốt, chạy thêm một lượt Codex
  thật: native session `01a2a1df-9d8b-77f1-acd5-d6123d282a47`, receipt
  completed, checks PASS, empty diff, telemetry không lỗi, 57.528 tokens; đã
  nghiệm thu. Dữ liệu hai lượt accepted trước restart vẫn còn nguyên.
- Pause đã chờ hai lượt kết thúc; resume được runner xác nhận running, stop
  được xác nhận stopped. Replay hai dispatch keys trả attempt cũ, không mở
  thêm native session. Evidence cục bộ: `out/factory/two-acp-evidence.json`;
  raw logs/credentials vẫn bị Git ignore.

Unit tests chỉ dùng event fixtures và fault injection để kiểm tra replay/crash;
browser flow chạy acceptance commands thật trong deployment tạm. Chúng không
được dùng thay bằng chứng chạy model thật nêu trên. Camera source checkout giữ
nguyên, không push/deploy. Smoke không chứng minh camera/GPU production runtime.

## Phạm vi vận hành

Dùng một dịch vụ worker, nhiều slot và repository tin cậy trên một host.
Kiểm tra local chạy với quyền của worker. Chế độ PR chạy check Python
trong container không nối mạng và yêu cầu owner khác người giao. Chỉ
run GitHub được phép tạo nhánh trên GitHub.com. Quota là ngưỡng mềm. Luôn đối chiếu khi thiếu
telemetry hoặc chưa xác nhận được kết quả merge.

Xem [chính sách PR](factory-delivery.md), [phục hồi](factory-recovery.md),
[sao lưu và retention](factory-backup.md) và [giới hạn đã kiểm tra](factory-release.md).
