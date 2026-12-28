# ADR 002 · Bàn giao qua Pull Request trên GitHub.com

Ngày 28/12/2026 · Quyết định cho v1 trên nhánh phát triển

## Bối cảnh

Factory đã có mirror nội bộ và Gitea riêng từng run. Để chuyển một
thay đổi sang GitHub, kỹ sư phải xuất nhánh rồi tự tạo PR. Một nhóm
dùng chung worker tin cậy muốn đưa đúng bản đã kiểm tra vào repo đã
clone, theo dõi CI và review, rồi nhận kết quả merge về mirror.

## Phạm vi

- Thêm `Run.delivery = "github"` cho checkout local đã clone từ
  GitHub.com. Tắt mặc định. Quản trị viên Factory chỉ định remote,
  `owner/repo`, chế độ nháp và tên các check bắt buộc của dự án.
  Operator chọn kiểu bàn giao khi tạo run. Giữ mặc định của project cũ.
- Worker dùng `gh auth token --hostname github.com` cho cả REST API và
  Git HTTPS. URL SSH chỉ dùng để nhận diện repo. Không dùng SSH agent
  hoặc credential helper của checkout để push. Token chỉ chuyển cho
  client và helper theo đúng URL, không đưa vào argv, DB, log hay web.
  Đây là chế độ cho một tài khoản hệ điều hành tin cậy. Không coi
  biến môi trường đã lọc là sandbox cho mã không tin cậy trên host.
- Chỉ con người merge trên GitHub. V1 xác minh **Create a merge commit**.
  Squash, rebase, merge queue, PR qua fork, GitHub Enterprise Server,
  PAT do người dùng nhập, GitHub App và lệnh merge từ Factory nằm ngoài v1.
- Tái sử dụng CI Docker ngoại tuyến cho base và head, quy trình Tester,
  tối đa hai lượt tự sửa, ngân sách và [một PR cuối cho cả kế hoạch](ADR-001-factory-plan-handoff.md).
  Không dựng Gitea cho run GitHub. Run chỉ chạy checks có thể dùng
  để bàn giao một yêu cầu đồng bộ nguồn có thay đổi.

## Quyền và dữ liệu

Migration `0029` lưu `Project.github_config`, bản chụp `Run.github_config`,
`Delivery.external` và lịch đối soát. Preflight đối chiếu cả URL fetch
và push với cấu hình, quyền push, định danh số của tài khoản và repo,
nhánh đích và SHA của mirror. Ghim danh tính ở lần kiểm tra thành công
đầu tiên. Kiểm tra lại tài khoản, remote và base trước khi dùng model,
rồi đối chiếu lần nữa khi xuất bản. Không tự chuyển đích của run cũ.

Trình duyệt chỉ gửi lệnh đến Factory. Quản trị viên có thể thu hồi cấu
hình để ngừng xuất bản mới. Một owner độc lập với người giao các bước
phải duyệt đúng SHA trong Factory trước khi nghiệm thu. Với thay đổi
đường dẫn bảo vệ, đồng bộ nguồn hoặc lịch sử nhiều commit, cần duyệt
**trước khi push**. Các thay đổi còn lại được mở PR sau khi qua các
điều kiện của run. Duyệt trong Factory không gửi lệnh merge tới GitHub.

## Xuất bản

