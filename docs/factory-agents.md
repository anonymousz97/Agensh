# Chọn model theo vai trò và dự án

Mở **Agents & Models** sau khi chọn một dự án. Worker cần đăng nhập
Codex để lấy danh sách model. Tab này dùng chung cho hai cách chạy
**Agensh ACP** và **Codex exec**. Cả hai đều gọi Codex. Các harness của
benchmark khác chưa được nối vào Factory.

## Cấu hình Main và Helper

1. Trong **Hồ sơ agent**, chọn **Toàn Factory**. Tài khoản quản trị ban đầu
   có thể sửa cấu hình này. Chọn **Cấu hình** ở dòng **Main Agent**, chọn
   một model trong danh sách và mức reasoning phù hợp. Lưu hồ sơ.
2. Cấu hình **Helper** với model và giới hạn riêng. Có thể chọn **Chỉ đọc**
   để nhận báo cáo trong run nội bộ. Chọn **Đọc và sửa** khi cần thay đổi
   mã. Dòng **Mọi vai trò** đặt giá trị chung cho phạm vi đang xem.
3. Chuyển sang **Dự án** để đặt ngoại lệ cho repo đang chọn. Ví dụ, owner
   của Camera AI có thể đổi model cho Main và giữ nguyên Helper. Mỗi trường
   trống kế thừa riêng. **Đặt lại về kế thừa** xóa cấu hình của một dòng.
4. Trong **Giao việc**, tạo run với runtime **Theo vai trò**, để model và
   reasoning ở **Kế thừa**. Chọn ít nhất hai worker nếu cần chạy song song
   và host còn slot. Tạo một task cho Main, một task cho Helper, rồi giao
   cả hai vào run. Có thể xếp hàng trước khi Start.
5. Xem **Dự kiến** trên từng task trước khi giao. Mở **Sessions** và
   chi tiết attempt để so sánh model đã giao với model ghi nhận, nguồn
   cấu hình, quyền trên repo và phiên bản hồ sơ.

Mỗi task được giao tạo một attempt có clone, session, kiểm tra và kết quả
riêng. Main và Helper là hai vai trò do Factory theo dõi. Main không tự mở
các agent con bên trong Codex. Nếu Helper cần xem kết quả của Main, khai báo
phụ thuộc, nghiệm thu phần của Main rồi mới giao phần của Helper. Đặt vai
trò Reviewer không cấp quyền duyệt hay merge. Dự án bắt buộc PR vẫn cần
reviewer độc lập theo [quy định bàn giao](factory-delivery.md).

## Khi nhiều cấu hình cùng áp dụng

- Vai trò trên task được ưu tiên. Nếu chọn **Tự động**, Factory xét quy
  tắc dự án từ trên xuống, sau đó xét quy tắc chung. Một quy tắc có thể
  lọc theo loại việc, độ phức tạp hoặc cả hai. Điều kiện đầu tiên khớp
  quyết định vai trò. Nếu không có quy tắc khớp thì dùng Main Agent.
- Model và reasoning được chọn **độc lập theo từng trường**. Thứ tự từ
  ưu tiên cao đến thấp là task, run, vai trò của dự án, mọi vai trò của
  dự án, vai trò của Factory, mọi vai trò của Factory, mặc định runtime.
  Chọn một model cho run sẽ thay lựa chọn model của mọi vai trò trong run
  trừ những task có model riêng.
- Runtime `auto` lấy theo hồ sơ, mặc định dùng Agensh ACP. Run đã đặt
  `codex` hoặc `agensh` giữ nguyên runtime. Giao trực tiếp ngoài run luôn
  dùng Codex exec. `checks` và `sync` không chạy agent.
- Hồ sơ được chốt lúc giao, kể cả khi run chưa Start. Nếu worker công bố
  đúng một model mặc định trong danh sách còn hạn, Factory lưu cả ID đó
  cho task kế thừa. Khi chưa xác định được ID và không có model nào bị
  tạm khóa, runtime tự chọn. Đổi cấu hình không sửa attempt đang chờ
  hoặc đang chạy. Gửi lại cùng lệnh trả về attempt
  cũ. Retry có chủ đích tạo attempt mới theo cấu hình tại lúc retry.
- Tab **Model Registry** hiển thị danh sách do worker đọc từ
  `model/list` sau khi xác nhận Codex. Tín hiệu worker phải mới dưới
  15 giây và kết quả dò dưới 90 giây. Danh sách chỉ là thông tin worker
  công bố. Lượt chạy có thể gặp giới hạn tài khoản hoặc được provider
  đổi model. Codex exec có thể chỉ báo token. Khi đó tên model thực tế
  và chi phí chưa xác định. Đơn giá lấy từ `factory add-price` với
  `--provider codex` và đúng ID model, theo từng triệu token.

## Giới hạn và dự phòng

