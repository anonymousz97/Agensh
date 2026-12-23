# Đánh giá source cho SWE-Agent-Factory

Ngày đánh giá: 2026-12-23. Source nền: `b1b4a11e67d5dae759240b56c2babbbbf1344f73`.
Working tree có các tài liệu khởi tạo chưa commit; không sửa implementation.
Đánh giá dựa trên code và các probe cục bộ, chưa chạy stack/agent thật hay đo tải.

## Nhận định

Agensh là nền thực thi multi-agent đáng tái sử dụng: adapters nhiều harness,
hàng đợi sự kiện bền vững, session rotation/recovery, shared context, metering
và policy CI/review. Source hướng tới các run có thời hạn, với điều phối phân
tán qua prompt, board và Git. Factory cần bổ sung lớp quản lý công việc, điều
khiển lifecycle và quan sát thống nhất. Chỉ thêm frontend sẽ chưa đủ.

## Đối chiếu yêu cầu

| Tab | Có thể tái sử dụng | Khoảng trống |
|---|---|---|
| Giao việc | Gitea issues, board CLAIM, backlog sync | Task model/state machine, acceptance, dependencies, assignment transaction, dispatch idempotency, operator API |
| Tiến độ | ACP events, board notes, progress digest, CI/review statuses | Timeline đầy đủ, task/delivery correlation, read models, metrics lead time/throughput/rework |
| Git tree | Gitea repository/PRs, Git checkout, push listeners | Commit graph API, branch inventory, worktree inventory, ahead/behind và diff có phân trang |
| Sessions | Generation lifecycle, account rotation, activity, archive, worker tracker | Query API, durable history index, reconciliation, freshness, remote control có command status |
| Token burn | Usage JSONL, `/usage`, cache normalization, budget warning/refusal | Rate/time series, model/task/session attribution, pricing, quota từng project/task và in-flight reservation |
| Conflicts | Upstream sync phát hiện merge lỗi và có thể tạo issue; claim-overlap checker | Branch/PR conflict service, classification, ownership, queue, resolution/recheck theo SHAs |

## Nền tốt nên giữ

1. **Tách adapter khỏi harness.** `core/agent/acp_bridge.py`, `acp_adapter.py`
   và các thư mục `codex/`, `claude/`, `pi/` cung cấp ranh giới để đổi backend.
   Không cần viết lại toàn bộ worker khi thêm giao diện quản lý.
2. **Queue có thiết kế recovery.** `core/mini-router/src/state.ts` có dedup
   theo agent, retry giới hạn, cursor, recovery cho `sending`; `dispatcher.ts`
   serialize các lượt prompt. Tái sử dụng đường vận chuyển, đồng thời thêm
   command/task correlation; ack của prompt không phải nghiệm thu task.
3. **Session có lifecycle và lưu vết.** `core/agent/acp_events.py` phân biệt
   session, turn, tool; reconnect không tự tạo generation mới. `worker_session.py`
   và `archive.py` giữ trạng thái trước cleanup và xử lý recovery.
4. **Metering có normalization.** `core/proxy/usage_meter.py` hỗ trợ nhiều định
   dạng usage, ghi request JSONL, giữ số request thiếu usage; cache được gộp vào
   input đúng cách, final evaluation tách khỏi budget.
5. **Policy là module tái sử dụng.** `skills/library/` có CI gate, peer review,
   backlog, budget và watchdog. `skills/infra/runtime.py` có scheduler, state
   persistence và ghi nhận hook runs. Đây là nền tốt để xây quality pipeline.
6. **Có các biện pháp phòng vệ cụ thể.** Worker chạy UID/GID riêng; runtime có
   kiểm tra symlink/regular-file; gateway credential nằm ở proxy; board history
   dùng SQL tham số và ghi DB trước khi cập nhật view. Đây chưa phải kết luận
   rằng hệ thống sẵn sàng phục vụ nhiều tenant không tin cậy.

## Các cải thiện ưu tiên

### P0 — Trước khi cho factory tự giao việc và merge

