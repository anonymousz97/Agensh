# Giảm token cho từng dự án và vai trò

Mục tiêu là giảm mức tiêu thụ cho một task đã được nghiệm thu. So sánh cùng
một commit gốc, yêu cầu, bộ kiểm tra và tiêu chuẩn review. Đối chiếu cả
thời gian và số lần phải làm lại.

## Cấu hình trên giao diện

1. Chọn dự án rồi mở **Agents & Models → Hồ sơ agent → Dự án**. Bấm
   **Cấu hình** ở vai trò muốn thử. Quản trị viên có thể đặt mặc định trong
   **Toàn Factory**. Có thể thử trước trên một Helper.
2. Giữ model cho Main phù hợp với việc khó. Với Helper làm test nhỏ,
   chọn model và mức reasoning đã kiểm chứng trong **Model Registry**.
   Chọn **Theo vai trò** khi tạo run và để model, reasoning của run và task
   ở **Kế thừa**. Xem trước hồ sơ lúc giao và đối chiếu model ghi nhận
   ở chi tiết lượt. Xem [thứ tự ưu tiên và định tuyến](factory-agents.md).
3. Ở **Tối ưu token**, chỉ bật các tùy chọn phù hợp. Bấm **Lưu hồ sơ**.
   Mỗi trường kế thừa riêng. Giá trị tắt và số 0 ghi đè cấp cha.
   Lượt đã giao giữ cấu hình đã chụp. Check thuần và đồng bộ Git không gọi model.
4. Dùng **Token burn** để xem kết quả. Muốn hoàn tác, chọn **Kế thừa** hoặc
   tắt từng trường, lưu lại và kiểm tra hồ sơ của lần giao tiếp theo.

### Chọn theo loại việc

| Trường hồ sơ | Cách dùng |
| --- | --- |
| `compact_tools` | Tắt Apps, plugin và tìm kiếm web của Codex trong phiên. Thử trước cho task chỉ dùng file và lệnh ở repo. Giữ nguyên nếu công việc cần tích hợp hoặc kỹ năng của plugin. |
| `targeted_reads` | Khuyến khích đọc theo phạm vi, gộp truy vấn độc lập, kiểm tra phần bị cắt. Ghi rõ đường dẫn từ gốc repo và tên hàm trong task để nhận gợi ý vị trí. |
| `tool_output_token_limit` | 0 dùng cấu hình mặc định của Codex. Giá trị 512–100.000 giới hạn từng kết quả công cụ đưa vào lịch sử. Mức thấp có thể cắt log test và diff làm tăng lượt đọc. `token_limit` là ngưỡng mềm riêng cho tổng token mỗi lượt. |
| `baseline_checks` | Chạy bộ lệnh nghiệm thu trên mã gốc trước khi gọi model. Chỉ bật khi bộ lệnh này dự kiến đạt trên mã gốc. |
| `detect_repeated_actions` | Cảnh báo một lần sau 3 lệnh liên tiếp giống nhau với cùng thư mục nếu có, cùng output và mã thoát. |
| `no_progress_warning` | Cảnh báo một lần sau 12 lệnh shell chưa ghi nhận sự kiện sửa file thành công. Chỉ áp dụng cho quyền sửa. |

