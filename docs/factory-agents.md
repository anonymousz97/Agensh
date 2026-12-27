# Chọn model theo vai trò và dự án

Mở **Agents & Models** sau khi chọn một dự án. **Agensh ACP** và **Codex exec**
dùng Codex. **Antigravity** dùng CLI `agy` trên worker, hỗ trợ nhiều tài khoản
qua `mgy`. Đăng nhập tại máy worker cho runtime muốn dùng.

## Antigravity và mgy

### Chọn một tài khoản cho mỗi run

1. Dùng tài khoản hệ điều hành chạy worker. Kiểm tra `agy --version` rồi
   `mgy list`. Đã thử trên macOS với Antigravity CLI 1.6.4 và mgy dùng
   thư mục HOME riêng cho mỗi profile. Nếu chưa đăng nhập, chạy
   `mgy ten-profile` trong terminal và hoàn tất đăng nhập. Kiểm tra bằng
   `mgy ten-profile models` và `mgy ten-profile usage`. Thay `ten-profile`
   bằng tên thực tế. Khi chỉ dùng agy, chạy `agy login` và `agy models`.
2. Quản trị viên khởi tạo Factory mở **Agents & Models → Antigravity**.
   Chọn **Xem model** dưới từng tài khoản để đối chiếu ID. Hạn mức là số
   còn lại cho cả tài khoản, kể cả sử dụng ngoài Factory. Nếu không đọc được
   `agy usage`, UI báo chưa có số đo. Worker dò khoảng ba phút một lần.
   Mất heartbeat từ 15 giây hoặc mẫu cũ từ sáu phút sẽ chặn chọn profile mới.
3. Trong **Giao việc → Tạo run**, chọn **Antigravity · agy / mgy**, chọn
   profile và một model. Chọn **Mirror nội bộ** để thử trên repo tin cậy.
   Bấm **Tạo run**, **Kiểm tra trước khi chạy**, rồi **Start run**.
   Giao task bằng **Giao vào run · Antigravity**. Chỉ quản trị viên được
   xem danh mục và gắn tài khoản. Operator của dự án có thể giao việc vào
   run đã gắn. Điều đó cho phép tiêu hạn mức của profile đã chọn.
4. Để chạy bằng hai tài khoản, tạo hai run với hai profile khác nhau.
   Cần hai slot worker, hai task độc lập, không bị chặn bởi quyền, giới hạn
   vai trò, ngân sách hoặc xung đột. Khi gặp lỗi, kiểm tra **Sessions**,
   **Logs** và quota trước khi thử lại. Retry cùng run vẫn dùng profile cũ.
   Factory không tự chuyển tài khoản hoặc chuyển sang Codex.
5. Mỗi run chốt một cặp profile và model dùng chung cho các vai trò. ID model
   đã gồm biến thể nếu có. Giữ vai trò, quyền, timeout, giới hạn token, quy tắc
   định tuyến, kiểm tra baseline, gợi ý đọc file, chỉ dẫn và skills. Bỏ model
   và effort Codex ghi riêng trên task nếu có. Dự phòng model và các tùy chọn
   dành riêng cho Codex không áp dụng. Run `auto` và giao ngoài run vẫn dùng
   Codex. Hãy tạo run mới nếu cần đổi model hoặc tài khoản.

### Worker và quyền riêng tư

- Đặt `FACTORY_AGY_BINARY` và `FACTORY_MGY_BINARY` thành đường dẫn tuyệt đối
  nếu worker có PATH khác terminal. Đặt `MULTIGRAVITY_PROFILES_DIR` khi mgy
  dùng thư mục riêng. Khởi động lại worker sau khi đổi môi trường. Bản
  Compose tiêu chuẩn chưa đóng gói agy, mgy hay Keychain của máy Mac.