**Task ownership chưa có bảo đảm độc quyền.**
`skills/library/backlog_sync.py:24` gom một tập worker cho mỗi issue; hai CLAIM
cùng `#7` đều hợp lệ. Assignment là đồng bộ một chiều từ board, không phải
transaction cấp phát việc. Claim hết TTL cũng không chứng minh task kết thúc.
Thêm Task/Attempt/Assignment, lease và fencing/version để worker cũ không cập
nhật lần thử mới. Giữ board cho chia sẻ ngữ cảnh. Cho phép cộng tác nhiều người
qua vai trò rõ ràng nếu task yêu cầu.

**Thiếu runner hoàn chỉnh cho dự án thật.**
Software-project example có lifecycle functions nhưng README dòng 49 xác nhận
chưa có runner. Cần triển khai launch, dispatch, stop/pause/resume, checkpoint,
reconciliation, evaluate và delivery. Runner phải thực sự nhận stop request từ
token budget; việc có `request_stop` chưa bảo đảm worker đã dừng.

**Quality gates hiện cho phép trạng thái xanh thiếu bằng chứng.**

- `skills/library/ci_gate.py:132`: HealthGate mới chưa quan sát failure sẽ trả
  success cả khi main check unknown/pending. Cần mô hình unknown/pending rõ ràng,
  gắn kết quả với main SHA hiện tại và quy tắc merge tương ứng.
- `ci_gate.py:120`: sau mặc định một giờ main vẫn lỗi, gate gỡ hạn chế fix-main.
  Đây là policy chủ ý của source; factory nên yêu cầu override có audit nếu muốn
  bỏ chặn, thay vì tự động coi đủ điều kiện.
- `ci_gate.py:57` và example pack dòng 130: acceptance commands có thể rỗng và
  workflow chỉ echo. Factory phải báo chưa cấu hình nghiệm thu, không tính đây
  là bằng chứng chất lượng đã đạt.
- `skills/library/peer_review.py:58`: review dựa vào reviewer/state và cờ
  stale/dismissed, không so commit được duyệt với head hiện tại. Bootstrap dòng
  330 còn đặt `dismiss_stale_approvals:false`. Cần ràng buộc approval với revision
  hoặc invalidation được kiểm chứng, đặc biệt cho protected paths.
- `core/board-service/verifier.py:45` chỉ kiểm tra văn bản `evidence=`, không
  thực thi test. Dashboard phải tách agent-reported evidence khỏi CI/acceptance
  evidence đã xác minh.

**Ranh giới quyền hiện dành cho mạng dịch vụ nội bộ.**
`core/board-service/main.py:203` kiểm membership theo tên caller tự khai, không
xác thực từng worker; `usage_meter.py:24` cũng nói nhãn agent không phải auth.
Không thể dùng các nhãn này như chứng cứ phân quyền hoặc tính tiền cho tenant.
Factory API cần operator identity, project/run authorization, audit và server
adapters. Không xuất internal auth hoặc quyền Docker ra browser. CI runner nên
dùng daemon riêng như README hướng dẫn khi thực thi workflow của dự án.

### P1 — Để số liệu và tích hợp đáng tin

**Telemetry chưa là nguồn dữ liệu giao dịch bền vững cho dashboard.**
`EventTap.emit` có thể mất event khi ghi lỗi và `seq` khởi tạo lại khi tiến trình
restart. DockerHost đã có byte-offset replay/cursors, nhưng factory cần index
lịch sử, identity nguồn/boot, dedup, xử lý rotation và reconciliation. Không
đếm session bằng số connection hoặc coi thiếu activity là worker đã dừng.

**Usage chưa có attribution đủ cho cost per task.**
Ledger row có timestamp, agent, model, status, usage; chưa có task/session/run
ID trong bản ghi. Snapshot chỉ tổng hợp theo agent. Ghi log lỗi không chặn
forwarding, do đó có thể lệch dữ liệu sau restart. Bổ sung correlation/coverage,
time series và retention. Không tự chia token cho task khi không biết quan hệ.

**Token cap hiện chặn request mới theo usage đã hoàn tất.**
`core/proxy/model_proxy.py:925` kiểm tổng đã ghi trước khi forward; ledger được
cập nhật sau response. Nhiều request đang chạy có thể vượt hạn mức. Nếu yêu cầu
budget nghiêm ngặt, cần admission/reservation, giới hạn concurrency/output và
reconcile actual usage. Một request đơn cũng có thể tiêu phần budget còn lại.
Không thể mô tả hạn mức hiện tại là bảo đảm không vượt token hoặc số tiền.

