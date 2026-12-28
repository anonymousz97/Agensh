# Phục hồi sau khi mất kết nối hoặc dừng đột ngột

## Khi bật tự phục hồi

Giao diện chọn sẵn **Tự phục hồi** cho run mới. API yêu cầu gửi
`auto_recover: true`. Tùy chọn cố định theo run và không thay đổi các
run đang có. Trong **Sessions**, mở lượt chờ và xem lý do trước khi
quyết định có cần can thiệp.

| Sự cố | Factory làm gì | Người vận hành cần kiểm tra |
| --- | --- | --- |
| Công cụ chưa sẵn sàng lúc Start | Hẹn thêm hai lượt sau 15 và 60 giây. Lỗi lệnh nghiệm thu không dùng nhánh thử lại này | Nếu vẫn lỗi, kiểm tra cài đặt, đăng nhập và quyền chạy của worker |
| Linux từ chối mount của sandbox Codex hoặc phép thử quyền ghi thất bại | Dừng khởi động ngay và giữ nguyên sandbox | Với Compose, dùng `factory/deploy/stack.sh check-sandbox` trên worker và kiểm tra [điều kiện triển khai](factory-operations.md) |
| Model hoặc mức reasoning đã ghim không còn dùng được | Giữ lệnh trong hàng đợi khi có bằng chứng model hoặc mức đã chọn vắng mặt. Giữ nguyên hồ sơ | Kiểm tra **Agents & Models** và chính sách cấm model. Nếu cần đổi cấu hình, dùng run mới |
| Hết quota | Chờ tín hiệu cho phép mới từ Codex hoặc các cửa sổ quota liên quan của đúng profile và nhóm model Antigravity. Không tự đổi tài khoản | Kiểm tra nhà cung cấp. Thời gian reset, phần trăm đã dùng của Codex hoặc một lần đọc thiếu dữ liệu không tự xóa trạng thái bị từ chối |
| Worker ngắt trước biên nhận | Khi đủ bằng chứng, cấp mã lệnh mới, tối đa hai lần cho một lần bàn giao. Lệnh cũ mất quyền thực thi | Mở attempt mới để kiểm tra liên kết tới lệnh trước. Chỉ áp dụng run local đang chạy, không áp dụng sync hoặc PR |
| Đã có biên nhận, dấu vết thực thi hoặc trạng thái chưa rõ | Giữ `unknown` và slot cũ để đối soát | Dùng quy trình bên dưới, kể cả khi lease đã hết hạn |

Hàng đợi vẫn chịu thời hạn, ngân sách, quyền và hạn mức của Factory.
Không suy ra provider đã từ chối chỉ từ một lần không đọc được quota.
Sau khi nhận lệnh, lỗi giữa phiên không tự cấp quyền chạy lại. Hai lần
giao lại kỹ thuật và hai lượt tự sửa mã là hai giới hạn riêng. Dù có
giao lại, giới hạn sửa định dạng đề xuất vẫn là một lượt.

## Khi máy ngủ hoặc run hết giờ

Thời hạn tính cả thời gian máy ngủ. Khi mất heartbeat giữa lượt, kiểm tra
tiến trình và bằng chứng theo hướng dẫn đối soát bên dưới. Nếu worker đã
nhận lệnh, Factory giữ trạng thái `unknown` đến khi quản trị viên xác nhận
đã dừng. Không suy ra tiến trình đã chết chỉ vì quá hạn.

1. Đợi run về **Đã dừng**. Nếu lý do là hết thời hạn, chủ dự án chọn
   **Gia hạn run** trên thanh Project Run. Chỉ áp dụng với run nội bộ.
2. Kiểm tra dự án, thời lượng và ngân sách. **Gia hạn và kiểm tra lại**
   mở thêm một khoảng bằng thời hạn cũ, giữ nguyên đồng hồ bắt đầu,
   cấu hình, số token đã ghi nhận và các nhánh đã qua Tester. Worker
   kiểm tra lại môi trường. Sau khi chạy lại, các bước đủ điều kiện
   của kế hoạch đã duyệt có thể tự khởi động.
3. Tại **Xem attempt**, xác nhận từng lượt bị gián đoạn cần chạy tiếp.
   Tester có thể kiểm tra lại đúng commit. Lượt sửa bị ngắt trước khi
   giao bản mới có thể giữ nguyên commit lỗi, bằng chứng và số lượt sửa.
   Factory từ chối bằng chứng cũ nếu yêu cầu hoặc nhánh nguồn đã đổi.
   Một lượt mới có thể dùng thêm token.

