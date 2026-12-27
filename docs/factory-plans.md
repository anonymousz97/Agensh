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
- Để hai việc chạy song song và duyệt bản cuối một lần, chọn **Song song ·
  Tester độc lập · Một lần duyệt cuối**. Chế độ duyệt từng việc cũng
  cho phép song song. Cấu hình ít nhất hai worker cho run và kiểm
  tra slot trống trong **Sessions**. Chính sách của instance, project và
  agent vẫn áp dụng. Chọn thời hạn đủ cho các lần trao đổi và review.
- Bấm **Phân tích repo**. Với run nháp, bấm **Xếp hàng phân tích** rồi
  **Start run**. Với run tạm dừng, kiểm tra nguyên nhân và tiếp tục run.
- Đọc **Kiểm tra trước khi giao** và **Dự báo token**. Kiểm tra phạm vi
  test của run và commit nguồn trước khi phát sinh token. Dự báo theo
  lịch sử có thể chưa đủ mẫu ở dự án vừa kết nối.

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

| Bước | Việc | Phụ thuộc khai báo |
| --- | --- | --- |
| 1 | Tính tiền hàng trong `items.py` | Có thể bắt đầu ngay |
| 2 | Tính phí theo kiện trong `shipping.py` | Có thể bắt đầu ngay |
| 3 | Tích hợp hai phép tính trong `cart.py` | Bước 1 và 2 |

**Duyệt và tự giao** tạo các task trong một giao dịch. Nếu bỏ đề xuất,
Factory giữ lịch sử phân tích và không tạo task con. Luồng tiếp theo
phụ thuộc lựa chọn **Quy trình** khi tạo run.

- **Song song · Tester độc lập · Một lần duyệt cuối** cho bước 1 và 2
  dùng hai clone riêng từ cùng bản gốc. Bước 3 chỉ bắt đầu khi cả hai
  nhánh đã qua Tester. Agent của bước 3 nhận bản ghép và tiêu chí đã
  duyệt. Các bước độc lập khác không cần đợi bước 3. Bản cuối phải qua
  đủ lệnh nghiệm thu và một Tester trong phiên riêng.
- **Tester độc lập · Một lần duyệt cuối** cho bước 1 chạy trước. Sau khi CI và Tester
  xác nhận, bước 1 ở trạng thái **Đã ghép tạm**. Bước 2 nhận commit của
  bước 1. Bước 3 tiếp nối bước 2. Bạn duyệt diff tổng hợp của ba bước.
  Mirror chỉ tiến tới SHA cuối sau quyết định này. Trên Gitea, một chủ dự
  án độc lập duyệt PR cuối. Nếu nhánh gốc đổi, phân tích lại trên nền mới.
- **Duyệt từng việc** cho bước 1 và 2 chạy song song khi có slot.
  Bước 3 tự bắt đầu khi cả hai kết quả đã được nghiệm thu.
  Để tiết kiệm phiên, chọn **Tester theo rủi ro**. Ngoại lệ chỉ dành
  cho báo cáo nghiên cứu hoặc review chỉ đọc có cây Git không đổi, hoặc
  task tài liệu thêm hay sửa tối đa ba tệp thường trong danh sách cho phép
  gồm README.md, CHANGELOG.md và tài liệu Markdown hoặc reStructuredText
  trong docs. Thay đổi quyền, xóa tệp, thư mục ẩn, tệp chỉ dẫn agent,
  ưu tiên cao, độ phức tạp cao hoặc lượt sửa phải qua Tester.
- **Không thêm Tester** giữ kiểm tra bằng lệnh và duyệt từng việc.

Tester dùng phiên riêng chỉ đọc trên SHA đã kiểm thử. Mở **Xem attempt →
Mở báo cáo Tester** để đọc nhận xét. Chọn **Lượt gốc** để xem agent viết
code. Một kết luận đạt cần hoạt động kiểm tra thực tế, CI đầy đủ và
đúng SHA. Mỗi lượt tính token theo số liệu của provider. Nếu Planner hoặc
Tester gửi sai định dạng, Factory thử thêm một lần rồi yêu cầu hướng dẫn.

Tester độc lập có quyền đọc. Nếu lệnh cần tạo tệp tạm hoặc cache, Tester
đối chiếu diff, đọc test và xem số lệnh Runner đã chạy đạt tại đúng SHA.
Xem **Bằng chứng kiểm thử** để biết chính xác từng lệnh và kết quả.
Nếu còn thiếu bằng chứng, Tester có thể yêu cầu kiểm tra lại. Với mirror
nội bộ, Runner chạy lại các lệnh đã duyệt trên bản sao riêng. Khi đạt,
Factory chuyển kết quả cho một phiên Tester mới. Lượt này tốn token và
không trừ lượt sửa mã. Nếu bộ lệnh thực sự trượt, Factory xử lý theo
luồng lỗi kiểm thử. Nếu vẫn chưa thể kết luận, Factory hỏi người giao việc.
Gitea đã có CI riêng nên chuyển thẳng câu hỏi và chưa mở PR.