Mọi tùy chọn trên mặc định tắt hoặc bằng 0. Factory giữ nguyên sandbox,
quyền, chỉ dẫn trong repo và bước nghiệm thu. Tắt tích hợp chỉ thay đổi
cờ của tiến trình, không sửa cấu hình cá nhân và không chặn mạng. Máy chủ
MCP khai báo riêng vẫn theo cấu hình của worker và runtime. Codex exec
của Factory vốn chạy với `--ignore-user-config`. Xem
[tham chiếu cấu hình Codex](https://learn.chatgpt.com/docs/config-file/config-reference).

**Gợi ý vị trí** chỉ dùng đường dẫn hiện diện trong yêu cầu tại SHA gốc.
Factory tra tối đa 6 đường dẫn Python, JS/TS, Go hoặc Rust dạng thông thường.
Mỗi Git blob không quá 160 KiB, chỉ lấy tên khai báo được nhắc và số dòng
cùng vài đường dẫn AGENTS.md liên quan. Gợi ý có thể thiếu hoặc không khớp
sau khi sửa. Agent vẫn cần đọc chỉ dẫn và kiểm tra phạm vi thay đổi.

**Kiểm tra trước** dùng lệnh của run hoặc của dự án nếu giao riêng. Với
repo cục bộ, lệnh chạy trên bản sao riêng và phải để checkout sạch.
Với PR Gitea, lệnh chạy trên bản xuất của commit trong CI cách ly như khi
nghiệm thu. Lệnh thiếu, lỗi hoặc làm bẩn checkout cục bộ khiến lượt thất
bại trước khi gọi model. Xem lỗi và log riêng `baseline-N.log` trên worker.
Tính thêm thời gian chạy kiểm tra khi đặt timeout. Nếu sửa test đỏ hoặc
lệnh cần file sắp được tạo, tắt kiểm tra trước ở vai trò phù hợp. Kiểm tra
sau khi sửa và duyệt đúng commit vẫn bắt buộc để nghiệm thu thay đổi.

**Cảnh báo** phụ thuộc vào sự kiện Codex gửi. Sửa qua shell có thể không
phát sinh sự kiện sửa file. Trong **Token burn**, bấm **Mở lượt** để kiểm
tra phiên và quyết định có hủy hay không. Hệ thống chỉ lưu mã cảnh báo và
liên kết với lượt. Phần so sánh lệnh dùng dấu băm trong bộ nhớ, không đưa
lệnh hoặc nội dung kết quả vào cảnh báo.

## Cách đọc số liệu

- Ngân sách nhóm bằng input cộng output và tách phần đánh giá cuối. Cache
  nằm trong input, reasoning có thể nằm trong output. Giảm credit chưa
  chắc giảm token hoặc thời gian. Tỷ lệ cache là tổng input đọc từ cache
  chia tổng input của các bản ghi có báo bộ đếm này. Input chưa cache dùng
  cùng tập bản ghi. Số 0 có nghĩa là đã đo được 0. Dấu gạch ngang là thiếu
  dữ liệu hoặc không có mẫu phù hợp.
- **Token / task đã duyệt** chia tổng token nhóm trong bộ lọc cho số task
  có lượt đã duyệt và có số đo trong đó. Tính cả chi phí lượt lỗi, hủy và
  thử lại. Lượt thử lại được xác định theo lịch sử giao agent của cùng task,
  kể cả ở run khác. Các nhóm có thể trùng nhau. Thời gian trung bình lấy
  toàn bộ thời lượng mỗi lượt đã kết thúc có số đo trong bộ lọc, mỗi lượt một lần.
- Nếu dữ liệu nhóm thiếu hoặc không gắn đủ với lượt, Factory ẩn bình quân
  token và chi phí. Tổng có thể chỉ phản ánh phần đo được. Bình quân tiền
  cần đủ đơn giá đã gắn theo phiên bản trong cùng một loại tiền.
- Credit là ước tính theo [bảng giá Codex Standard](https://learn.chatgpt.com/docs/pricing)
  ngày 25/12/2026. Số credit trên một triệu token input chưa cache, input
  đọc cache và output lần lượt là 200, 10, 1.000 cho GPT-6.3 Astra và
  50, 2,5, 250 cho GPT-6.2 Sol. Chỉ dùng provider Codex, tên model ghi nhận
  và bộ đếm cache đầy đủ. Codex exec có thể không trả model. Khi thiếu,
  bảng vẫn hiện token và số bản ghi quy đổi được. Hóa đơn và hạn mức
  thuê bao có thể khác.
- Tối đa 5 mục mỗi bảng xếp hạng và 10 tín hiệu gần nhất. Bỏ lọc run và
  lượt để so sánh các dự án tài khoản được xem trong cùng khoảng thời gian.
  Khi đủ số đo và tốc độ trong 5 phút gần đây cho thấy dự án hoặc run
  đang chọn có thể chạm trần trong 5 phút tiếp theo, giao diện cảnh báo.
  Dự báo chưa trừ phần giữ chỗ và không thay đổi cách cấp việc.

## API và ví dụ

Đọc và cập nhật hồ sơ theo [hợp đồng Agents & Models](factory-agents.md#api-và-nâng-cấp).
Ví dụ phần bổ sung vào `profiles.helper` cho một repo có bộ test chạy được
trên commit gốc. Giữ các trường khác và phiên bản khi PUT vì API thay cả cấu hình.

```json
{
  "compact_tools": true,
  "targeted_reads": true,
  "tool_output_token_limit": 0,
  "baseline_checks": true,
  "detect_repeated_actions": true,
  "no_progress_warning": true
}
```

Gọi `GET /api/projects/{id}/usage?include_efficiency=true`. Có thể thêm
`run_id`, `attempt_id`, `window_minutes` từ 0 đến 10.080. Giá trị 0 lấy
toàn bộ lịch sử. Đọc `efficiency` cùng `coverage`, `missing_usage` và
`partial_attempts`. Nếu bỏ cờ, cấu trúc usage cũ được giữ nguyên.
Nâng cấp web, API, worker và `tasks/software_factory` cùng bản. Các trường
tối ưu dùng snapshot JSON có từ schema 0022. Với Antigravity, dùng schema 0023
và xem [quy tắc tính cache, model và hạn mức theo profile](factory-agents.md#antigravity-và-mgy).

## Mức tự chủ và chi phí theo mục tiêu

**Tiến độ** và **Token burn** dùng cùng nhóm tối đa 200 mục tiêu có
hoạt động agent gần nhất trong dự án hoặc run đang chọn. Một kế hoạch
gồm Planner và tất cả các bước chỉ chiếm một dòng. Một task giao riêng
có agent cũng chiếm một dòng. Đồng bộ Git và task chỉ chạy lệnh được
loại khỏi mẫu. Để xem chi phí theo mục tiêu, chọn toàn kỳ và bỏ bộ lọc
theo attempt.

| Chỉ số | Cách đọc |
| --- | --- |
| Tự đến bước duyệt | Số mục tiêu đã nghiệm thu hoặc đang chờ duyệt cuối mà không hỏi hoặc cần trợ giúp, chia cho tổng đã nghiệm thu, chờ duyệt cuối và bị chặn |
| Tự chủ trong số đã nghiệm thu | Cùng tiêu chí, chỉ xét các mục tiêu đã nghiệm thu |
| Cần trợ giúp | Gồm câu trả lời, thao tác đóng câu hỏi, đối soát thủ công, giao lại, tiếp tục kế hoạch bị chặn và các quyết định nghiệm thu trung gian. Mỗi lần gia hạn thành công chỉ tính cho mục tiêu có lượt giao cả trước và sau mốc đó trong cùng run. Bỏ qua duyệt kế hoạch ban đầu và duyệt cuối |
| Tự sửa | Lượt agent đã nhận yêu cầu sửa tự động từ lỗi kiểm thử hoặc phản hồi Tester. Tách riêng việc giao lại trước biên nhận và lượt do người dùng chỉ dẫn |
| Token | Tổng đầu vào và đầu ra đo được của Planner, tác giả, Tester và các lần sửa. Cache đã nằm trong đầu vào. Dấu * cho biết còn thiếu dữ liệu |

Đang xử lý, đang chờ duyệt đề xuất và đã bỏ đề xuất được tách riêng.
Tỷ lệ có thể đổi sau khi trả lại bản giao cho agent hoặc khi bổ sung
chứng cứ. Không thể suy ra kết quả nghiệm thu từ một lượt kiểm thử xanh.

## Dự báo trước khi giao

**Giao việc lớn** dùng số liệu đã đo ở chính dự án này. Trước khi có đề
xuất, xem trung vị của các kế hoạch đã đến bước duyệt và có đầy đủ dữ
liệu. Khi biết số bước, dự báo phần cần thêm bằng trung vị chi phí mỗi
bước nhân với số bước thực hiện, kể cả bước tích hợp nếu có. Tổng cộng
phần Planner đã dùng đúng một lần. Ví dụ, với ba bước, trung vị 80.000
token mỗi bước và Planner đã dùng 30.000, phần cần thêm là 240.000
và tổng dự kiến là 270.000 token.

Mỗi tập mẫu ưu tiên cùng provider, quy trình và model đã chọn ở run.
Nếu chưa có, lần lượt xét cùng quy trình và cùng provider. P90 chỉ xuất
hiện từ năm mẫu. Khi nhân P90 mỗi bước với số bước, đó là mốc tham khảo
cho kế hoạch. Lịch sử ít mẫu, công việc khác độ khó và thay đổi cấu hình
đều có thể dẫn đến sai số lớn. Dự báo thiếu dữ liệu được để trống. Phép
tính này không gọi agent và không tạo hạn mức token.

## Phát hiện vòng lặp

Với Codex, `detect_repeated_actions` phát hiện cùng một lệnh, hoặc chuỗi
2–4 lệnh, lặp ba lượt với cùng thư mục, kết quả và mã thoát. Bộ phát hiện
giữ tối đa 12 dấu vân tay trong RAM và cảnh báo mỗi loại một lần trong
lượt. Không tự hủy tác vụ chỉ vì thấy lặp. Khi lỗi kiểm tra lặp lại trên
hai bản liên tiếp, Factory ghi nhận và nhắc agent đổi cách xử lý trong
lượt sửa tiếp theo. Cảnh báo có thể xuất hiện khi chủ động chạy lại test,
nên xem thêm hoạt động gần nhất và thay đổi Git trước khi dừng.

Tester của bản sửa nhận SHA trước và sau cùng trích đoạn báo cáo lỗi
gần nhất đã đối chiếu với task. Tester kiểm tra lại ca lỗi và toàn bộ yêu
cầu của bước. Hai báo cáo thất bại giống hệt nhau trên hai commit khác
nhau tạo cảnh báo lặp và lời nhắc đổi cách sửa. Việc này không tăng số
lượt tự sửa hay bỏ qua kiểm thử độc lập.