Run dừng thủ công, dừng do ngân sách, đổi chính sách hoặc dùng PR
cần một run mới. Thao tác gia hạn không cấp quyền merge hay đổi model.

## Khi chưa chạy xong Tester

1. Trong **Giao việc**, tìm dòng **Chờ Tester**. Chọn **Tiếp tục bước
   Tester** hoặc **Xem tình trạng Tester**. Kiểm tra mã commit và
   bằng chứng. Chủ dự án có thể mở **Chẩn đoán bước Tester**.
2. Kiểm tra quyền người giao, model của Tester và trạng thái run. Nếu
   còn tạm dừng, tiếp tục run cũ trước. Sau khi khắc phục, xác nhận
   **Chạy Tester trên commit đã lưu**. Nếu đã có báo cáo, vào **Xem
   attempt** để chọn **Chạy lại Tester** hoặc **Giao sửa theo Tester**
   theo tình trạng. Mỗi lượt mới dùng token.
3. Nếu task, nhánh đích hoặc lệnh kiểm tra đã đổi, xem lại yêu cầu
   trước khi chọn **Làm lại từ nhánh gốc**. Với task đơn có run cũ
   đã dừng hẳn, chọn một run khác có Tester bắt buộc (`verified`,
   `integrated` hoặc `parallel`). Với kế hoạch, tạo run mới cho phần việc còn lại.
   Với trạng thái `unknown`, đối soát
   tiến trình theo hướng dẫn bên dưới trước khi giao tiếp.

## Khi lệnh chưa có kết quả rõ ràng

1. Đọc trạng thái task, attempt và run ở đúng project. Kiểm tra lý do trong
   Sessions, giao dịch review và timeline. Lưu mã attempt và generation.
2. Khi mất phản hồi HTTP, tra cứu lại trước. Nếu cần gửi lại, dùng đúng
   idempotency key, actor, task version, runtime và run. API chỉ trả kết
   quả thành công sau khi giao dịch DB đã commit. Có thể mất phản hồi sau
   khi commit. Không tạo khóa mới chỉ vì chưa đọc được phản hồi.
3. Nếu thấy `unknown`, runner giữ slot của generation cũ và chặn cấp việc
   cho project đó. Nếu thiếu slot hợp lệ, runner chặn mọi project. Máy có
   thể chạy các project còn lại khi còn slot đủ an toàn.
4. Trên máy runner, chủ hệ thống kiểm tra tệp riêng ở
   `$FACTORY_DATA/attempts/<id>/` gồm `execution.receipt`, `process.json`,
   `failure.json` nếu có và `acp/receipt.json` với ACP. Đối chiếu
   generation, PID, thời điểm, process group và con cháu với `ps`. Một mã
   PID có thể được dùng lại. Không gửi tín hiệu chỉ dựa trên PID đã lưu.
   Một số bộ test tạo server ở nhóm tiến trình riêng. Kiểm tra cả thư mục
   làm việc và cổng đang mở trước khi giao lại. Server thử nghiệm của
   Factory tự dừng khi mất kết nối với Playwright. Với repo khác, cần
   kiểm tra cách bộ test của repo đó dọn các tiến trình chạy nền.
   Kiểm tra cả CI theo nhãn `io.agensh.attempt`, `io.agensh.generation`,
   `io.agensh.project` trên đúng daemon. Chờ dừng hoặc kiểm tra thủ công
   trước khi đối soát. Giữ các log, checkout và receipt ở quyền riêng tư.
5. Sau khi chắc chắn tiến trình đã dừng, chạy trong cùng cấu hình với worker.

```sh
factory recover "$ATTEMPT_ID" --confirm-stopped --reason "Đã đối chiếu generation, process group và CI"
```

CLI từ chối nếu process group tồn tại hoặc không thể xác minh, receipt lệch
generation, CI còn container hoặc nhánh đã publish khác revision. Nếu PR của
lần **chưa bàn giao** vẫn mở, kiểm tra head, issue và base trên Gitea. Sau khi
quyết định bỏ PR đó mới thêm `--close-unmerged-pr` vào lệnh. Lệnh sẽ xác
minh lại số PR, tác giả, SHA, trạng thái đóng chưa merge và nhánh chính.
Không đóng một PR có danh tính khác. Nếu bằng chứng hỏng, giữ hàng rào,
phục hồi dữ liệu riêng từ nguồn tin cậy và kiểm tra lại. Không sửa SQL để
ép chuyển trạng thái.

Khi đối soát thành công, CLI đọc nốt event của generation đã dừng, lưu bằng
chứng, ghi `attempt.recovered`, chuyển lượt sang `failed` và nhả slot. Điều
này vẫn áp dụng khi Codex đã trả lời nhưng chưa chạy xong các bước bàn giao.
Retry là lệnh mới sau khi kiểm tra lại task, budget và run. Với source sync,
tạo lệnh đồng bộ mới. Không tự nhận phần sửa chưa kiểm chứng từ workspace cũ.