| Thiết lập | Hiệu lực |
| --- | --- |
| Model dự phòng | Chọn một model khác trước khi giao nếu model chính bị quản trị viên tạm khóa hoặc vắng trong danh sách còn hạn. Model dự phòng phải có trong danh sách, được mở và hỗ trợ mức reasoning đã chọn. |
| Chưa có danh sách | Cho phép cấu hình ID thủ công. Không tự suy ra model khác từ dữ liệu cũ. Khi đã khóa model mà không thể xác định mặc định, cần chọn rõ ID được phép. |
| Quyền trên repo | Sandbox của agent chỉ đọc hoặc sửa trong checkout riêng. Nếu lượt chỉ đọc đổi HEAD hoặc làm bẩn Git, worker từ chối bàn giao. Chế độ chỉ đọc không tạo PR. |
| Số lượt song song | Giới hạn chung cho cùng vai trò trong cùng dự án, kể cả qua nhiều run. Slot host, giới hạn dự án và run luôn áp dụng. Giá trị 0 bỏ giới hạn riêng. |
| Token tối đa mỗi lượt | Ngưỡng mềm cho một attempt. Worker yêu cầu dừng khi đo được đủ input cộng output. Không cộng lại cache hoặc reasoning và không tính final evaluation. Có thể vượt ngưỡng nếu telemetry trễ hoặc thiếu. Giá trị 0 bỏ ngưỡng riêng. |
| Timeout agent | Tính theo giây cho tiến trình agent, lấy mức nhỏ hơn với timeout run hoặc host. ACP có thêm thời gian thu hồi tiến trình. Lệnh nghiệm thu giữ timeout ban đầu. |
| Chỉ dẫn và skills | Nội dung trong prompt của vai trò. Các hướng dẫn có sẵn bao gồm lập kế hoạch, review, kiểm thử, tài liệu và đo hiệu năng. Chúng không cấp công cụ, quyền ghi hay quyền nghiệm thu. |

Tạm khóa model là thao tác toàn Factory cho các lần giao mới. Khi nhà
cung cấp báo hết quota trong lúc thực thi, kiểm tra session, thay cấu hình
hoặc tạm khóa model rồi chủ động retry khi phù hợp. Hệ thống không phát
lại lượt gọi có thể đã sửa file hay tiêu token. Đổi model không bỏ qua
ngân sách của dự án. Chỉ chạy repo và lệnh nghiệm thu tin cậy. Với run nội
bộ, lệnh nghiệm thu có quyền của tài khoản worker kể cả khi agent chỉ đọc.

## Tối ưu token

Mở **Hồ sơ agent → Cấu hình → Tối ưu token**. Có thể tắt các tích hợp
không dùng, gợi ý vị trí mã, đặt dung lượng mỗi kết quả công cụ, kiểm tra
mã gốc trước khi gọi model và cảnh báo lệnh lặp hoặc phiên chưa ghi nhận
chỉnh sửa. Xem [cách cấu hình và đo trên từng task](factory-token-optimization.md).

## API và nâng cấp

Dùng cookie đăng nhập và header `X-Factory-Request: 1` với lệnh ghi.
`GET /api/projects/{id}/agents` trả `global`, `project`, `registry` và các
giá trị cho phép. Chỉ quản trị viên Factory được ghi `PUT /api/agents`.
Owner ghi `PUT /api/projects/{id}/agents`. Mỗi PUT thay trọn cấu hình
trong phạm vi đó. Đọc cấu hình trước, giữ các trường muốn kế thừa trong
những hồ sơ khác, và gửi lại đúng `version`. Lỗi 409 khi có người đã
cập nhật. Mỗi phiên bản giữ thời gian và người lưu. Chỉ dẫn được chuyển
cho agent và lưu trong DB cùng bản sao lưu. Không nhập bí mật.

Ví dụ cho dự án chưa từng cấu hình. Thay ID minh họa bằng ID từ registry.

```json
{
  "version": 0,
  "profiles": {
    "main": {"model": "main-model-id", "effort": "high"},
    "helper": {
      "model": "helper-model-id",
      "effort": "low",
      "runtime": "codex",
      "permissions": "read-only",
      "max_concurrency": 2,
      "token_limit": 100000,
      "timeout": 180,
      "skills": ["review"]
    }
  },
  "rules": [{"kind": "review", "complexity": "simple", "role": "helper"}]
}
```

Task nhận đối tượng `agent` gồm `role`, `kind`, `complexity`, `model`,
`effort`. Gửi `agent: null` khi muốn xóa lựa chọn. Run nhận `model` và
`effort` tùy chọn. Trên web, run mới dùng `auto`. API giữ mặc định
`agensh` nếu bỏ qua `runtime` để tương thích với client cũ.

Xem trước bằng `GET /api/projects/{id}/tasks/{task_id}/agent?run_id={run_id}`
hoặc thêm `with_agent=true&agent_run_id={run_id}` khi đọc `tasks/page`.
Bỏ ID run để xem trước Codex trực tiếp. Web gửi `agent_profile.revision`
trong trường `agent_revision` lúc dispatch. Server từ chối nếu kết quả
đã đổi trước khi lưu lệnh. Các trường định tuyến không thay thế kiểm tra
quyền, version task hay idempotency key.

Schema `0022` bổ sung hồ sơ, cấu hình task, reasoning của run và bản chụp
attempt. Trước khi nâng cấp, dừng API và worker, sao lưu bằng đúng phiên
bản đang chạy và kiểm tra archive. Nâng cấp cả web, API, worker và
`tasks/software_factory` cùng nhau, chạy `factory migrate` rồi kiểm tra
`/readyz`. Attempt cũ dùng cấu hình run cũ, lịch sử thiếu dữ liệu không
được gán thêm tên model. Khi khôi phục từ archive `0021`, dùng bản
`0021` để restore trước khi nâng cấp. Xem [hướng dẫn sao lưu](factory-backup.md).