Khi Tester báo lỗi và Factory đang chờ chỉ dẫn, bạn có thể chọn **Chỉ
yêu cầu Tester kiểm tra lại cùng commit**. Ghi thêm bằng chứng và SHA
trong câu trả lời. Phiên mới chỉ đọc, giữ báo cáo cũ và số lượt sửa đã
dùng. Nếu vẫn còn lỗi, Factory hỏi lại. Lệnh nghiệm thu phải đạt trên đúng
SHA và Tester phải xác nhận trước khi kết quả được đưa ra duyệt.

### Kiểm tra nhánh trước khi duyệt song song

Nếu bỏ bước 3 trong ví dụ trên, kế hoạch có hai nhánh cuối. Factory
hiển thị thêm bước tích hợp trước khi bạn duyệt. Bước này có agent,
Tester và chi phí riêng. Khi có 20 bước do Planner đề xuất, có thể có
tối đa 21 bước thực thi tính cả bước tích hợp. Nếu bước 3 đã khai báo
phụ thuộc cả hai, Factory dùng chính bước 3 để tích hợp.

Hãy thêm phụ thuộc khi hai bước cần chung thay đổi, ví dụ một bước dùng
API mà bước trước mới tạo. Với xung đột văn bản, agent tích hợp có thể
xử lý trong clone tạm. Mở **Conflicts** để xem xung đột giữa hai nhánh.
Nếu ghép từ ba commit khác nhau, xem **Ghép nhiều nhánh**. Mỗi bản ghi
cho biết các SHA thực, số tệp xung đột, tối đa 20 đường dẫn đầu tiên và
liên kết đến lần ghép. Trạng thái của bước được cập nhật khi Tester hoàn
tất hoặc người vận hành trả lời.
Khi cần quyết định, mở câu hỏi để xem các đầu vào trước khi trả lời.
Factory kiểm tra lại nhánh, commit và kết quả Tester trước khi duyệt.
Nếu nhánh gốc đổi, cần phân tích lại trên nền mới.

### Ví dụ với chế độ tuần tự và một lần duyệt cuối

```mermaid
flowchart TD
    Goal[Mục tiêu] --> Read[Planner đọc repo và đề xuất kế hoạch]
    Read --> Approve{Duyệt kế hoạch}
    Approve -->|Đã duyệt| Work[Agent làm bước tiếp theo]
    Work --> Checks[Runner kiểm tra commit]
    Checks -->|Đạt| QA[Tester độc lập và runner kiểm tra lại]
    Checks -->|Trượt và đủ điều kiện| Fix{Còn lượt tự sửa?}
    QA -->|Cần sửa| Fix
    Fix -->|Có| Repair[Sửa trên commit vừa kiểm tra]
    Fix -->|Đã dùng cả hai lượt| Ask[Chờ trả lời trong chuông]
    Ask -->|Cho phép tiếp tục| Repair
    Repair --> Checks
    QA -->|Đạt| End{Đã hết các bước?}
    End -->|Chưa| Stage[Giữ commit ghép tạm]
    Stage --> Work
    End -->|Đã hết| Review[Chủ dự án duyệt kết quả chung]
```

Ở bước đọc repo và bước thực hiện, agent cũng có thể hỏi khi cần
quyết định về yêu cầu. Mỗi câu trả lời chỉ cấp một lượt tiếp tục. Khi
bảng ghi **Tiếp tục theo chỉ dẫn**, lượt sửa đó được người vận hành
cho phép sau giới hạn tự sửa. Xem thêm [cách tiếp tục nếu Tester bị
gián đoạn](factory-recovery.md).

## 4. Kiểm tra kết quả

- Xem số lượt, tổng token và số token đọc từ cache trong kế hoạch. Tổng gồm
  cả Planner, hỏi đáp, task con và lượt thử lại có số liệu. Cache là một
  phần của input. Số liệu thiếu được ghi rõ. Đối chiếu từng attempt ở
  **Token burn**, log và diff trong chi tiết lượt.
- Owner đối chiếu phạm vi, SHA và lệnh kiểm thử, sau đó duyệt bản cuối
  hoặc chọn **Yêu cầu sửa và giao lại**. Ghi rõ điều kiện chưa đạt.
  Agent nhận đúng commit và nhận xét. Trên Gitea, PR bị từ chối được
  đóng trước phiên sửa. Duyệt kế hoạch cấp quyền giao việc.
  Quy trình [nghiệm thu code và PR](factory-delivery.md) vẫn áp dụng.