## Đối soát GitHub

Trong **Xem attempt**, đọc tên repo, số PR, base, head, thời điểm cập
nhật và thông báo của worker. Giữ run hoạt động hoặc tạm dừng trong
khi duyệt. Owner có thể chọn **Đồng bộ GitHub** sau khi xử lý lỗi.
Worker thử lại sau khi lease hết hạn nếu tiến trình trước đã dừng.

| Dấu hiệu | Cách xử lý |
| --- | --- |
| Đã ghi ý định push nhưng mất phản hồi | Đối chiếu `factory/<attempt_id>` và head trên đúng repo. Worker chỉ tiếp tục nếu ref khớp. Không đẩy đè nhánh |
| Chưa xác nhận mở PR | Kiểm tra cả PR đã đóng và đã merge. Worker chỉ nhận lại đúng một PR theo nhánh, dấu nhận diện, tài khoản và SHA. Không tự gửi lại POST |
| GitHub từ chối lệnh mở hoặc đóng PR | Với HTTP 401, 403, 404 hoặc 422 ngoài giới hạn lượt gọi, worker dừng thử lại. Kiểm tra quyền tài khoản, hỗ trợ PR nháp và trạng thái PR trước khi chọn **Đồng bộ GitHub** để gửi lại |
| Đã từ chối, PR chưa đóng | Kiểm tra thay đổi nhánh, số PR, tài khoản worker và quyền owner. Nếu mất phản hồi sau khi yêu cầu đóng, kiểm tra trên GitHub rồi đồng bộ. PR cũ chưa rõ trạng thái sẽ chặn bản thay thế |
| GitHub giới hạn lượt gọi API | Chờ đến mốc hiển thị. Worker tôn trọng `Retry-After`, thời điểm đặt lại hạn mức hoặc tăng dần khoảng chờ từ 60 giây. Không cần bấm đồng bộ nhiều lần |
| Thiếu check hoặc review | Kiểm tra danh sách bắt buộc của run và đúng head. Chạy lại check hoặc review trên GitHub, rồi đồng bộ. Các job tham khảo không chặn |
| Đã merge nhưng chưa nghiệm thu | Kiểm tra owner, bằng chứng Docker, head, hai parent, cây Git và nhánh đích. Squash, rebase hay nhánh đã tiến tiếp cần đối chiếu thủ công. Không đánh dấu task hoàn tất bằng tay hoặc sửa ref trong DB |
| Worker dừng khi cập nhật mirror | Nếu ref đã tới đúng merge có biên nhận, worker đối chiếu lại dữ liệu nội bộ và hoàn tất giao dịch. Khi ref còn tại base và thao tác lỗi, worker nhả khóa sau khi xác minh để có thể kiểm tra lại |

Khôi phục đúng tài khoản đã ghim. Nếu không thể xác nhận có PR tương
ứng hoặc lịch sử đã thay đổi, giữ bằng chứng, đối chiếu với người phụ
trách repo và chuẩn bị một lượt kiểm thử mới từ nguồn đã xác minh.
Không dùng `factory recover` của lượt thực thi để ép nghiệm thu PR.

Nếu đã xác nhận PR được merge nhưng kết quả không đáp ứng điều kiện,
owner chọn **Không thể nghiệm thu merge này**, kiểm tra SHA, ghi lý do
và chọn **Kết thúc lượt, không nghiệm thu**. Lượt chuyển sang `rejected`,
task sang `failed`. Lưu audit và PR đã quan sát, giữ nguyên mirror và
GitHub. Đồng bộ bản nguồn đã đối chiếu qua một lượt mới phù hợp với chính
sách dự án trước khi tạo run GitHub khác. Không thể dùng thao tác này
khi worker đang cập nhật mirror.

Nếu GitHub merge trong lúc Factory đang từ chối, worker ghi nhận SHA
và ngừng yêu cầu đóng PR. Owner dùng cùng thao tác để ghi nhận kết quả.
Factory giữ nguyên lý do từ chối ban đầu và trạng thái của task, kể cả
khi đã có lượt sửa tiếp theo.

## Khi không rõ merge đã thành công

