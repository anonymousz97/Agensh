# Nghiệm thu sản phẩm theo từng tiêu chí

Chủ dự án bật **Bắt buộc đối chiếu từng tiêu chí nghiệm thu** khi kết nối
repo hoặc trong **Cấu hình**. Mỗi run mới giữ lựa chọn tại lúc tạo. Công
việc ngoài run dùng chính sách dự án. Factory chặn sửa chính sách trong
lúc còn lượt đang chờ, chạy, chờ duyệt hoặc chưa rõ trạng thái. Dự án
cũ mặc định giữ quy trình cũ.

## Thử trên một công việc

1. Viết mỗi tiêu chí trên một dòng riêng. Có thể dùng số thứ tự hoặc
   dấu đầu dòng. Factory bỏ qua dòng trống và giữ cả những dòng trùng
   nhau ở các vị trí khác nhau.
2. Sau khi worker chuyển lượt sang **Chờ nghiệm thu**, mở **Xem attempt**.
   Đối chiếu diff và kết quả kiểm tra của đúng commit. Với kế hoạch
   tích hợp hoặc song song, lượt cuối hiển thị tiêu chí của mọi bước.
3. Trong **Nghiệm thu sản phẩm**, chọn **Đạt**, **Không đạt** hoặc
   **Chưa thể kiểm tra** cho từng dòng. Ghi điều đã thử và kết quả thực
   tế. Nếu có một lệnh hỗ trợ kết luận, chọn số lệnh tương ứng trong
   **Đối chiếu**. Có thể ghi xác nhận thủ công khi cần quan sát hành vi
   mà bộ kiểm tra chưa bao phủ. Không đưa bí mật hoặc dữ liệu riêng vào
   ghi chú.
4. **Lưu đánh giá** cho phép giữ phần đã kiểm tra và làm tiếp sau.
   Khi còn dòng chưa đạt, vẫn có thể từ chối hoặc yêu cầu sửa theo
   quy trình của lượt. Khi tất cả đạt, chính chủ dự án đã ghi nhận
   bằng chứng mới được duyệt bản đó trong Factory. Chủ dự án khác muốn
   duyệt cần kiểm tra và lưu đánh giá của mình trước.

Ví dụ, tiêu chí “Giữ bộ lọc khi quay lại” có thể có bằng chứng “Lọc theo
trạng thái Đã duyệt, mở chi tiết và quay lại. Trạng thái Đã duyệt vẫn
được chọn và số dòng khớp”. Lệnh thành công chỉ hỗ trợ việc đánh giá.
Factory không suy đoán hành vi sản phẩm từ mã thoát, lời khai agent hay
kết quả Tester.

## Bằng chứng và API

- `POST /api/projects` và `PUT /api/projects/{id}/checks` nhận
  `require_product_acceptance`. Khi cập nhật, gửi cả danh sách lệnh
  của dự án. Bỏ trường này giữ nguyên giá trị hiện hành.
- `GET /api/projects/{id}/attempts/{attempt}` trả
  `product_acceptance` khi có bảng đánh giá. Mỗi dòng có ID, nội dung,
  bước, kết luận và chỉ số lệnh nếu có. Chỉ chủ dự án được đọc ghi chú.
  Lịch sử, sự kiện và dữ liệu PR không chứa ghi chú.
- `PUT /api/projects/{id}/attempts/{attempt}/product-acceptance` nhận
  `head_sha`, `revision`, `version` vừa đọc và `entries` theo đúng thứ tự.
  Mỗi phần tử có `id`, `status` (`pending`, `pass`, `fail`, `blocked`),
  `note` từ 5 đến 500 ký tự và `check_index` tính từ 0 hoặc null.
  Với `pending`, để trống ghi chú và chọn null. Mỗi lần lưu ghi thêm
  một phiên bản. Gửi lại cùng yêu cầu được nhận diện. Hai bản ghi khác
  nhau dựa trên cùng phiên bản không thể cùng thắng.
- Khi bật chính sách, lệnh `POST .../accept` cần `product_version` đã
  lưu, cùng SHA và lý do như trước. Server đối chiếu project, run, task,
  generation, phạm vi bước, tiêu chí, commit và biên nhận lệnh. Thay đổi
  bản bàn giao đòi hỏi đối chiếu lại. Bản ghi đã duyệt giữ phiên bản và
  dấu kiểm tra nội dung bằng chứng.

Mọi điều kiện [CI, Tester, đường dẫn bảo vệ và review PR](factory-delivery.md)
vẫn có hiệu lực. Đánh giá sản phẩm không cập nhật mirror, đánh dấu hoàn
tất hay gửi nội dung lên GitHub. Khi bàn giao PR, worker kiểm lại biên
nhận trước khi tích hợp. Với kế hoạch nhiều bước, biên nhận thuộc lượt
cuối và các bước trỏ về lượt đó qua `integration_id`.

Xem [kiểm thử API và worker](../factory/tests/test_product_acceptance.py)
và [kịch bản trình duyệt](../factory/web/e2e/product.spec.ts).
