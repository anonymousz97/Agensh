# Xem và tải gói bàn giao

Chủ dự án có thể kiểm tra thay đổi của một lượt đang chờ nghiệm thu hoặc đã
nghiệm thu. Factory đọc hai commit đã ghi trong mirror riêng và tạo gói khi
có yêu cầu. Không cần chạy lại agent, liên hệ nhà cung cấp hay cài thêm dịch vụ.

## Thao tác

1. Mở chi tiết lượt chạy, chọn **Thay đổi code** rồi **Xem gói bàn giao**.
   Đối chiếu dự án, run, trạng thái và cặp SHA. **Chưa nghiệm thu** có nghĩa
   là vẫn phải hoàn tất quy trình review hiện hành.
2. Chọn tệp, bấm **Xem tệp** rồi **Xem diff của tệp**. Tệp đã xóa hiện nội
   dung ở base. Các tệp còn lại hiện nội dung ở head. HTML, SVG và mã nguồn
   luôn hiện dưới dạng văn bản. Tệp đổi tên được ghi thành một lần xóa và
   một lần thêm.
3. Khi có đủ tệp, **Tải ZIP** kiểm tra độ dài và SHA-256 của toàn bộ gói trước
   khi lưu. Dùng HTTPS hoặc localhost để trình duyệt có Web Crypto. Bấm
   **Làm mới gói** để đọc lại khi phiên bản hoặc quyền đã thay đổi.

Gói chứa đúng ba tệp. `manifest.json` ghi dự án, task, run, lượt chạy, thế hệ
worker, trạng thái, base và head đầy đủ cùng danh sách tệp, chế độ Git, dung
lượng và SHA-256 của nội dung xem trước. `checks_passed` đếm các kiểm tra đã
đạt trên head. Khi đã nghiệm thu theo tiêu chí, `product` ghi phiên bản đánh
giá và số tiêu chí đạt. Các trường này không chứa câu lệnh hay ghi chú riêng
của người duyệt. Các trường hợp còn lại có `product` bằng `null`.
`changes.patch` chứa bản vá Git cho
toàn bộ chênh lệch. `SHA256SUMS` ghi mã kiểm tra của hai tệp trên. Gói không
chứa checkout đầy đủ, lịch sử commit, log của worker hay chương trình chạy thử.

Trước khi dùng, giữ gói trong phạm vi dự án. Đối chiếu SHA-256 của ZIP với
giá trị trên giao diện, giải nén vào thư mục trống rồi kiểm tra tại đó.

```sh
shasum -a 256 -c SHA256SUMS
```

Đọc bản vá và đối chiếu `base_sha` trong manifest. Chỉ thử trên bản sao
dùng một lần đang ở đúng commit đó. Ví dụ, thay hai đường dẫn bên dưới bằng
thư mục thử và bản vá vừa xác minh.

```sh
git -C /path/to/disposable-checkout rev-parse HEAD
git -C /path/to/disposable-checkout apply --check /path/to/changes.patch
```

Sau khi đã duyệt nội dung, có thể dùng `git apply` trên bản sao này. Mã kiểm
tra chỉ giúp xác nhận tính toàn vẹn. Bản vá vẫn có thể chứa mã không đáng tin.
Tải gói không đánh dấu hoàn thành, đẩy nhánh, phê duyệt PR hay triển khai.
Mọi yêu cầu về Tester, CI, đường dẫn được bảo vệ và nghiệm thu vẫn áp dụng.

## Điều kiện và giới hạn

- Chỉ chủ dự án được xem và tải. Mỗi yêu cầu kiểm tra lại dự án, task, run,
  lần thực thi, SHA và kết quả CI. Lượt PR cần cả bằng chứng base và head theo
  chính sách của run. Nguồn là mirror của Factory, không dùng thư mục đang
  sửa, bản sao của worker hay thông tin trực tiếp từ máy chủ PR.
