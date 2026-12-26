# Giao việc lớn cho SWE-Agent-Factory

Bạn có thể bắt đầu bằng một yêu cầu như sau.

> Thêm phí giao hàng vào giỏ hàng theo quy ước repo. Giữ nguyên cách
> làm tròn và hóa đơn cũ. Bổ sung kiểm thử. Hỏi tôi nếu thiếu quy tắc
> tính phí.

Planner đọc repo, đặt câu hỏi nếu cần và đề xuất những phần có thể làm
độc lập. Bạn quyết định phạm vi trước khi cho agent sửa code.

## 1. Chuẩn bị

- Dùng dự án có nguồn Git tin cậy và các lệnh kiểm thử phù hợp. Trong
  **Git tree**, kiểm tra phiên bản của mirror. Đồng bộ và nghiệm thu
  commit mới nếu mirror đang chậm hơn nguồn. Agent làm việc trên bản sao
  của mirror. Các thay đổi chưa commit ở thư mục gốc không đi theo.
- Vào **Giao việc → Giao việc lớn**, nhập mục tiêu, những điều cần giữ
  và quyết định nào phải hỏi bạn. Chọn một Project Run hoặc **Tạo run mới**
  ngay trong hộp thoại. Chế độ chỉ chạy checks không có agent để phân tích.
- Muốn dùng Codex, chọn **Theo vai trò**, **Agensh ACP** hoặc **Codex exec**.
  Khi dùng cấu hình theo vai trò, để trống model của run nếu Planner và
  Developer cần dùng hai model khác nhau. Với Antigravity, quản trị viên
  chọn profile mgy và model cho run. Xem [Agents & Models](factory-agents.md).
- Để hai việc chạy song song, cấu hình ít nhất hai worker cho run và kiểm
  tra slot trống trong **Sessions**. Chính sách của instance, project và
  agent vẫn áp dụng. Chọn thời hạn đủ cho các lần trao đổi và review.
- Bấm **Phân tích repo**. Với run nháp, bấm **Xếp hàng phân tích** rồi
  **Start run**. Với run tạm dừng, kiểm tra nguyên nhân và tiếp tục run.

## 2. Trao đổi với agent

**Việc lớn** hiển thị các mục tiêu của run đang chọn. Chọn **Tất cả** nếu
cần tìm việc ở run khác. Mở mục tiêu để đọc trạng thái, xem lượt Planner
và các câu hỏi. Từ **Sessions**, mở chi tiết lượt rồi bấm **Mở kế hoạch
công việc** để quay lại đúng ngữ cảnh.

Planner chỉ đọc và có thể hỏi trước khi lập kế hoạch. Agent thực hiện
từng bước cũng có thể hỏi nếu gặp quyết định ngoài phạm vi. Ví dụ, khi
repo thiếu biểu phí, trả lời “Tính 5.000 đồng cho mỗi kiện, đơn không có
kiện có phí bằng 0”. **Trả lời và tiếp tục** lưu lời đáp và tạo một lượt
mới trên cùng run. Lượt hỏi đã kết thúc và trả slot. Factory chuyển mục
tiêu cùng các quyết định gần nhất vào lượt mới, với bản sao Git sạch.
Factory không chuyển các chỉnh sửa dở dang của lượt hỏi sang lượt mới.

Operator và owner có thể trả lời. Tránh đưa mật khẩu, token và dữ liệu
nhạy cảm vào mục tiêu, câu trả lời hoặc tiêu chí. Trao đổi được lưu trong
DB của Factory và ngữ cảnh liên quan sẽ được gửi đến model của run.

Chuông trên thanh đầu trang và tiêu đề tab đếm các câu bạn có quyền trả
lời, kể cả khi đang ở Help, dự án hoặc run khác. Mở mục trong chuông để
đến đúng câu hỏi. Trong chuông, bật **Thông báo trình duyệt trên máy này**
nếu muốn nhận lời nhắc kín đáo khi tab Factory mở ở nền. Chuông vẫn cập
nhật nếu bạn tắt tùy chọn hoặc trình duyệt chặn quyền.

## 3. Duyệt một lần

