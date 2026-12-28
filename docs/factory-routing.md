# Chọn run theo quỹ token

Tính năng này do chủ dự án bật cho từng nhóm [Project Run](../factory/README.md).
Một quỹ giới hạn token và số slot dùng chung trong **một dự án**. Người giao
việc xem đề xuất và xác nhận từng lần. Run chưa gắn quỹ và cách giao việc
hiện có giữ nguyên. Factory không tạo tài khoản, mua thêm quota hoặc chuyển
lệnh đã giao sang một nhà cung cấp khác.

## Thiết lập và giao việc

1. Tạo các run dùng agent trong **Giao việc**. Ví dụ, chuẩn bị một run Agensh
   ACP và một run Antigravity dùng đúng profile đã được quản trị viên chọn.
   Chỉ dùng repo, lệnh và tài khoản mà dự án được phép sử dụng. Xem
   [cấu hình vai trò và tài khoản](factory-agents.md). Kiểm tra trước khi
   chạy, rồi khởi động các run muốn đề xuất.
2. Chủ dự án mở **Agents & Models → Quỹ token → Tạo quỹ**. Đặt tên, trần
   token, mức giữ chỗ tối thiểu mỗi lượt và số slot tối đa. Thêm 1–12 run.
   Dùng **Lên** và **Xuống** để sắp thứ tự ưu tiên. Có thể giới hạn từng
   lựa chọn theo vai trò, loại việc, độ phức tạp. Mọi điều kiện đã chọn
   phải cùng khớp. Nhập lý do và lưu. Một dự án có tối đa 32 quỹ.
3. Trong **Giao việc**, chọn **Chọn run theo quỹ** ở công việc độc lập
   cần giao. Chọn quỹ. Xem vai trò, model, quyền, Tester nếu có, SHA gốc,
   quy trình, đích bàn giao, token sẽ giữ và lý do bỏ qua từng run. Nếu lựa
   chọn đầu không đáp ứng, Factory đề xuất run hợp lệ đầu tiên tiếp theo
   trong danh sách chủ dự án đã duyệt.
4. Dùng **Xác nhận giao · Dùng token** khi đồng ý. Nếu cấu hình, công việc,
   SHA hoặc kết quả chọn đã đổi, dùng **Kiểm tra lại** và xem lại đề xuất.
   Không có run phù hợp thì chưa thể xác nhận. Mở **Xem attempt → Lý do
   chọn run** để xem quyết định đã lưu, kể cả sau khi chính sách đổi.
5. Theo dõi trong **Quỹ token**, **Sessions** và **Token burn**. Khi cần
   tạm ngừng cấp lượt mới, chọn **Sửa quỹ → Tạm dừng cấp việc từ quỹ**.
   Lệnh đã vào hàng đợi giữ nguyên lựa chọn. Lượt đang chạy có thể hoàn tất.
   Muốn dừng hẳn, dùng lệnh huỷ lượt hoặc dừng run hiện có.

Chỉ thêm run chưa gắn quỹ sau khi đã xử lý các lượt `queued`, `running`,
`unknown`. Mỗi run chỉ gắn được một quỹ. Lượt đã kết thúc trước khi gắn
quỹ vẫn nằm trong sổ token cũ và không hồi tố vào quỹ. **Bỏ đề xuất** chỉ
loại run khỏi danh sách chọn tự động. Mọi lượt agent tiếp theo trong run đó
vẫn bị giới hạn, kể cả khi giao thủ công, lập kế hoạch, chạy Tester, sửa lỗi,
thử lại hay phục hồi. Muốn dùng quỹ khác cần tạo run mới. Các bước chỉ chạy
`checks` hoặc `sync` không dùng slot của quỹ. Chúng vẫn dùng slot của worker.

## Cách chọn và giới hạn

- Vai trò chọn trên task có ưu tiên cao nhất. Sau đó xét quy tắc dự án,
  quy tắc Factory và vai trò mặc định. Hồ sơ hiện có quyết định quyền,
  runtime cho run `auto`, timeout và các giới hạn. Model hoặc effort Codex
  ghi rõ trên task không chuyển sang Antigravity. Chọn theo quỹ không
  thay model đã chốt trên task hay run. Model dự phòng trong hồ sơ chỉ
  được đề xuất nếu đã cấu hình, được phép và worker xác nhận có thể dùng.