1. Chỉ bàn giao bản cuối đã qua các lệnh và Tester theo workflow.
   Không tạo PR cho bước trung gian hoặc bản trượt. Ghi nhận tất cả
   commit đi ra, kể cả bản trượt nằm trong lịch sử tự sửa. Đối chiếu
   đường dẫn bảo vệ trên cả lịch sử, gồm cả tệp đã thêm rồi xóa.
   [GitHub Actions có thể chạy ngay khi push](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#push).
2. Yêu cầu `github_base == mirror_base == attempt.base_sha`. Nếu khác
   theo bất kỳ chiều nào, dừng, đồng bộ và kiểm tra lại. Không thay đổi
   checkout của operator. Chỉ tạo `refs/heads/factory/<attempt_id>` từ
   SHA đã ghim trong mirror. Không thay thế ref đã có, không đẩy tag
   hoặc nhánh đích.
3. Ghi ý định trước từng tác động. Nếu mất phản hồi, đối chiếu ref và
   PR ở mọi trạng thái theo repo, tác giả, nhánh, SHA và dấu nhận diện
   của attempt. Không lặp POST khi chưa xác nhận. Nội dung PR chỉ gồm
   ID, SHA và kết quả tổng hợp, không chép lệnh, log hay hội thoại.
4. Owner từ chối hoặc yêu cầu sửa sẽ xếp lệnh đóng PR còn mở của đúng
   revision. Không đóng PR đã merge hoặc đã bị thay đổi. Chặn bàn giao
   thay thế khi chưa xác minh xong PR cũ.

## Đồng bộ và nghiệm thu

Worker định kỳ đồng bộ và nhận yêu cầu làm mới từ UI. Tách quan sát
`external.state` khỏi trạng thái nghiệm thu. Thiếu dữ liệu, lỗi quyền
và kết quả cũ phải hiển thị rõ. PR bị đóng chưa merge không được tính
hoàn tất. Khi [GitHub giới hạn lượt gọi API](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api#handle-rate-limit-errors-appropriately),
worker chờ theo chỉ dẫn của GitHub. Yêu cầu đồng bộ thủ công không rút
ngắn thời gian chờ của PR đó, kể cả sau khi worker khởi động lại.

- **Test local luôn bắt buộc.** Worker chạy các lệnh nghiệm thu trong
  Docker ngoại tuyến trên base và head, ghim image và SHA. Kết quả
  GitHub không thay thế các biên nhận này. Một lần chạy tùy ý trên máy
  cá nhân cũng không thể dùng để đánh dấu đạt. Nếu test base trượt,
  worker dừng trước khi khởi chạy agent triển khai.
- [Affected CI](../factory-affected-ci.md) cho biết phần thay đổi và
  lệnh liên quan. Việc ưu tiên thứ tự chỉ áp dụng cho kiểm tra cục bộ
  phù hợp. Trên PR, bộ lệnh, thứ tự và yêu cầu Docker giữ nguyên.
  [Tiếp tục từ checkpoint](../factory-checkpoints.md) chỉ áp dụng cho
  GitHub khi chưa có ý định xuất bản và phải chạy lại cả base và head.
- **CI GitHub mặc định để tham khảo.** Có dự án không bật Actions, có
  job preview phụ thuộc dịch vụ bên ngoài và có workflow chỉ báo trên
  bản ghép thử. Một kết luận CI gộp sẽ che mất lệnh nào thực sự liên
  quan đến thay đổi. Với `required_checks: []`, các lỗi này hiển thị riêng.
  Thiếu kết quả và không có quyền đọc được ghi nhận riêng, không tính
  là đạt. Các yêu cầu bảo vệ nhánh trên GitHub vẫn có hiệu lực khi merge.
- Khi cần thêm CI GitHub, quản trị viên liệt kê tên Check Run hoặc
  context của commit status. Run chụp danh sách này khi tạo. Mỗi tên
  phải có kết quả `success` trên chính head và mọi kết quả trùng tên
  đều phải đạt. Thiếu, chưa xong, bỏ qua, lỗi, không đọc đủ trang hay
  sai SHA đều chặn nếu đã yêu cầu CI GitHub.
- Xác minh PR cuối cùng còn đúng danh tính và chính xác `head_sha`.
  Một commit mới có chứa SHA đã duyệt vẫn là bản khác. Luôn cần một
  review GitHub độc lập còn hiệu lực trên commit đó, kể cả khi chỉ
  dùng test local. Review cũ, bị rút hoặc có yêu cầu sửa đang mở đều
  chặn nghiệm thu.
- Chỉ ghi nhận merge khi GitHub trả `merged` và [SHA kết quả](https://docs.github.com/en/rest/pulls/pulls#get-a-pull-request).
  Cần định danh tài khoản `merged_by` loại `User`. Bot hoặc người merge
  không xác định cần được đối soát. Loại tài khoản không chứng minh
  được thao tác đã thực hiện bằng giao diện hay qua một công cụ khác.
  Fetch vào kho đối tượng của mirror, xác minh đúng hai parent theo
  thứ tự `[base_sha, head_sha]`, cây tệp trùng head và nhánh đích còn
  trỏ tới merge commit. Sai nhánh, đổi base, squash, rebase hoặc nhánh
  đã tiến thêm đều giữ lại để đối soát.
  Nếu không thể nghiệm thu, owner xác nhận SHA merge đã quan sát và ghi
  lý do để kết thúc lượt mà không thay đổi mirror hay tính hoàn thành.
- Khóa tích hợp theo project. Kiểm lại quyền, phiên bản task, generation,
  CI, xác nhận đường dẫn bảo vệ và toàn bộ chuỗi Tester. Ghi biên nhận
  trước khi cập nhật ref theo giá trị cũ. Sau khi xác minh mirror, gắn
  `accepted_attempt_id`, đánh dấu task `done` và kế hoạch `completed`
  trong cùng giao dịch. Giữ riêng SHA đã kiểm tra và SHA đã merge.
- Khi khôi phục backup, giữ bằng chứng, dừng các lệnh đối soát cũ
  và yêu cầu quản trị viên bật lại GitHub trên host mới.

## Kiểm chứng

Dùng repo Git tạm và GitHub giả lập phía server cho pytest và Playwright.
Kiểm tra mất phản hồi, khởi động lại, từ chối và sửa, thay đổi quyền,
đổi nhánh và SHA, sai bằng chứng, quá trình chốt nhiều bước và tính
bất biến của checkout nguồn. Chỉ chạy smoke GitHub thật khi người vận
hành chủ động chọn một repo thử nghiệm. Xem [hướng dẫn vận hành](../factory-delivery.md).