Đề xuất có nhận xét về repo và từ 1 đến 20 việc. Chọn **Chỉnh sửa** để
đổi tên, vai trò, phạm vi, tiêu chí hoặc các bước cần chờ. Có thể thêm
hoặc bỏ bước. Kiểm tra lại phụ thuộc sau khi chỉnh sửa. Mỗi bước chỉ có
thể phụ thuộc bước đứng trước để tránh vòng lặp. Ví dụ cho giỏ hàng như sau.

| Bước | Việc | Chờ nghiệm thu |
| --- | --- | --- |
| 1 | Tính tiền hàng trong `items.py` | Có thể bắt đầu ngay |
| 2 | Tính phí theo kiện trong `shipping.py` | Có thể bắt đầu ngay |
| 3 | Tích hợp hai phép tính trong `cart.py` | Bước 1 và 2 |

**Duyệt và tự giao** tạo các task trong một giao dịch. Bước 1 và 2 vào
hàng đợi, bước 3 ở backlog. Sau khi cả hai kết quả được nghiệm thu, worker
tự giao bước 3 trên nền đã tích hợp. Không cần bấm giao từng task. Nếu bỏ
đề xuất, Factory giữ lịch sử phân tích và không tạo task con.

## 4. Kiểm tra kết quả

- Xem số lượt, tổng token và số token đọc từ cache trong kế hoạch. Tổng gồm
  cả Planner, hỏi đáp, task con và lượt thử lại có số liệu. Cache là một
  phần của input. Số liệu thiếu được ghi rõ. Đối chiếu từng attempt ở
  **Token burn**, log và diff trong chi tiết lượt.
- Owner đối chiếu phạm vi, SHA và lệnh kiểm thử, sau đó chọn **Nghiệm thu
  revision** hoặc **Yêu cầu sửa**. Duyệt kế hoạch cấp quyền giao việc.
  Quy trình [nghiệm thu code và PR](factory-delivery.md) vẫn áp dụng.
- Với mirror nội bộ, nếu hai nhánh xuất phát từ cùng base, sau khi duyệt
  nhánh đầu tiên hãy mở lại kế hoạch. Owner chọn **Kiểm tra lại trên nền
  mới** ở nhánh còn lại. Factory giữ lịch sử lượt cũ, thử ghép trên bản sao
  riêng và chạy checks mà không gọi model. Đọc lại diff và duyệt SHA mới.
  Xung đột được ghi trong **Conflicts**.
- Khi agent thất bại hoặc bị hủy, kiểm tra log và chủ động chọn thử lại.
  Nếu lần kiểm tra trên nền mới thất bại, **Giao lại cho agent · Dùng token**
  mở một lượt agent mới. Factory không tự lặp lại lượt thất bại.
- Nếu người duyệt mất quyền, một operator hoặc owner có thể **Tiếp quản
  việc giao task**. Nếu run đã dừng hoặc hết thời hạn, tạo run mới và
  giao lại phần còn thiếu. Factory không tự chuyển kế hoạch sang run
  hay tài khoản khác.

Xem [giao thức API](factory-contracts.md#kế-hoạch-trong-một-project-run)
và [kiểm thử tích hợp](factory-implementation.md#giao-việc-lớn).
## Khi bước triển khai trượt kiểm tra

Factory cấp tối đa hai lượt tự sửa trên commit trượt của cùng bước, với
hồ sơ agent và ngân sách của run. Xem các lượt qua **Lượt trước** trong
chi tiết. Mỗi lần chạy lại toàn bộ checks và ghi bằng chứng theo SHA.
Bước đạt chờ owner nghiệm thu trước khi mở phụ thuộc.

Sau hai lượt sửa vẫn trượt, chuông đưa operator hoặc owner tới đúng bước
và bản code cần xử lý. Xem trích đoạn theo từng kiểm tra rồi chọn
**Trả lời và tiếp tục** để cấp một lượt theo chỉ dẫn. Trong khi chờ, bước
trả slot và không dùng token. Đồng hồ run vẫn chạy. Nếu nền hoặc kiểm tra
đã thay đổi, đóng câu hỏi và giao lại sau khi xem bằng chứng cũ. Agent và
Planner vẫn có thể chủ động hỏi khi thiếu quyết định.
Nếu model đã ghim bị khóa toàn Factory, lượt sửa hoặc lượt theo câu trả
lời không được cấp. Câu hỏi còn mở để người vận hành quyết định sau khi
model được mở khóa hoặc đóng câu hỏi và giao lại.