- Các phương án trong cùng danh sách phải khớp quy trình, tùy chọn tự phục
  hồi, lệnh chuẩn bị, lệnh nghiệm thu, [Affected CI](factory-affected-ci.md),
  [nghiệm thu theo tiêu chí](factory-product-acceptance.md) và
  [đích bàn giao](factory-delivery.md).
  Với GitHub, so cả repo, nhánh đích, chế độ draft và các kiểm tra bắt buộc.
  Chọn run không thay thế CI, Tester, review hay quyết định tích hợp.
- Chỉ đề xuất run đang chạy, còn thời gian, đúng chính sách và có sức chứa.
  Factory kiểm tra phụ thuộc, SHA của mirror, giới hạn vai trò, các slot,
  ngân sách máy, dự án, run và quỹ. Hàng đợi trong quỹ cũng được tính vào
  dự báo để tránh cùng lúc hứa chỗ cho nhiều việc. Xem đề xuất không giữ
  slot. Quyết định cấp slot cuối cùng do worker kiểm tra lại.
- Cần heartbeat và danh mục còn mới cùng xác nhận quota dương. Với Codex,
  worker cần `ordinaryUsageAllowed` đúng. Với Antigravity, các cửa sổ khớp
  model hoặc nhóm của đúng profile phải còn quota. Việc thiếu mẫu sau khi
  nhà cung cấp từ chối không chứng minh quota đã được cấp lại. Nếu quota
  tuần của một nhóm đã hết, một số đo dương của ngày không bỏ chặn các
  run khác dùng chung profile và nhóm đó. Cần mẫu tuần mới dương. Nếu CLI
  không cung cấp thông tin này, run có quỹ sẽ tiếp tục chờ. Quỹ nội bộ
  không phản ánh đầy đủ token đã dùng ngoài Factory hoặc ở dự án khác.
- Sau khi giao, nếu quota giảm hoặc model tạm thiếu, lệnh có thể chờ tại
  run đã chọn. Worker kiểm tra lại quyền, model và quỹ trước khi khởi chạy.
  Khi chính sách cấm chạy, xử lý lượt bị huỷ hoặc lỗi theo
  [quy trình phục hồi](factory-recovery.md). Factory không tự phát lại
  lượt đã bắt đầu. Tự phục hồi trước bàn giao vẫn tạo lệnh và thế hệ mới
  theo quy tắc hiện có.
- Chế độ đề xuất dành cho task độc lập chưa có lượt đang phụ trách.
  Kế hoạch, Tester, sửa lỗi và phục hồi tiếp tục theo run của chuỗi.
  Dự án có thể giao thủ công vào run khác được phép sử dụng. Đặt thêm
  ngân sách dự án hoặc Factory nếu cần giới hạn toàn bộ công việc.

## Đọc số dư và đối soát

Trần quỹ là **trần mềm**, tích lũy từ lúc gắn từng run. Không tự đặt lại
theo ngày hay theo cửa sổ quota nhà cung cấp. Chủ dự án có thể điều chỉnh
trần kèm lý do. Mỗi lần cấp slot, worker giữ giá trị lớn nhất trong ba
mức giữ chỗ của dự án, run và quỹ. Worker ghi nhận quyền giữ chỗ cùng
giao dịch nhận việc. Số đo là tổng input chuẩn và output của đúng dự án,
run, lượt và thế hệ. Không cộng lại cache, reasoning hoặc phần đánh giá
cuối của proxy. Đo lại cùng sự kiện không trừ token lần nữa.

Ví dụ quỹ 1.000 token giữ 600 token cho một lượt. Khi đo được 210 input
và 45 output, kể cả 170 input từ cache, quỹ ghi 255 đã dùng, giữ tiếp 345
và còn 400 để cấp. Nếu lượt kết thúc với đủ số đo này, quỹ còn 745.
Nếu đo được mức dùng chạm trần, worker yêu cầu dừng. Lệnh đã gửi có thể
tiêu thêm token trước khi worker nhận đủ số đo và dừng được tiến trình.