- Với mirror nội bộ, nếu hai nhánh xuất phát từ cùng base, sau khi duyệt
  nhánh đầu tiên hãy mở lại kế hoạch. Owner chọn **Kiểm tra lại trên nền
  mới** ở nhánh còn lại. Factory giữ lịch sử lượt cũ, thử ghép trên bản sao
  riêng và chạy checks. Với `verified` hoặc `adaptive`, xác nhận dùng thêm
  token để Tester kiểm tra bản ghép. Với `manual`, recheck không gọi
  model. Đọc lại diff và duyệt SHA mới.
  Xung đột được ghi trong **Conflicts**.
- Nếu run nội bộ đã dừng và bản ghép đang **Chờ duyệt cuối**, mở
  **Giao việc → Việc lớn → Xem bản ghép cuối**. Chủ dự án có thể xem
  diff, kiểm tra bằng chứng và nghiệm thu toàn bộ kế hoạch trên đúng SHA
  mà không khởi động lại run. Với Gitea, hãy giữ run hoạt động hoặc tạm
  dừng đến khi owner độc lập duyệt và PR được tích hợp.
- Khi agent thất bại hoặc bị hủy, kiểm tra log và chủ động chọn thử lại.
  Nếu lần kiểm tra trên nền mới thất bại, **Giao lại cho agent · Dùng token**
  mở một lượt agent mới.
- Nếu người duyệt mất quyền, một operator hoặc owner có thể **Tiếp quản
  việc giao task**. Nếu run local đã hết thời hạn, chủ dự án có thể
  [gia hạn run](factory-recovery.md#khi-máy-ngủ-hoặc-run-hết-giờ) sau khi đối soát.
  Nếu đã dừng vì lý do khác, tạo run mới và giao lại phần còn thiếu.
  Factory không tự chuyển kế hoạch sang run hay tài khoản khác.

Xem [giao thức API](factory-contracts.md#kế-hoạch-trong-một-project-run)
và [kiểm thử tích hợp](factory-implementation.md#giao-việc-lớn).

## Khi bước triển khai trượt kiểm tra

Factory cấp tối đa hai lượt tự sửa trên commit trượt của cùng bước, với
hồ sơ agent và ngân sách của run. Xem các lượt qua **Lượt trước** trong
chi tiết. Mỗi lần chạy lại toàn bộ checks và ghi bằng chứng theo SHA.
Nếu Tester tìm thấy lỗi, lượt sửa dùng chung hạn mức hai lượt này.
Kết quả đạt tiếp tục theo quy trình của run.

**Bước cuối chỉ đọc.** Nếu bạn dùng mirror nội bộ và duyệt toàn bản ghép
một lần, hãy xem tùy chọn **Cho phép Developer sửa lỗi tích hợp** khi
duyệt kế hoạch. Bước cuối phải được giao rõ cho Tester hoặc Reviewer
chỉ đọc. Một trong các bước đầu vào trực tiếp phải do Developer có quyền
ghi thực hiện. Khi Tester độc lập báo lỗi, Factory tìm Developer có hồ sơ
còn khớp trên nhánh đã kiểm thử, mở phiên mới trên đúng bản ghép và giao
Tester độc lập kiểm tra lại. Thứ tự ưu tiên theo số bước của các nhánh.
Hạn mức tự sửa và yêu cầu nghiệm thu cuối giữ nguyên.

Nếu bỏ chọn hoặc đã duyệt bằng phiên bản cũ, khi Tester báo lỗi hãy mở
câu hỏi, xem báo cáo và đánh dấu ô cho phép chuyển lỗi nếu đồng ý. Chỉ
nhập lời nhắn không cấp quyền ghi cho Tester. Nếu nhánh, kiểm thử hoặc
hồ sơ đã đổi, hãy xem lý do chặn trong lượt chạy rồi đánh giá lại kế hoạch.

Sau hai lượt sửa vẫn trượt, chuông đưa operator hoặc owner tới đúng bước
và bản code cần xử lý. Xem trích đoạn theo từng kiểm tra rồi chọn
**Trả lời và tiếp tục** để cấp một lượt theo chỉ dẫn. Trong khi chờ, bước
trả slot và không dùng token. Đồng hồ run vẫn chạy. Nếu bước có Tester
độc lập vẫn trượt sau lượt theo chỉ dẫn, chuông báo lại đúng bản mới.
Trả lời một lần chỉ cho phép thêm một lượt sửa. Đóng câu hỏi để dừng. Nếu nền hoặc kiểm tra
đã thay đổi, đóng câu hỏi và giao lại sau khi xem bằng chứng cũ. Agent và
Planner vẫn có thể chủ động hỏi khi thiếu quyết định.
Nếu model đã ghim bị khóa toàn Factory, lượt sửa hoặc lượt theo câu trả
lời không được cấp. Câu hỏi còn mở để người vận hành quyết định sau khi
model được mở khóa hoặc đóng câu hỏi và giao lại.