Lượt `accepting` có quyết định riêng và khóa tích hợp theo project. Khôi phục
kết nối tới Gitea của run. Sau thời gian lease, runner đọc lại PR và nhánh.
Khi đã ghi ý định gửi merge, runner không gửi lại yêu cầu merge. Nếu merge đã
xong đúng head, nó đối soát nhánh mirror và ghi nghiệm thu. Nếu PR thực sự
chưa merge, owner có thể yêu cầu rút quyết định từ chi tiết bàn giao. Runner
phải xác nhận PR đóng chưa merge đúng SHA và base cũ trước khi nhả khóa.
Không dùng `factory recover` để bỏ qua bước này. Xem thêm
[quy trình bàn giao](factory-delivery.md).

## Ma trận đã diễn tập ngày 23-12-2026

| Điểm dừng | Bằng chứng | Kết quả |
| --- | --- | --- |
| Commit DB bị từ chối và dừng ngay sau HTTP 202 | `test_recovery.py`, `test_restart.py` | HTTP 503 khi lỗi, sau 202 gửi lại trả cùng ID |
| Mất ACK commit sau khi claim | `test_recovery.py` | Không gọi receiver lần hai, fence ở tick tiếp theo |
| Heartbeat, job điều khiển và collector lỗi | `test_recovery.py` | Supervisor tiếp tục, lỗi không đưa tham số SQL lên HTTP |
| Receiver chưa có grant, sai phiên hoặc hết lease | `test_dispatch.py`, `test_assignments.py` | Không chạy prompt hoặc publish dưới quyền cũ |
| Cursor event rollback, lặp, thay inode | `test_acp_integration.py`, `test_usage_ingestion.py` | Replay không đếm trùng, nhận biết thiếu dữ liệu |
| Dừng worker giữa check ở project A | `test_restart.py` | A bị chặn, B tới review, CLI từ chối khi group còn sống |
| Mất phản hồi sau push và sau mở PR | `test_publish_recovery.py` | Giữ đúng branch, chỉ một PR, ngăn retry trước khi đối soát |
| Dừng quanh merge | `test_integration.py` | Đọc lại commit đã merge hoặc chờ rút quyết định có xác minh |
| Nhóm tiến trình đang thoát sau SIGTERM/SIGKILL | `test_runner_failures.py`, `test_live_factory.py` | Sau EPERM chỉ thử tín hiệu 0 trong tối đa hai giây. Giữ slot nếu vẫn bị từ chối hoặc nhóm còn tồn tại |
| Dừng worker sau grant Codex thật | `test_live_restart.py` | Với `auto_recover` bật và `gpt-6.2-sol`, giữ usage, không chạy lại lượt đã nhận và không tự nghiệm thu |

SQLite và MySQL 8.4 qua trên máy macOS ARM64. Dừng API và runner bằng SIGKILL
chỉ trên tiến trình thử. Các lỗi giao dịch và ranh giới gửi PR/merge dùng
fault injection tại bước tương ứng với Git, Gitea và CI Docker thật.
Trong ca trả phí riêng trên SQLite, run `d182d858008f48199ddaf043395fd8fb`,
attempt `39c4759e345b4118bf24478984cf8a45`, generation
`c0bfbf16bbcc4f9ca3cd9fe3cc955f22`, model `gpt-6.3-astra`. Sau SIGKILL,
receiver vẫn hoàn tất trên clone riêng. Đối soát nhập thêm 10 event, ghi
3 usage records tổng 49.318 token, không thay đổi repo nguồn và không tạo
attempt thứ hai. Gọi CLI lại không thay đổi số token. Không khẳng định host
mất điện, PID namespace khác hoặc model khác có cùng cách thoát tiến trình.

Ngày 27-12-2026, chạy lại trên SQLite riêng với `gpt-6.2-sol` và bật
`auto_recover`. Trong run `3963a483`, worker bị dừng sau khi cấp quyền
cho lượt `61b32234`. Worker mới giữ lượt ở `unknown` đến khi người vận
hành xác nhận tiến trình đã thoát. Lượt đó kết thúc ở `failed`, chưa có
commit được nghiệm thu. Factory ghi lại 14 sự kiện và 57.051 token từ
ba bản ghi. Gửi lại lệnh không tạo lượt thứ hai và không tính trùng token.
Đây là phép thử ngăn chạy trùng khi một phiên thật đã nhận việc.

```sh
uv run --project factory --locked pytest -c factory/pyproject.toml factory/tests/test_restart.py factory/tests/test_recovery.py factory/tests/test_reconcile.py
FACTORY_TEST_GITEA=1 uv run --project factory --locked pytest -c factory/pyproject.toml factory/tests/test_publish_recovery.py factory/tests/test_integration.py
# Opt-in, thực sự sử dụng token
FACTORY_LIVE_CODEX=1 uv run --project factory --locked pytest -c factory/pyproject.toml -s factory/tests/test_live_restart.py
```