**Conflict hiện có phạm vi hẹp.**
`tasks/software_project_example/skill_pack.py:603` sync upstream trong checkout
riêng, ghi files/conflict vào `sync.json`, tạo issue khi có API callback. Đây là
code thật có thể tái sử dụng. Nhưng nó không kiểm tra toàn bộ branch/task. Mọi
merge trả lỗi ở dòng 644 hiện bị gắn nhãn conflict, kể cả lỗi khác khi không có
unmerged files. Cần phân biệt merge error, confirmed conflict, overlap và stale
result; lưu base/head SHAs và recheck sau thay đổi.

**Upstream sync có đường tích hợp khác PR.**
Khi merge thành công, example dòng 667 push thẳng `main` nếu credential có quyền;
bootstrap cho admin quyền push main. Factory cần đưa cả upstream integration
qua nhánh/PR/checks hoặc một quy trình tương đương có audit và kiểm chứng trước
tích hợp. Đồng thời serialize sync vì checkout `_sync` đang dùng tên cố định.

**Chưa có read model quản lý toàn dự án.**
`progress_digest.py` tổng hợp thông báo định kỳ, giới hạn số trang; không phải
lịch sử đầy đủ hay tiến độ nghiệm thu. `DockerHost.pushes()` chỉ theo head main.
Cần nối Task → Attempt → Session → Branch → PR → Check/Review → Delivery, rồi
cấp query API theo project/run, pagination, filters và timestamps.

### P2 — Bảo trì và mở rộng

- CI của repo đang chủ yếu validate skill pack, build/typecheck router, kiểm
  cú pháp và render-diff. Có FakeHost cho test nhưng workflow chưa chạy suite
  behavioral tests cho queue recovery, gate, authorization và lifecycle.
- Một số file tập trung nhiều trách nhiệm: DockerHost 1.251 dòng, project example
  pack 1.037 dòng ở ref đánh giá. Tách service clients, event ingestion và project
  lifecycle khi mở rộng; tránh thêm toàn bộ factory vào các file này.
- Schema dùng SQL bootstrap và một số DDL lặp ở router; bổ sung migrations/version
  để nâng cấp installation đang có dữ liệu.
- Chưa thấy control plane cho multi-project quota/scheduling, resource metrics,
  retention và restore. Số agent từng chạy benchmark không chứng minh dashboard,
  polling API và lưu trữ factory sẽ chịu cùng tải; phải đo riêng.

## Hướng xây phù hợp

Giữ Agensh làm execution layer. Thêm factory API/database, project runner và
collectors ở bên cạnh. UI chỉ gọi factory API; không gắn quản trị sản phẩm vào
mini-router. Có thể dùng Gitea issues làm backlog được đồng bộ, nhưng phải xác
định rõ hệ thống nào sở hữu trạng thái task để tránh cập nhật vòng lặp.

Thứ tự đề xuất:

1. Chốt Task/Run/Attempt/Assignment/Delivery và sửa các quality-gate semantics.
2. Làm một vertical slice: tạo task → dispatch → session → PR → CI/review → done.
3. Xây sáu tab cùng query models, dùng live data hoặc ghi rõ unavailable/demo.
4. Thêm conflict service/merge queue, attribution chi phí, recovery và quotas.

## Kiểm tra đã thực hiện

- Ba lệnh `python3 -m skills check --skill-config ...` cho ProgramBench, DeepSWE
  và software-project example đều thành công trên Python 3.14.3 cục bộ.
- Probe trực tiếp xác nhận: hai worker cùng claim issue; unknown main check vẫn
  success ở gate mới; failing-main restriction tự gỡ sau một giờ; approval có
  commit cũ vẫn được chấp nhận khi không được đánh dấu stale/dismissed; workflow
  không có acceptance chỉ echo; verifier chấp nhận lời khai test bằng văn bản.
- Probe metering xác nhận Messages input 10 + cache read 20 + cache creation 5,
  output 4 được tính budget là 39, không cộng cache lần nữa.
- Chưa chạy Docker/Gitea/worker/model thật, router build hay load tests. Các probe
  về review xác nhận logic hàm cục bộ; chưa kiểm chứng response/stale semantics
  của một Gitea deployment thực tế.