- Factory chỉ gọi `mgy list` để tìm tối đa 32 tên hợp lệ. Tên dài 1–64 ký tự
  ASCII, bắt đầu bằng chữ, số hoặc gạch dưới, có thể chứa dấu chấm và
  gạch nối. Bỏ qua tên lệnh quản lý và thư mục profile dạng symlink.
  Không có mgy hoặc đặt `FACTORY_MGY_BINARY=""` sẽ cho phép chọn rõ
  `@default` của agy. Đặt `FACTORY_AGY_BINARY=""` để tắt dò và chạy agy.
- Worker chạy trực tiếp `agy --no-server` với HOME và USERPROFILE của
  profile đã khởi tạo. Tránh thay đổi liên kết và cấu hình Keychain do
  wrapper mgy tạo khi khởi động. Factory không đọc kho đăng nhập, không
  gửi thông tin xác thực về trình duyệt. Tên profile nằm trong cấu hình
  run và backup. Không đặt bí mật trong tên. Tên trỏ đến thư mục trên
  worker, vì vậy việc đăng nhập lại profile đó có thể thay đổi tài khoản.
- Mỗi lượt nhận một prompt qua stdin ở clone riêng. Worker bật sandbox,
  từ chối URL và MCP trong phiên, tắt lệnh slash. Vai trò chỉ đọc dùng
  chế độ plan, từ chối ghi file và chạy lệnh. Factory kiểm tra lại checkout
  trước bàn giao. Chỉ dùng repository và lệnh nghiệm thu tin cậy. Profile
  mgy có thể dùng chung lịch sử và cài đặt agy trên máy. Factory không
  dùng resume và không quét lịch sử cá nhân. Tệp sự kiện riêng trên máy
  worker có thể chứa dữ liệu nhạy cảm. Bảo vệ thư mục dữ liệu và backup.
