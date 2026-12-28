# SWE-Agent-Factory 0.3

Quản lý công việc của nhiều dự án, giao cho Codex qua Agensh ACP hoặc
`codex exec`, hay dùng Antigravity CLI với profile `mgy`. Kiểm tra thay đổi
và nghiệm thu theo đúng commit. Kết quả
nằm trong mirror riêng của Factory. Người vận hành quyết định khi nào đưa
mã đã duyệt về repository nguồn.

| Nhu cầu | Điểm bắt đầu |
| --- | --- |
| Thử trên máy cá nhân | [Chạy cục bộ](#chạy-cục-bộ) với SQLite và một worker |
| Làm theo từng bước trong giao diện | [Help trên máy cá nhân](http://127.0.0.1:8787/#/help) sau khi khởi động |
| Sắp xếp thẻ, tìm nhanh và xem trạng thái | [Bảng công việc](#bảng-công-việc) |
| Chọn model cho Main, Helper và từng repo | [Agents & Models](../docs/factory-agents.md) |
| Chọn run phù hợp, giữ chỗ token và slot | [Định tuyến và quỹ token](../docs/factory-routing.md) |
| Xem test liên quan trước, tiếp tục sau gián đoạn | [Affected CI](../docs/factory-affected-ci.md) và [checkpoint của worker](../docs/factory-checkpoints.md) |
| Đối chiếu từng tiêu chí và dùng lại quan sát đã xác minh | [Nghiệm thu sản phẩm](../docs/factory-product-acceptance.md) và [bài học](../docs/factory-learning.md) |
| Đọc diff tĩnh, tải ZIP và kiểm tra checksum | [Gói bàn giao](../docs/factory-artifacts.md) |
| Giao mục tiêu lớn, chạy song song và duyệt một bản cuối | [Kế hoạch và phụ thuộc](../docs/factory-plans.md) |
| Kiểm tra mã gốc, giảm công cụ và theo dõi token | [Tối ưu token theo vai trò](../docs/factory-token-optimization.md) |
| Vận hành nhóm | [Compose, MySQL, phân quyền và nâng cấp](../docs/factory-operations.md) |
| Xem quy tắc nghiệm thu | [PR, CI và review độc lập](../docs/factory-delivery.md) |
| Xử lý phiên gián đoạn | [Recovery](../docs/factory-recovery.md) |
| Di chuyển hoặc dọn dữ liệu | [Backup, restore và retention](../docs/factory-backup.md) |
| Xem kết quả chạy thật | [Nghiệm thu và giới hạn](../docs/factory-release.md) |

## Chạy cục bộ

Dùng macOS hoặc Linux với Python 3.11+, uv, Git 2.38+, Node 22.12+ và
npm. Các lệnh trong tài liệu này chạy từ thư mục gốc Agensh. Chỉ dùng
repository và lệnh kiểm tra tin cậy. Lệnh kiểm tra local có quyền của
tài khoản chạy worker. Mỗi attempt dùng một clone riêng.

```bash
bash factory/dev.sh
```

Lần đầu, đặt mật khẩu theo yêu cầu trên terminal. Mở
[Factory trên localhost](http://127.0.0.1:8787) và đăng nhập bằng
`operator`. Mở **Help → Chạy task đầu tiên** để tạo repo mẫu, sao chép
lệnh kiểm tra, chạy baseline và duyệt kết quả mà không gọi model. Có thể
mở Help khi chưa có dự án. Gõ từ khóa có dấu hoặc không dấu để tìm bước
cần xem. Muốn thử Codex, tiếp tục với **Agent và model** rồi **Giao việc
cho Codex**. Lượt chạy này sử dụng hạn mức của tài khoản Codex.

Nếu muốn chạy tách API và worker, dùng các lệnh sau thay cho
`dev.sh`. Chạy `init` đúng một lần trên thư mục mới. Dừng cả hai tiến trình
trước khi migrate một bản cài cũ.

```bash
make -C factory setup web
uv run --project factory --locked factory init
uv run --project factory --locked factory migrate

# Terminal 1
uv run --project factory --locked factory serve

# Terminal 2
uv run --project factory --locked factory worker
```

Kiểm tra `/readyz` và trạng thái worker trên thanh điều hướng. Đăng nhập
trên máy worker theo runtime muốn dùng. Với Codex, chạy `codex login status`.
Với Antigravity, kiểm tra `agy --version` và `mgy list` nếu dùng nhiều tài khoản.
Worker kiểm tra định kỳ, khoảng một phút với Codex và ba phút với Antigravity. Chọn **Kiểm tra baseline** để thử các lệnh nghiệm thu mà
không gọi model. Dùng Ctrl+C trong từng terminal để dừng. Với dịch vụ cho
nhóm, xem [hướng dẫn Compose](../docs/factory-operations.md) trước khi mở
quyền truy cập. Cấu hình TLS và `FACTORY_SECURE_COOKIE=1` khi dùng HTTPS.

## Bảng công việc

**Giao việc** mở ở dạng Kanban. Chọn **Danh sách** để so sánh nhiều task
theo cột. Mở **Giao diện** ở cuối thanh điều hướng để chọn Than chì, Sáng
hoặc Theo hệ thống. Trên màn hình rộng, dùng nút cạnh logo để thu gọn
hoặc mở rộng thanh bên. Trình duyệt ghi nhớ các lựa chọn trên thiết bị.
Nếu trình duyệt chặn lưu tùy chọn, bạn vẫn có thể đổi bố cục trong phiên
hiện tại. Khi tải lại, giao diện trở về mặc định.

- Nhấn **⌘K** hoặc **Ctrl+K** ngoài ô nhập và hộp thoại. Gõ tên màn hình,
  tiêu đề công việc hoặc mã như `#1234abcd`. Từ hai ký tự, Factory tìm
  công việc trên mọi trang của dự án hiện tại. Dùng ↑ ↓ và Enter để mở,
  Esc để đóng. Chọn **Xóa tìm kiếm** để trở về bảng sau khi mở một kết quả.
- Mở thẻ để đọc tiêu chí, xem run và commit, giao việc hoặc xem lượt chạy.
  Biểu tượng liên kết đếm phụ thuộc đã đáp ứng. Dấu ✓ đếm lệnh đạt trong
  số kết quả ghi nhận trên đúng commit. Số bên cạnh tên cột chỉ tính
  những thẻ trên trang hiện tại.
- Kéo thẻ trong cột, dùng **Option/Alt + ↑ ↓** hoặc bấm tay nắm để đổi
  thứ tự. Trình duyệt chỉ lưu các mã thẻ theo dự án, run và cột. Việc này
  giữ nguyên độ ưu tiên và thứ tự cấp việc của worker.
- Khi có quyền, kéo sang **Đang làm** hoặc từ **Cần duyệt** sang **Hoàn tất**
  để mở thao tác tương ứng. Thả thẻ không gửi lệnh, dùng token hay duyệt
  thay người vận hành. Hãy kiểm tra đích bàn giao và bằng chứng trước khi
  xác nhận. Thẻ thiếu biên nhận nghiệm thu vẫn ở **Cần duyệt**.
- **Xem nhanh** mở Tiến độ, Git tree hoặc Sessions. Chỉ số nghiệm thu
  và phiên làm việc theo run đã chọn. Backlog và mirror thuộc toàn dự án.
  Hình thu nhỏ của Git và các lượt chạy lấy từ những việc trên trang này.

## Giao một công việc

Ở **Kiểm tra trước khi giao**, đối chiếu SHA của mirror với nhánh nguồn
và bản ghi upstream trên máy. Factory không tự fetch. Cập nhật repo nguồn
nếu cần, sau đó kiểm tra và nghiệm thu bản đồng bộ trong **Git tree**.
Giao việc từ giao diện sẽ kiểm tra lại SHA đã xem trước. Khi mirror đổi,
hãy làm mới để xem diff trước khi giao lại.

Kiểm tra cả phạm vi lệnh nghiệm thu. Chẳng hạn, nếu task sửa dashboard
và API, cần kiểm thử cho cả hai. Một lệnh kiểm tra cú pháp hoặc so Git
có thể chạy thành công mà chưa kiểm tra hành vi. Cảnh báo dựa trên tên
lệnh, tham số và đường dẫn nhận diện được. Hãy chạy baseline để kiểm
chứng trên clone sạch. Khi đã đổi lệnh, tạo run mới để nhận cấu hình mới.

Khi xem trước lệnh, đối chiếu số thứ tự với cấu hình. Factory đếm đường
dẫn tương đối nhận diện được trên commit của mirror. Trong Attempt, số
liệu chỉ áp dụng cho lệnh đã ghi nhận ở đúng SHA của lượt đó. **Thiếu**
là không tìm thấy trong cây Git. **Chưa xác minh** có thể do tham số
động, liên kết tượng trưng hoặc quá giới hạn đọc. Nếu bước chuẩn bị tạo
tệp, hãy kiểm tra kết quả baseline. Nếu lệnh pytest liệt kê từng tệp,
kiểm tra xem danh sách đã bao gồm các tệp test mới cùng module chưa.

1. Chọn **Kết nối dự án**, nhập đường dẫn repository, nhánh cơ sở có commit
   và danh sách lệnh nghiệm thu. Dùng đường dẫn dưới `FACTORY_REPOSITORY_ROOT`
   hoặc [nguồn Git đã đăng ký](#nguồn-git-đã-đăng-ký). Chọn yêu cầu PR nếu
   tất cả thay đổi phải qua Gitea hoặc GitHub. Chính sách này cần Docker và owner thứ hai.
2. Trong **Giao việc**, tạo task có tiêu chí kiểm chứng, độ ưu tiên và
   dependencies. Nhập một phần tiêu đề hoặc mã ngắn rồi nhấn Enter để tìm
   trong dự án. Có thể kết hợp với bộ lọc trạng thái và dùng **Xóa tìm kiếm**
   để trở về danh sách theo trạng thái đã chọn. Tạo Project Run, chọn runtime,
   kiểu bàn giao, số worker, ngân sách và thời hạn. Kiểm tra preflight rồi
   Start. Chờ worker xác nhận running. Chọn run khi giao task.
   Task đơn cần các phụ thuộc đã nghiệm thu. Với dự án local, bạn cũng
   có thể giao Codex trực tiếp ngoài run và chọn **Thêm Tester · Dùng token**.
3. Trong **Sessions**, mở lượt thực thi để xem slot, generation, thread,
   turn và trạng thái lệnh. **Token burn** hiển thị dữ liệu đã đo, phần còn
   thiếu, tốc độ, ngân sách và tiền ước tính khi có đơn giá. Chọn đúng
   project và run trước khi so sánh.
4. Mở **Tiến độ** để duyệt kết quả, đọc diff, kiểm tra từng lệnh và SHA.
   Nếu cần sửa, nhập yêu cầu cụ thể và chọn **Yêu cầu sửa và giao lại**.
   Factory tạo lượt mới từ đúng commit đã xem và gửi nhận xét cho agent.
   Lượt mới có thể dùng token. Với PR, owner khác
   người giao việc xác nhận. Worker kiểm tra lại CI, quyền và revision
   trước khi nghiệm thu. Trên GitHub, con người thực hiện merge. Task chỉ
   tính vào tiến độ hoàn tất khi đã nghiệm thu.
5. Trong **Git tree**, mở lịch sử và checkout theo worker. Đồng bộ commit
   mới từ nguồn qua lệnh kiểm tra và review. **Conflicts** cho phép thử
   merge theo SHA, phân công người xử lý và kiểm tra lại sau khi sửa.
   Việc chạm cùng file chỉ là dấu hiệu cần xem xét.

Mỗi lệnh là mảng đối số. Ví dụ dành cho repository có thư mục `tests`
chạy được bằng Python chuẩn.

```json
[["python3", "-m", "unittest", "discover", "-s", "tests"]]
```

Chế độ local chạy lệnh trực tiếp bằng argv. Chế độ PR kiểm tra cả base và
head trong container Python 3.13 không có mạng, không khởi tạo submodule.
Xem [bàn giao](../docs/factory-delivery.md) trước khi chọn lệnh cần thư viện
ngoài. Run giữ bản chụp cấu hình lúc tạo. Tạo run mới khi thay policy.

### Mở PR trên GitHub.com

Tính năng tắt mặc định, dành cho **worker chạy trực tiếp trên host tin cậy**.
Chỉ dùng với clone local đã có remote GitHub.com. Nâng cấp schema lên
`0034`, đăng nhập GitHub CLI trên máy worker và chuẩn bị image
`python:3.13-slim-bookworm`. Không cần khởi chạy Gitea cho chế độ này.

1. Quản trị viên chọn **Cấu hình → Cho phép mở PR trên GitHub.com**.
   Nhập `owner/repo`, remote và chọn PR nháp hoặc PR mở.
2. Để trống **Check bắt buộc trên GitHub** nếu chỉ yêu cầu bộ test
   local của dự án. Muốn chặn khi job GitHub cụ thể trượt, nhập chính
   xác mỗi tên một dòng. Các job khác chỉ để tham khảo.
3. Chọn **Tạo run → PR GitHub**, kiểm tra tài khoản, repo và nhánh đích.
   Dành đủ thời gian cho một chủ dự án khác duyệt trong Factory và một
   người review đúng commit trên GitHub. Chọn **Create a merge commit**.
4. Mở chi tiết lượt bàn giao hoặc **Tiến độ** để đối chiếu trạng thái.
   Xem [phạm vi, điều kiện và xử lý lỗi](../docs/factory-delivery.md#pr-githubcom).

### Chuẩn bị clone và đặt thời gian

Chủ dự án cấu hình **Lệnh chuẩn bị (JSON argv)** trong **Cấu hình**.
Xem gợi ý theo lockfile, chỉnh sửa và lưu. Chẳng hạn repo Node dùng
`[["npm","ci","--ignore-scripts","--no-fund","--no-audit"]]` để chuẩn bị,
`[["npm","test"]]` để nghiệm thu. Chỉ cấu hình lệnh tin cậy, có thể chạy
lặp. Để `[]` nếu không cần. Chỉ tạo tệp Git bỏ qua, giữ nguyên commit,
nhánh và các tệp được Git theo dõi. Lỗi chuẩn bị dừng lượt trước khi
gọi model. Mỗi clone cục bộ, kể cả bản kiểm tra baseline, có môi trường
riêng. Planner chỉ đọc mã nguồn. CI ngoại tuyến cho PR dùng image của run
và bỏ qua lệnh chuẩn bị cục bộ.

Trong **Tạo run**, để trống timeout và thời hạn để tự tính. Factory lấy
thời gian dài nhất của tối đa 30 lượt có kết quả gần nhất trong dự án,
nhân 1,5, cộng 120 giây và làm tròn lên phút. Mỗi tiến trình có từ 30
phút đến 24 giờ khi tính tự động. Thời hạn run tự tính bằng 8 lần timeout,
ít nhất 6 giờ và tối đa 7 ngày. Đặt thời hạn dài hơn nếu cần chờ duyệt.
Giới hạn thấp hơn trong hồ sơ agent vẫn áp dụng cho tiến trình agent.
Nếu máy ngủ quá lâu, chủ dự án có thể [gia hạn run nội bộ đã hết giờ](../docs/factory-recovery.md#khi-máy-ngủ-hoặc-run-hết-giờ)
sau khi đối soát. Gia hạn giữ nguyên ngân sách và các bước đã qua Tester.

## Giao việc lớn

Trong **Giao việc → Giao việc lớn**, nhập mục tiêu và chọn một run dùng
agent. Có thể **Tạo run mới** ngay tại đây. Chọn **Phân tích repo**, hoặc
**Xếp hàng phân tích** và **Start run** nếu chưa chạy. Hãy đồng bộ commit
nguồn vào mirror trước khi giao việc.

Planner đọc repo trong bản sao riêng và đề xuất 1–20 bước. Xem lại
phạm vi, tiêu chí và phụ thuộc, rồi bấm **Duyệt và tự giao**. Nếu cần
quyết định, Planner, agent hoặc Tester trả slot và gửi câu hỏi tới chuông.
Cách trả lời này cũng áp dụng cho task đơn. **Trả lời và tiếp tục** mở
một lượt mới. Mỗi lượt agent có thể phát sinh token.

| Quy trình lúc tạo run | Điều kiện giao và nghiệm thu |
| --- | --- |
| `integrated` · Tester độc lập, một lần duyệt cuối | Mặc định cho run dùng agent mới trên UI. Mỗi kế hoạch chạy lần lượt. Bước đã kiểm tra chuyển sang **Đã ghép tạm**. Chủ dự án nghiệm thu bản ghép cuối một lần cho cả kế hoạch |
| `parallel` · Song song, một lần duyệt cuối | Bước độc lập có thể chạy đồng thời khi đủ slot. Sau Tester, các nhánh phụ thuộc được ghép trong clone riêng. Nếu cần thêm bước tích hợp, xem và xác nhận trước khi duyệt kế hoạch |
| `verified` · Tester độc lập, duyệt từng việc | Các bước độc lập có thể chạy song song. Mỗi việc có Tester. Việc phụ thuộc chờ nghiệm thu |
| `adaptive` · Tester theo rủi ro | Duyệt từng việc. Chỉ một số báo cáo chỉ đọc và thay đổi tài liệu nhỏ được miễn Tester |
| `manual` · Không thêm Tester | Duyệt từng việc với bộ lệnh nghiệm thu. Dùng cho run chỉ chạy checks, run cũ và API khi bỏ qua `workflow` |

Với task đơn, `integrated` và `parallel` đều yêu cầu Tester và duyệt kết quả riêng.
**Đã ghép tạm** chưa tăng tiến độ hoàn tất và chưa thay đổi nhánh đích.
Với Gitea và GitHub, một kế hoạch tích hợp đạt có một PR cuối cần chủ dự án độc lập
duyệt. Các chế độ giữ nguyên chính sách kiểm soát đường dẫn và CI.

Xem [hướng dẫn và ví dụ](../docs/factory-plans.md) để chọn model, xử lý
câu hỏi khi đang làm, đối chiếu token và kiểm tra lại hai nhánh song song.

## Tự sửa khi kiểm tra trượt

Task lập trình trực tiếp và bước thực thi trong Việc lớn có tối đa hai lượt
tự sửa sau khi bộ kiểm tra trượt hoặc Tester tìm thấy lỗi trên SHA đã
xác minh. Hai nguồn lỗi dùng chung số lượt sửa.
Mỗi lượt có clone riêng bắt đầu từ commit trượt, cùng hồ sơ agent và run,
trích đoạn đã lọc theo từng lệnh, bằng chứng mới và chi phí token như lượt
thường. Xem nhãn **Tự sửa 1/2**, **Tự sửa 2/2** và liên kết **Lượt trước**
trong chi tiết lượt. Mỗi bản chạy lại toàn bộ bộ kiểm tra đã cấu hình.
Với Gitea, base phải đạt. Factory đóng PR của bản trượt đủ điều kiện
tự sửa nếu đã tạo PR. Khi có Tester, bản gốc được kiểm tra trước phiên
lập trình, và bản giao phải qua CI trên đúng commit trước khi tạo PR để duyệt.
Khóa model ở cấp Factory chặn lượt dùng model đã ghim, kể cả lượt theo câu
trả lời. Nếu khóa sau khi lượt sửa đã xếp hàng nhưng chưa gọi model, worker
hủy lượt đó và giữ kết quả cùng bằng chứng của bản trước.

Khi cấu hình Tester không hợp lệ, Factory chặn giao việc trước khi gọi
Developer. Nếu quyền hoặc cấu hình thay đổi giữa chừng, Factory giữ commit
và log kiểm tra. Ở **Giao việc**, mở **Tiếp tục bước Tester** hoặc
**Xem tình trạng Tester** để xem commit và lý do dừng. Mở chi tiết
chưa dùng token. Sau khi khắc phục, chọn **Chạy Tester trên commit đã lưu**
để chỉ trả token cho lượt Tester. Nếu đã có kết luận, mở **Xem attempt**
rồi chọn **Chạy lại Tester** hoặc **Giao sửa theo Tester** theo tình trạng.
Khi yêu cầu, nhánh đích hoặc bộ lệnh đã đổi, kiểm tra lại trước khi chọn
**Làm lại từ nhánh gốc**. Nếu run cũ đã dừng hẳn, với task đơn hãy chọn
run mới có Tester bắt buộc (`verified`, `integrated` hoặc `parallel`).

Nếu vẫn trượt, task chờ trả lời và nhường slot. Mở chuông để đọc lỗi của
bản cuối và chọn **Trả lời và tiếp tục**. Lựa chọn này cấp một lượt theo
chỉ dẫn của bạn từ đúng SHA đã ghim, với các giới hạn run và ngân sách
hiện hành. Với kiểm tra độc lập, nếu Tester hoặc lệnh nghiệm thu vẫn
phát hiện lỗi có thể sửa, Factory hỏi lại. Mỗi câu trả lời chỉ cho phép
một lượt sửa thêm. Khi không dùng Tester, nếu bản theo chỉ dẫn vẫn
trượt, mở lịch sử để quyết định cách giao lại.
Khi bản ghim, nền hoặc cấu hình kiểm tra đã đổi, đóng câu hỏi trước khi giao
lại. Lượt đạt đi tiếp theo quy trình đã chọn. Chủ dự án vẫn duyệt bản cuối.

Lỗi model, lỗi hạ tầng có mã thoát dành riêng, timeout, baseline, lệnh chỉ
kiểm tra, đồng bộ, recheck, lập kế hoạch chỉ đọc, hủy và kết quả chưa xác
nhận dùng đường xử lý hiện có. Nâng cấp không xếp lại lượt trượt trước đó.

## Agents & Models

Với Codex, đặt model và reasoning trong **Toàn Factory** hoặc **Dự án**, theo từng
vai trò. Chọn **Theo vai trò** khi tạo run để dùng runtime của hồ sơ.
Để trống model của run nếu Main và Helper cần dùng hai model khác nhau.
Tạo một task cho mỗi vai trò hoặc dùng quy tắc theo loại việc và độ phức tạp.

Khi giao task, mỗi trường lấy giá trị ưu tiên theo thứ tự task, run, dự án,
Factory và mặc định worker. Hồ sơ được lưu theo attempt. Đổi hồ sơ chỉ
áp dụng cho lần giao sau. Xem [hướng dẫn cấu hình](../docs/factory-agents.md)
về quyền, giới hạn, model dự phòng và API.

### Antigravity và mgy

Quản trị viên mở **Agents & Models → Antigravity** để kiểm tra profile đã
đăng nhập, model và hạn mức. Trong **Giao việc → Tạo run** chọn **Antigravity**,
chọn profile và model rồi **Start run**. Giao task vào run đó. Muốn chạy hai
tài khoản song song, chọn hai run riêng và đảm bảo còn hai slot. Factory giữ
nguyên profile khi retry. Xem [cách cài đặt và kiểm tra](../docs/factory-agents.md#antigravity-và-mgy).

## Tài khoản và phạm vi

```bash
uv run --project factory --locked factory add-user reviewer
```

Owner cấp vai trò trong từng project. Viewer xem dữ liệu đã phân quyền.
Operator tạo task, điều khiển run và giao việc. Owner cấu hình quyền, lệnh
kiểm tra, hạn mức và duyệt thay đổi. Tài khoản khởi tạo quản lý toàn hệ thống.
Lệnh `reset-password USERNAME` thu hồi các phiên cũ. Dừng API và worker
trước khi đặt lại mật khẩu tài khoản khởi tạo.

## Nguồn Git đã đăng ký

Quản trị viên đặt `sources.json` trong `FACTORY_DATA`. Mỗi URL HTTPS
không chứa thông tin đăng nhập chỉ xuất hiện một lần. Ví dụ sau đăng ký
một nguồn riêng.

```json
{"team":{"url":"https://git.example.org/team/app.git","credential":"team-reader"}}
```

Tạo `secrets/team-reader.json` dưới cùng thư mục dữ liệu với đúng hai
trường chuỗi `username` và `password`. Dùng thư mục 0700, tệp thường
0600 và tài khoản chỉ đọc. Bỏ trường `credential` với nguồn công khai.
Dùng HTTP chỉ cho `127.0.0.1` trên host phục vụ test. Git không theo redirect.
Không nhập mật khẩu hoặc token vào giao diện, câu lệnh, URL hoặc Git.

## Persistence và cấu hình

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `FACTORY_DATA` | `out/factory` | DB local, operator config, mirrors, attempts và private logs |
| `FACTORY_DATABASE_URL` | SQLite dưới data directory | Có thể dùng `mysql+pymysql://...` cho MySQL |
| `FACTORY_DATABASE_PASSWORD_FILE` | Không đặt | Tệp chứa mật khẩu cho URL MySQL không kèm mật khẩu |
| `FACTORY_CI_DOCKER_HOST` | Chung daemon với Gitea | Socket Unix của daemon CI riêng, đã cấu hình trong Compose |
| `FACTORY_REPOSITORY_ROOT` | Thư mục cha của cwd | Allowlist root cho local repositories; chạy CLI từ repo root |
| `FACTORY_MAX_WORKERS` | `2` | Slot cap cho một runner process |
| `FACTORY_TASK_TIMEOUT` | Tự tính theo dự án | Nếu đặt, dùng 1–86400 giây cho từng tiến trình ngoài run. Project Run dùng timeout của run |
| `FACTORY_CODEX_BINARY` | `codex` | Executable trên worker host |
| `FACTORY_AGY_BINARY` | `agy` | Antigravity CLI trên worker. Đặt chuỗi rỗng để tắt |
| `FACTORY_MGY_BINARY` | `mgy` | Dò profile qua `mgy list`. Đặt chuỗi rỗng để dùng profile mặc định của agy |
| `MULTIGRAVITY_PROFILES_DIR` | `~/.config/multigravity-profiles` | Thư mục profile đã khởi tạo của mgy trên máy worker |
| `FACTORY_AGENSH_ROOT` | Agensh root trong editable install | Source chứa AcpClient, EventTap và Codex adapter; đặt rõ khi cài wheel |
| `FACTORY_SECURE_COOKIE` | `0` | Đặt `1` khi phục vụ HTTPS |
| `FACTORY_WEB_DIST` | `factory/web/dist` trong editable install | Override đường dẫn built web khi đóng gói |

MySQL được kiểm thử bằng integration suite trên MySQL 8.4. SQLite dùng WAL và
transaction ghi được serialize; MySQL dùng READ COMMITTED và row locks. Schema
được quản lý bằng Alembic. API readiness kiểm revision schema, không tự migrate
trong request. Chạy một worker duy nhất với cùng database/data directory trên
một host; chưa hỗ trợ hai runner khác data directory cùng điều khiển một DB.

## Recovery và bàn giao

**Tự phục hồi** được chọn sẵn khi tạo run trên UI. API dùng
`auto_recover: true` để bật. Các run cũ giữ nguyên. **Sessions** cho
biết lệnh nào đang đợi model, công cụ hoặc quota. Run local có thể giao
lại tối đa hai lần nếu worker dừng trước khi nhận lệnh và Factory xác
minh được chưa có thực thi. Mỗi lần có mã lệnh và generation riêng.

Khi worker khởi động lại, một attempt đang chạy có thể chuyển sang
`unknown`. Factory giữ slot và chặn cấp việc cho project bị ảnh hưởng.
Kiểm tra metadata, nhóm tiến trình, CI, Git và PR theo
[hướng dẫn recovery](../docs/factory-recovery.md). Sau khi xác nhận tiến
trình cũ đã dừng, có thể đối soát bằng CLI trên chính máy worker.

```bash
uv run --project factory --locked factory recover ATTEMPT_ID \
  --reason 'Đã đối chiếu tiến trình và kết quả bàn giao' --confirm-stopped
```

Với Compose, dùng `stack.sh recover` để kiểm tra đúng không gian PID.
Không tự chạy lại một lệnh merge chưa có biên nhận. Khi retry task, giữ
attempt cũ để tra cứu. Dùng [backup và restore](../docs/factory-backup.md)
trước nâng cấp. Chỉ dọn log bằng chính sách lưu trữ đã xem trước.

Xuất nhánh tích hợp để kiểm tra trước khi đưa về repository nguồn.
Đích phải là đường dẫn mới, kể cả khi đã có thư mục trống cùng tên.
Factory chốt SHA khi đọc nhánh và lấy toàn bộ lịch sử dẫn đến commit đó.
Bản xuất có một nhánh cục bộ, không cấu hình remote, không mang theo
tag hay nhánh của các lần thử khác. Kiểm tra SHA lệnh in ra với kết quả
review. Muốn lưu mọi ref và bằng chứng, dùng [backup](../docs/factory-backup.md).

```bash
uv run --project factory --locked factory export PROJECT_ID /path/to/new/delivery-checkout
```

## Hoạt động của agent

Chủ dự án có thể mở **Giao việc → Logs** rồi chọn lượt cần kiểm tra.
Mục **Hoạt động** hiển thị kế hoạch, cập nhật công khai của agent, kết quả
lệnh và thay đổi theo file. Với lượt cũ, xem thêm **Nhật ký** và báo cáo agent
nếu còn lưu. Không có bước cài thêm hay khóa API mới. Sau khi nâng cấp,
khởi động lại cả worker và API từ cùng bản phát hành.

- Kế hoạch là thông tin do agent cung cấp. Bước đề xuất có thể chưa có tiến độ.
  Không dùng kế hoạch hay đầu ra terminal để xác nhận task đã đạt.
- Lúc agent làm việc, bản xem trước có thể thay đổi. Khi có SHA bàn giao,
  đối chiếu lại file, kiểm thử và **Thay đổi code** trên đúng revision trước khi duyệt.
- Chỉ một số lệnh build và test có đầu ra đã lọc. Không nhập khóa bí mật
  trong task hoặc mã nguồn. Xem [phạm vi hiển thị và lưu trữ](../docs/factory-contracts.md#hoạt-động-của-agent).
- Trong lúc kiểm tra, worker ghi định kỳ phần log đã lọc của các dòng hoàn
  chỉnh. Nếu worker dừng đột ngột, ảnh chụp gần nhất vẫn còn để đối soát.
  Với lệnh đã có bằng chứng, owner có thể mở nội dung mở rộng đã lọc trong
  giới hạn 1 MiB khi tệp còn khớp với bằng chứng.

## Usage từ Agensh

**Tiến độ → Mức tự chủ của Factory** tách số mục tiêu tự đến bước duyệt
khỏi số cần trợ giúp. Trong **Token burn**, chọn toàn kỳ và bỏ lọc theo
attempt để xem token từng mục tiêu. Khi tạo việc lớn, xem **Dự báo token**
trước và sau lúc có đề xuất. Mẫu gồm cả công sức của Tester và các lượt
tự sửa. [Cách tính và giới hạn](../docs/factory-token-optimization.md).

Với runtime Agensh ACP, EventTap lifecycle và native Codex tokenUsage được thu
trực tiếp vào đúng project/run/attempt/generation. Counter cộng dồn được đổi
thành delta; cursor/event keys/usage commit trong cùng transaction. Replay
không cộng trùng; file bị rotate/truncate hoặc counter reset báo partial.
Native Codex exec completion cũng được ghi usage vào đúng attempt. Để nhập ledger JSONL
đã chuẩn hóa của proxy Agensh:

```bash
uv run --project factory factory import-usage PROJECT_ID /path/to/usage.jsonl \
  --source-id RUN_ID-PROXY_BOOT_ID
```

Giữ cùng source ID cho cùng file generation khi import lại; đổi source ID cho
generation khác. Không cộng snapshot `/usage` vào cùng ledger. Import proxy ledger vẫn là
CLI batch; ACP EventTap là collector live riêng. Không nhập lại cùng usage
qua proxy và native ACP vì chúng là hai nguồn đo của cùng hoạt động. Ledger không có task correlation
được báo unattributed. Input đã gồm cache; reasoning không cộng thêm output.
Final evaluation không cộng vào ngân sách nhóm. Với proxy riêng của từng
generation, đặt `UPSTREAM_FACTORY_ASSIGNMENT` trỏ tới file `proxy-binding.json`
do runner cấp, chỉ mount đọc cho proxy. Truyền `--attempt-id ID --generation GEN`
khi import. Thêm `--snapshot PATH` để đối chiếu số liệu. Lượt bị mất dữ liệu,
file đã rotate và bản ghi không có usage được báo riêng trên tab **Token burn**.

`GET /api/projects/{project_id}/usage` nhận bộ lọc `run_id`, `attempt_id`,
`window_minutes` (0 lấy toàn bộ, tối đa 10.080 phút). Biểu đồ mặc định là 24
giờ, không nội suy thời gian thiếu. Mức đốt token nhóm lấy tối đa 5 phút gần
nhất. Chi phí ước tính chỉ xuất hiện cho các bản ghi có đơn giá khớp tại lúc
ghi nhận. Ví dụ bảng giá thử với đơn vị USD trên một triệu token mỗi loại

```bash
uv run --project factory factory add-price --provider proxy --model sample \
  --version demo-1 --currency USD --effective-at 2026-01-01T00:00:00+00:00 \
  --input-rate 2 --read-rate 0.5 --write-rate 3 --output-rate 6
```

Token đọc và ghi cache được tách khỏi input thường khi tính tiền. Mỗi bản
ghi giữ nguyên phiên bản giá ban đầu. Nếu thiếu chi tiết cache có thể
thay đổi số tiền thì bỏ qua dòng đó khi dự toán. UI tách từng loại tiền
và hiển thị độ phủ. Chẳng hạn `300.000 (1/2)` nghĩa là trong hai bản ghi
đã đo chỉ một bản ghi báo thành phần này. Dấu `—` cho biết chưa có số
đo từ nguồn chuẩn hóa. Đây là ước tính theo cấu hình nội bộ.
Giới hạn mềm có thể bị vượt trong khi request đang chạy.

## Hạn mức và số lượt đồng thời

Trong **Token burn**, owner mở **Hạn mức dự án** để đặt token, số slot, mức
giữ chỗ và cách xử lý khi hết ngân sách. Cấu hình toàn xưởng thuộc tài khoản
quản trị. Giới hạn 0 không đặt trần riêng. Khi tạo run, đặt thêm mức giữ chỗ
hoặc hạn mức thấp hơn. Một lượt gọi model giữ mức lớn hơn của run và dự án.
Checks và đồng bộ Git không giữ chỗ. Worker tính phần đã đo cộng phần giữ chỗ
còn lại tại cả ba cấp trước khi giao việc. Trạng thái unknown giữ nguyên slot
đến khi đối soát. Phần chưa đo được hiển thị riêng.

**Tạm dừng cấp việc** giữ hàng đợi. Run chờ hết thời gian đã cấu hình rồi
hủy lượt chưa kết thúc. Việc đang chạy vẫn có thể dùng token trong lúc chờ.
**Yêu cầu dừng ngay** gửi lệnh hủy khi worker phát hiện hết hạn mức và
giữ clone cùng log để kiểm tra. Run chỉ chuyển sang stopped khi đã đối soát.

Để chạy không đặt trần riêng, giữ **Soft token cap** ở mức mặc định 0.
Nếu run có trần, xem lý do tạm dừng bên dưới **Project Run**. Đợi **Đã pause**
rồi chủ dự án chọn **Tăng ngân sách run**, nhập mức cao hơn hoặc đánh dấu
**Bỏ hạn mức token của run**, ghi lý do và xác nhận. Thao tác này giữ số đã
dùng và hàng đợi. Kiểm tra thời hạn và các hạn mức khác rồi chọn **Resume run**.
Lượt đã bị hủy cần được xem lại và giao lại.

API
`GET /api/projects/{id}/budget` nhận `run_id` tùy chọn. Cập nhật dự án bằng
`PUT /api/projects/{id}/budget`, thay đổi trần của run bằng
`PUT /api/projects/{id}/runs/{run_id}/budget`. Cả hai yêu cầu version hiện tại
và lý do. Xem [hợp đồng cập nhật](../docs/factory-contracts.md#run-session-và-worker).
Runtime chưa bảo đảm được trần input sẽ từ chối strict. Xem thêm
[chính sách proxy riêng](../core/proxy/README.md#dedicated-factory-proxy).

## Kiểm tra

Để kiểm tra nhiều repo trong thời gian dài, xem
[hướng dẫn chạy bền](../docs/factory-operations.md#kiểm-thử-chạy-bền).

```bash
make -C factory setup check test
(cd factory/web && npx playwright install chromium)
make -C factory e2e
```

Để chạy đầy đủ hai DB và Gitea, cung cấp `FACTORY_TEST_MYSQL_URL` dạng
`mysql+pymysql://USER:PASSWORD@HOST:PORT/factory_test` trong môi trường
riêng. **Test xóa rồi tạo lại bảng trong schema factory_test**. Chỉ dùng
MySQL dùng một lần. Cần Docker, image `docker.gitea.com/gitea:1.22.6` và
`python:3.13-slim-bookworm` trên máy. Phiên bản theo digest trong
[workflow](../.github/workflows/ci.yml) và [stack.sh](deploy/stack.sh).

| Lệnh | Môi trường và tác động |
| --- | --- |
| `make -C factory acceptance` | Lint, SQLite, MySQL, Gitea, build, Chromium và axe. Không gọi model |
| `FACTORY_CI_PART=1 make -C factory acceptance-part` | Chạy một phần của bộ trên. Cần đủ `1`, `2`, `3` và `browser` để kiểm tra toàn bộ |
| `make -C factory package-check` | Tạo sdist và wheel tạm, kiểm tra tệp runtime và loại kết quả web. Bước này chạy ở cuối `acceptance` |
| `make -C factory compose-smoke` | Khởi tạo môi trường tạm với hai daemon đặc quyền, nâng cấp, kiểm tra PR và khôi phục sau restart |
| `make -C factory live` | Cần đăng nhập Codex và hai model hỗ trợ reasoning `low`. Dùng quota thật cho hồ sơ agent, delivery, ngân sách, restart và CLI trực tiếp |
| `make -C factory live-browser` | Cần Codex đã đăng nhập, Docker, hai image và Chromium. Một lượt gọi thật để kiểm tra giao việc và duyệt PR qua hai tài khoản trên project tạm |

Trên GitHub, ba nhóm pytest chạy song song với nhóm `browser` phụ trách
lint, build, Chromium và kiểm tra đóng gói. Mỗi nhóm dùng runner và MySQL
riêng. Khi chạy song song ở máy cá nhân, tách cả thư mục làm việc và
MySQL của từng nhóm. Nếu chỉ có một MySQL thử nghiệm, dùng `acceptance`.
Không đặt `--factory-part` khi muốn chạy trọn bộ pytest.

Giữ test discovery trong `factory/tests`. Các clone dưới `out/` có thể
chứa test riêng của dự án. Xem [smoke Codex](../docs/factory-smoke.md)
và [kết quả hiệu năng](../docs/factory-performance.md).

[Bài thử kế hoạch tích hợp](tests/test_live_integrated_plan.py) dùng
Codex thật và Gitea tạm. Lệnh dưới đây phát sinh token. Nó kiểm tra
một PR duy nhất cho nhiều bước, dừng sớm khi bản gốc trượt và giao sửa
từ commit đã review. Chạy từ gốc repo với Docker và Codex đã đăng nhập.

```bash
FACTORY_LIVE_CODEX=1 FACTORY_TEST_GITEA=1 uv run --project factory --locked pytest -c factory/pyproject.toml factory/tests/test_live_integrated_plan.py -q
```

### Smoke tự sửa trên Gitea

[Bài thử tự sửa](tests/test_gitea_repairs.py) tạo repo nguồn, SQLite và Gitea
riêng cho mỗi ca. Dùng Docker cục bộ qua Unix socket và hai image đã nạp ở
trên. Worker chạy CI offline và teardown xóa container, network, volume và
thư mục thử. Hai ca agent tất định nằm trong `acceptance` và dùng 0 token
nhà cung cấp. Có thể chạy riêng từ thư mục gốc:

```bash
env -u FACTORY_TEST_MYSQL_URL FACTORY_TEST_GITEA=1 FACTORY_LIVE_GITEA_REPAIR=0 \
  uv run --project factory --locked pytest factory/tests/test_gitea_repairs.py -qs
```

Mỗi ca bắt đầu với hai lần CI trượt ở head và CI đạt ở base. Ca thứ nhất đạt
ở lượt tự sửa thứ hai và cần owner thứ hai duyệt đúng SHA. Ca còn lại đưa ra
câu hỏi sau hai lần sửa, giữ nguyên nhánh đích và không giao lượt tự sửa thứ ba.
Đối chiếu SHA cha, nhật ký CI, trạng thái PR và nhánh `main` trên cả Gitea lẫn
mirror. Test thường chỉ kiểm tra dữ liệu và lệnh fixture khi tắt Docker.

Để chạy riêng ca trả phí, cần Codex CLI đã đăng nhập và có quyền dùng
`gpt-6.2-sol` với sandbox `workspace-write`. Ca này chạy ba lượt dự kiến,
với ngưỡng mềm 360.000 token và giới hạn 120 giây mỗi lượt Codex:

```bash
env -u FACTORY_TEST_MYSQL_URL FACTORY_TEST_GITEA=1 FACTORY_LIVE_GITEA_REPAIR=1 \
  uv run --project factory --locked pytest factory/tests/test_gitea_repairs.py -qs -k gpt-6.2-sol
```

Bản ghi JSON khi chạy có SHA, PR, token input/output/cache và chi phí ước
tính nếu Factory có đơn giá khớp. Cache đã nằm trong input. SQLite mới
thường chưa có đơn giá nên chi phí tiền có thể chưa xác định.

## Factory tự phát triển chính nó

Factory đã giao Codex thực hiện F37, F17 và F42b trên clone Agensh.
Xem [quy trình review và kết quả](../docs/factory-self-development.md).
Khi checkout có commit mới, dùng **Git tree → Đồng bộ và kiểm tra**.
Thay đổi chưa commit không đi vào mirror. Nghiệm thu cập nhật mirror.
Operator xem lại SHA và tích hợp vào checkout phát triển trong bước riêng.

Đo trên DB thử nghiệm với 20.000 attempt. Lệnh thứ nhất đo tuần tự
theo phạm vi, lệnh thứ hai đo [12 API](../docs/factory-performance.md)
với bốn operator đồng thời, gồm mức tự chủ và dự báo token. Mặc định
dùng SQLite tạm. Khi chỉ định MySQL, dùng riêng schema `factory_test`.

```bash
uv run --project factory --locked python factory/tests/benchmark_attempt_pages.py
uv run --project factory --locked python factory/tests/benchmark_workspace.py
```