- Khi có Tester độc lập, Factory đối chiếu hai phiên khác nhau, kết luận
  đạt và kết quả kiểm tra của cả người viết mã lẫn Tester trên cùng cặp SHA.
  Trong lúc chờ nghiệm thu, nhánh của người viết mã cũng phải trỏ đúng head.
  Lượt giao trực tiếp đã nghiệm thu dùng bộ lệnh đã chạy khi nghiệm thu,
  kể cả khi chủ dự án đổi cấu hình sau đó.
- Khi chờ nghiệm thu, cả nhánh đích và nhánh ứng viên trong mirror phải còn
  trỏ đúng cặp commit. Với lượt đã nghiệm thu, quyết định phải khớp lượt cuối
  của task và head vẫn nằm trong lịch sử nhánh đích. Các bước trung gian đã
  gộp vào một lượt tích hợp dùng gói của lượt tích hợp cuối cùng. Nếu lịch sử
  bị viết lại hoặc không xác minh được, Factory từ chối cấp gói.
- Tối đa 100 đường dẫn, 256 KiB mỗi phiên bản tệp và 3 MiB tổng dữ liệu
  văn bản đầu vào tính cả hai phía. Bản vá tối đa 5 MiB. Diff xem trên màn hình
  có thể được rút gọn ở 150.000 byte. Vượt giới hạn toàn lượt hoặc quá thời
  gian đọc Git sẽ dừng yêu cầu. Có thể thử lại hoặc chia nhỏ thay đổi.
- Factory bỏ qua đường dẫn không an toàn, tên trùng sau chuẩn hóa, liên kết
  tượng trưng, submodule, con trỏ Git LFS, tệp nhị phân, log nhận diện được,
  tệp quá lớn và dữ liệu nghi nhạy cảm ở **cả hai** phiên bản. Giao diện chỉ
  báo số lượng và lý do với các tệp bị ẩn. Vẫn có thể xem từng tệp đủ điều
  kiện. Nếu thiếu bất kỳ tệp nào hay không có thay đổi, không có ZIP.
- Bộ lọc nhận diện nhiều tên tệp cấu hình, dấu hiệu khóa riêng, bí mật có nhãn
  và giá trị nhạy cảm đã biết của tiến trình. Bộ lọc có thể bỏ sót bí mật
  không có dấu hiệu hoặc chặn nhầm mã hợp lệ. Chủ dự án vẫn cần rà soát trước
  khi chia sẻ. Bản tải về nằm ngoài cơ chế thu hồi quyền của Factory.

## API cho chủ dự án

Dùng phiên đăng nhập Factory với tiền tố
`/api/projects/{project_id}/attempts/{attempt_id}/artifact`. Các SHA là giá trị
hex đầy đủ. Trình duyệt chỉ tải dữ liệu khi người dùng yêu cầu.

| Yêu cầu | Dữ liệu |
| --- | --- |
| `GET` tại tiền tố | Truyền `base_sha` và `head_sha` trên query để lấy manifest, số tệp ẩn theo lý do và `download` gồm tên tệp, số byte, SHA-256 hoặc `null`. |
| `GET /files/{file_id}` | Cùng hai SHA. Dùng `files[].id` từ manifest để lấy JSON chứa văn bản và diff tĩnh của một tệp. Không nhận đường dẫn do trình duyệt nhập. |
| `POST /download` | Gửi `X-Factory-Request: 1` và JSON gồm `base_sha`, `head_sha`, `sha256` từ `download`. API tạo lại gói, đối chiếu checksum và trả `application/zip` với `X-Artifact-SHA256`. |

ZIP được tạo trong bộ nhớ. Nhật ký `delivery.artifact_exported` ghi lần cấp
gói, người yêu cầu, phạm vi, SHA, số tệp, dung lượng và checksum. Nhật ký này
không chứa nội dung hay tên tệp và không xác nhận trình duyệt đã lưu thành công.
Khi trạng thái chuyển từ chờ nghiệm thu sang đã nghiệm thu, manifest đổi nên
cần lấy checksum mới.

Thông tin triển khai và phân quyền nằm trong [hướng dẫn Factory](../factory/README.md).