| Dấu hiệu | Cách xử lý |
| --- | --- |
| `pool_capacity`, `pool_queued` | Đợi lượt đang giữ slot hoặc đang xếp hàng. Xem cả các run dùng chung quỹ. |
| `pool_budget` | Kiểm tra phần đã đo, đang giữ chỗ và chưa xác nhận. Khi cần, chủ dự án sửa trần hoặc mức giữ cho lượt mới. |
| `quota_unknown`, `provider_check`, `harness_unavailable` | Kiểm tra đăng nhập, heartbeat và mẫu quota mới ở worker. Không lấy số dư quỹ làm bằng chứng nhà cung cấp cho phép chạy. |
| `quota_exhausted` | Đợi xác nhận quota mới. Với task chưa giao, có thể xem lại run dự phòng đã duyệt. |
| `unknown` | Slot và phần chưa tiêu vẫn được giữ qua lần khởi động lại. Xác minh tiến trình đã dừng rồi xử lý trong luồng phục hồi. |
| `pool_metering` | Xác minh số đo thiếu hoặc lỗi. Quỹ ngừng cấp thêm việc cho tới khi lượt dừng và được đối soát hoặc số đo đầy đủ trở lại. |

Khi chắc chắn chưa khởi chạy agent, phần chưa tiêu được trả lại sau khi
lượt kết thúc. Nếu lệnh có thể đã gửi nhưng thiếu số đo, quỹ giữ lại phần
chênh giữa mức đã giữ và số đã đo. Sau khi xác minh lượt đã dừng và kiểm
tra log với nhà cung cấp, chủ dự án chọn **Đối soát** và ghi lý do để cho
phép cấp việc tiếp. Đối soát vẫn trừ tối thiểu số token đã giữ cho lượt
đó. Dấu **—** nghĩa là chưa đo được. Một số đo từng phần luôn đi kèm cảnh
báo. Không nhập thông tin đăng nhập vào tên quỹ hoặc lý do.

## API và kiểm tra

Các đường dẫn dưới đây dùng tiền tố `/api/projects/{project_id}`, phiên
đăng nhập hiện có và header `X-Factory-Request: 1` cho lệnh ghi. Thành viên
dự án có quyền đọc. Operator và chủ dự án có thể xác nhận giao. Chỉ chủ dự
án có quyền cấu hình quỹ và đối soát.

- `GET /routing` trả về quỹ, số dư, các lượt cần đối soát, tối đa 100 run
  agent gần đây cùng mọi run đang được đề xuất. `?summary=true` chỉ lấy ID
  và tên quỹ.
- `PUT /routing` tạo quỹ với `version` bằng 0. Khi sửa, gửi thêm `id`,
  `version` hiện tại và toàn bộ chính sách. Ví dụ dưới đây dùng ID minh hoạ.

```json
{
  "version": 0,
  "name": "Nhóm bảo trì",
  "token_limit": 180000,
  "reservation_tokens": 30000,
  "max_workers": 2,
  "paused": false,
  "rules": [
    {"run_id": "11111111111111111111111111111111", "kind": "bugfix"},
    {"run_id": "22222222222222222222222222222222", "role": "developer"}
  ],
  "reason": "Duyệt hai run cho đợt bảo trì"
}
```

- `GET /tasks/{task_id}/route?pool_id={id}` trả `selected`, danh sách
  `candidates` theo ưu tiên, lý do từng lựa chọn, SHA và `revision`.
- `POST /tasks/{task_id}/route` nhận `pool_id`, `version` của task,
  `revision`, `expected_base_sha` lấy từ `base_sha` vừa xem và một
  `idempotency_key` ổn định. HTTP 202 trả attempt đã ghi hàng đợi. Nếu
  mất phản hồi, gửi lại cùng nội dung và tài khoản để đọc đúng lượt đó.
  Khi HTTP 409, kiểm tra thay đổi và xung đột trước khi giao lại.
- `POST /routing/{pool_id}/acknowledge` nhận `attempt_id`, `generation`
  lấy từ danh sách `unresolved` và `reason`. Nhật ký lưu `routing.updated`,
  `routing.selected` và `routing.metering_acknowledged`.

Cập nhật cả API và worker khi nâng schema. [Sao lưu và phục hồi](factory-backup.md)
giữ chính sách, quyết định và các lượt giữ chỗ. Migration từ chối hạ cấp khi
đã có quỹ. Có thể chạy các bài kiểm tra riêng với dữ liệu dùng một lần,
CLI giả và Chromium đã cài trong môi trường phát triển.

```bash
cd factory
uv run --locked pytest -c pyproject.toml -q tests/test_routing.py tests/test_quota.py
npm --prefix web run build
FACTORY_LIVE_CODEX=0 npm --prefix web run test:e2e -- routing.spec.ts
```
