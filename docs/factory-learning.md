# Bài học từ công việc đã nghiệm thu

Chủ dự án có thể lưu lại một tình huống đã kiểm chứng, cho phép dùng làm
gợi ý ở các lượt sau và theo dõi công việc nào đã nhận gợi ý đó. Mặc định
danh sách trống. Mỗi lần xác minh là một quyết định riêng của chủ dự án.

## Từ một ví dụ đến các lượt tiếp theo

1. Mở **Giao việc → Xem attempt** của một lượt đã nghiệm thu. Với kế hoạch
   tích hợp hoặc song song, chọn lượt cuối. Mở **Ghi lại bài học từ lượt
   đã nghiệm thu**, chọn lệnh kiểm tra, ghi một câu ngắn rồi **Lưu đề xuất**.
2. Vào **Agents & Models → Bài học**. Chọn **Xem nguồn** để đối chiếu
   commit, tiêu chí, số lệnh và bằng chứng. Ví dụ, “Khi bỏ bộ lọc, danh
   sách trở lại đủ 12 mục” chỉ có ích nếu chính ví dụ này được kiểm tra.
   Mã thoát thành công không chứng minh nội dung câu ghi chú. Chủ dự án
   chịu trách nhiệm xác minh mối liên hệ này.
3. Chọn **Xác minh → Cho phép dùng lại** để bật gợi ý trên các lượt giao
   mới. Người đề xuất có thể xác minh nếu vẫn là chủ dự án. Các yêu cầu
   duyệt độc lập của bản bàn giao gốc vẫn áp dụng đầy đủ.
4. Chọn **Cập nhật** rồi bấm vào số lượt nhận để mở từng lượt và xem kết
   quả. **Lưu trữ → Ngừng cấp bài học** ngăn các lần cấp tiếp theo. Nội
   dung đã gửi tới một phiên đang chạy không thể thu hồi. Để cập nhật nội
   dung, tạo đề xuất mới và lưu trữ bản cũ.

Chỉ ghi quan sát có thể chia sẻ với nhà cung cấp model của dự án. Tránh
thông tin riêng, bí mật, lệnh và log. Máy chủ kiểm tra một số dấu hiệu
thông tin xác thực, không thể xác định mọi bí mật trong văn bản tự do.

## Điều kiện cấp gợi ý

- Máy chủ kiểm tra trạng thái hoàn tất của task, đúng attempt đã nghiệm
  thu, project, run, generation, base, head, quyết định duyệt và toàn bộ
  biên nhận kiểm tra. Khi áp dụng, cần thêm [đánh giá từng tiêu chí](factory-product-acceptance.md)
  và biên nhận đã ghép PR. Với GitHub, hệ thống còn đối chiếu review và
  các check bắt buộc trên đúng head.
- Mỗi lượt sử dụng tối đa ba đề xuất xác minh gần nhất, cùng dự án, loại
  công việc và cùng danh sách lệnh theo thứ tự. Mọi run phù hợp đều có
  thể nhận. Đề xuất phải được xác minh trước khi giao lượt. Nếu nguồn,
  bằng chứng hoặc quyền người xác minh thay đổi thì gợi ý mất hiệu lực.
  Lượt đang chuẩn bị bị chặn trước khi chạy nếu nội dung đã chọn bị thu hồi.
- Chỉ cấp cho agent có quyền ghi. Không cấp cho Planner, Reviewer, Tester,
  lượt đồng bộ, kiểm tra thuần hoặc bước tiếp tục chỉ chạy lại kiểm tra.
  Prompt chứa quan sát, SHA và số lệnh dưới dạng dữ liệu tham khảo. Worker
  không chép lệnh, kết quả thô hoặc ghi chú nghiệm thu vào gợi ý.
  Không thay đổi hồ sơ agent, trọng số model, ngân sách, quyền hay cổng
  nghiệm thu. Chi phí ngữ cảnh theo cơ chế đo token sẵn có.
- Cấp gợi ý được ghi một lần theo attempt, generation và phiên bản bài học
  khi khởi chạy trực tiếp hoặc khi cấp quyền cho ACP. Số việc đã nghiệm
  thu tính mỗi task một lần. Các lượt lỗi hoặc bị từ chối được đếm riêng,
  kể cả nếu một lượt sau của task đó thành công. Các số này mô tả kết quả
  quan sát được, không cho biết gợi ý nào đã gây ra thành công.

## API chủ dự án

Dùng đường dẫn gốc `/api/projects/{project_id}/lessons`.

| Thao tác | Dữ liệu |
| --- | --- |
| `POST` | `attempt_id`, `head_sha`, `check_index` tính từ 0, `observation` một dòng 10–500 ký tự |
| `GET` | `retired=true` để xem lưu trữ. `offset` bắt đầu từ 0. Mỗi trang tối đa 12 dòng và cờ `more` |
| `POST /{id}/verify` hoặc `POST /{id}/retire` | Gửi lại `revision` và `status` đã đọc. Hai quyết định khác nhau trên cùng bản cũ không thể cùng thắng |
| `GET /{id}/uses` | Lịch sử cấp gợi ý, phân trang bằng `offset`. Mở chi tiết từng lượt để xem bằng chứng |

Gửi lại cùng nội dung và bằng chứng trả về bản đã lưu. Bản đã lưu trữ
không tự hoạt động lại. Các sự kiện kiểm toán lưu định danh và phạm vi,
không lưu văn bản quan sát. Kiểm thử tham khảo trong
[test_learning.py](../factory/tests/test_learning.py) và
[learning.spec.ts](../factory/web/e2e/learning.spec.ts).