- **Token burn** ghi provider `antigravity` với model đã xác nhận ở sự kiện
  init. CLI 1.6.4 trả input chưa cache và cache đọc riêng. Factory cộng
  hai trường thành input chuẩn, tính ngân sách bằng input chuẩn cộng
  output. Thinking đã nằm trong output. Không áp giá Codex cho agy.
  Xem [giao thức CLI](https://antigravity.google/docs/cli/headless/) và
  [quyền công cụ](https://antigravity.google/docs/cli/permissions/).

### API và kiểm thử thật

Đọc `antigravity.profiles` trong `GET /api/projects/{id}/agents` bằng tài
khoản quản trị. Tạo run bằng `POST /api/projects/{id}/runs` với ID có trong
`models` của profile. Ví dụ sau dùng tên minh họa.

```json
{
  "name": "Kiểm tra README",
  "runtime": "antigravity",
  "mgy_profile": "team-a",
  "model": "gemini-4-carbon-low",
  "delivery": "local",
  "workers": 1,
  "timeout": 300
}
```

Gửi `runtime: "antigravity"` và `run_id` khi dispatch. Kiểm thử dưới đây
tạo repo tạm và **tiêu quota thật** của hai profile. Chọn một ID model
cùng có trên cả hai tài khoản.

```bash
FACTORY_LIVE_ANTIGRAVITY=1 FACTORY_LIVE_MGY_PROFILES=team-a,team-b \
FACTORY_LIVE_AGY_MODEL=gemini-4-carbon-low \
uv run --locked --project factory python -m pytest -c factory/pyproject.toml \
  factory/tests/test_live_antigravity.py -qs
```

## Cấu hình Main và Helper

Với run bật [tự phục hồi](factory-recovery.md), Factory chờ công cụ,
model và quota của cấu hình được cấp. Lựa chọn dự phòng hợp lệ theo hồ
sơ có thể áp dụng khi giao lần đầu. Sau khi đã cấp lệnh, Factory không
đổi model hoặc profile mgy để vượt trạng thái chờ. Model bị quản trị viên
vô hiệu hóa vẫn bị chặn. Đối với Antigravity, cửa sổ quota được đối chiếu
theo profile và mã model hoặc nhóm model nhận diện được.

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

Một task có thể có nhiều lượt. Mỗi lượt có clone và bằng chứng riêng.
Factory cấp phiên riêng cho Main, Helper và Tester. Main không tự mở
các agent con bên trong Codex. Nếu Helper cần kết quả của Main, khai báo
phụ thuộc. Khi duyệt từng việc, Helper đợi nghiệm thu phần của Main.
Trong [kế hoạch tích hợp](factory-plans.md), Helper có thể nhận commit
đã qua kiểm thử và ghép tạm trước lần duyệt cuối.

### Cấu hình Tester độc lập

- Trong **Hồ sơ agent → Dự án**, chọn **Tester** và đặt model cho việc
  kiểm tra. Với Codex, giữ model của run ở **Kế thừa** để các vai trò
  có thể dùng model khác nhau. Model riêng của task chỉ áp dụng cho
  agent thực hiện task. Chọn model ở run sẽ ghi đè model của Tester.
- Khi giao Codex trực tiếp, bật **Thêm Tester · Dùng token**. Với run
  có agent, chọn quy trình trong **Tạo run**. Kiểm tra độc lập luôn
  dùng một phiên chỉ đọc, ngay cả khi hồ sơ Tester thông thường được
  phép sửa. Mỗi phiên đều tính vào ngân sách và giới hạn số phiên.
- Với Antigravity, phiên kiểm tra dùng model và profile của run. Tester
  có thể xem tệp nhưng không chạy được lệnh shell. Runner chạy riêng bộ
  kiểm tra tin cậy đã thiết lập cho dự án.
- Chọn Reviewer hay Tester không cấp quyền duyệt hoặc merge.
  Dự án bắt buộc PR vẫn cần chủ dự án độc lập theo
  [quy định bàn giao](factory-delivery.md).

## Khi nhiều cấu hình Codex cùng áp dụng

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
  cũ. Khi sửa theo phản hồi hoặc tiếp tục khắc phục kiểm thử trên cùng
  commit, Factory giữ hồ sơ đã giao cho người viết code và kiểm tra lại
  quyền cùng chính sách model. Khi tạo phiên Tester mới sau gián đoạn,
  Factory xét cấu hình Tester hiện tại. Chọn làm lại từ nhánh gốc để
  dùng cấu hình mới cho agent viết code.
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
`GET /api/projects/{id}/agents` trả `global`, `project`, `registry`, `antigravity` và các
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
`effort`. Gửi `agent: null` khi muốn xóa lựa chọn. Run Codex nhận `model` và
`effort` tùy chọn. Trên web, run mới dùng `auto`. API giữ mặc định
`agensh` nếu bỏ qua `runtime` để tương thích với client cũ.

Xem trước bằng `GET /api/projects/{id}/tasks/{task_id}/agent?run_id={run_id}`
hoặc thêm `with_agent=true&agent_run_id={run_id}` khi đọc `tasks/page`.
Bỏ ID run để xem trước Codex trực tiếp. Web gửi `agent_profile.revision`
trong trường `agent_revision` lúc dispatch. Server từ chối nếu kết quả
đã đổi trước khi lưu lệnh. Các trường định tuyến không thay thế kiểm tra
quyền, version task hay idempotency key.

Schema `0022` bổ sung hồ sơ, cấu hình task, reasoning của run và bản chụp
attempt. Schema `0023` thêm `runs.mgy_profile` có thể để trống đối với
run cũ. Schema `0024` thêm kế hoạch, bước thực hiện và lịch sử trao đổi
cho [việc lớn](factory-plans.md). Planner luôn được giao quyền chỉ đọc.
Trước khi nâng cấp, dừng API và worker, sao lưu bằng đúng phiên
bản đang chạy và kiểm tra archive. Nâng cấp cả web, API, worker và
`tasks/software_factory` cùng nhau, chạy `factory migrate` rồi kiểm tra
`/readyz`. Attempt cũ dùng cấu hình run cũ, lịch sử thiếu dữ liệu không
được gán thêm tên model. Khi khôi phục từ archive cũ, dùng đúng phiên
bản schema của archive để restore trước khi nâng cấp. Xem [hướng dẫn sao lưu](factory-backup.md).
