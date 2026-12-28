# Nghiệm thu thay đổi trong Factory

| Kiểu bàn giao | Kiểm thử bắt buộc | Người tích hợp |
| --- | --- | --- |
| Mirror nội bộ | Các lệnh của dự án trên host | Chủ dự án duyệt vào mirror |
| PR Gitea | Docker ngoại tuyến trên base và head, các trạng thái của Gitea riêng | Worker sau khi owner độc lập duyệt |
| PR GitHub.com | Docker ngoại tuyến trên base và head, cộng các check GitHub được chỉ định | Con người merge trên GitHub. Worker đối chiếu rồi cập nhật mirror |

## PR GitHub.com

Xem [ADR 002](decisions/ADR-002-github-pr-delivery.md). Tính năng trên
nhánh phát triển dành cho worker native, một host, repo và tài khoản hệ
điều hành tin cậy. Không dùng với code không tin cậy, máy chia sẻ giữa
khách hàng hoặc image Compose chưa có GitHub CLI.

### Chuẩn bị

1. Nâng API, worker và web cùng phiên bản. Chạy migration đến `0034`.
   Cấu hình đích GitHub có từ `0029`.
   Dùng checkout local có nhánh đích tồn tại. Cả fetch URL và push URL
   của remote phải trỏ tới cùng `owner/repo` qua HTTPS hoặc Git SSH
   trên github.com, không kèm thông tin đăng nhập. Nhánh đích không
   được nằm trong `factory/`.
2. Trên máy worker, dùng `gh auth login --hostname github.com` và
   `gh auth status --hostname github.com`. Cần quyền push nhánh, mở
   và đóng PR, đọc PR và review. Tài khoản cần đọc được Checks và
   commit statuses khi dự án đặt check GitHub bắt buộc. Cho phép merge
   commit trên repo. Dùng SSH URL được, worker vẫn dùng HTTPS khi push.
3. Chuẩn bị Docker và image `python:3.13-slim-bookworm`. Chọn lệnh chạy
   được trong image này khi không có mạng, không chạy setup của host
   hoặc tải submodule. Thử trên cả bản gốc và bản thay đổi.
4. Admin mở **Cấu hình → Cho phép mở PR trên GitHub.com**. Kiểm tra
   repo, remote, chế độ nháp và danh sách check. Bật cho dự án nghĩa là
   operator của dự án có thể tạo run sử dụng tài khoản GitHub của worker.
   Các workflow GitHub có thể chạy ngay khi push, kể cả với PR nháp.
   Tắt cấu hình sẽ ngăn các lần xuất bản mới. Kiểm tra thủ công các
   thao tác đang gửi và PR đã mở khi thu hồi quyền.
5. Chọn **Tạo run → PR GitHub**, đặt thời hạn đủ cho review, chạy
   preflight và kiểm tra tên tài khoản. Giá trị mặc định là PR nháp.
   Thời hạn vẫn tính khi tạm dừng. V1 chỉ hỗ trợ gia hạn run local.
   Nếu GitHub, tên repo, ID tài khoản hoặc SHA nhánh đích không khớp
   mirror, kiểm tra lại cấu hình và đồng bộ trước khi tiếp tục.

### Dùng test local hay chờ GitHub CI

Để trống **Check bắt buộc trên GitHub** khi dự án dùng test local trên
worker. Luôn đối chiếu mã thoát, danh sách lệnh, Docker image và SHA
ở cả base và head. Kết quả chạy tay và log do agent tự báo không thay
thế biên nhận worker. Với lượt triển khai trên GitHub, worker chạy test
base trước khi gọi model, dừng nếu trượt và dùng lại đúng biên nhận đó
khi kiểm tra head. Bước lập kế hoạch chỉ đọc không tạo PR.

Chọn lệnh local kiểm chứng trực tiếp tiêu chí giao việc, gồm cả ca hồi
quy của lỗi vừa sửa. Nếu cần xác minh migration với MySQL hoặc build
trên Node mà image offline không có, hãy yêu cầu đúng job đó trên
GitHub. Với job preview hay lỗi do môi trường, xem log để phân biệt lỗi
của thay đổi với lỗi hạ tầng. Việc job không ổn định tự nó chưa đủ để
bỏ một điều kiện nghiệm thu.

| Tình huống | Kết quả sau khi test local đạt |
| --- | --- |
| Danh sách trống, chưa bật Actions hoặc không đọc được Checks | Ghi nhận thiếu dữ liệu. Không cần chờ CI GitHub |
| Chỉ yêu cầu `unit`, `unit` đạt và preview lỗi | Hiện lỗi tham khảo trong chi tiết PR. Điều kiện CI đạt |
| Yêu cầu `unit` nhưng không thấy kết quả đúng SHA, bị skipped, đang chạy hoặc trượt | Chờ `unit` đạt trên head |
| Có nhiều kết quả cùng tên | Tất cả kết quả hiện hành của tên bắt buộc phải là `success` |
| GitHub xanh nhưng thiếu test local, sai image hoặc sai SHA | Chặn nghiệm thu |

Mỗi dòng là tên [Check Run](https://docs.github.com/en/rest/checks/runs#list-check-runs-for-a-git-reference)
hoặc context của [commit status](https://docs.github.com/en/rest/commits/statuses#get-the-combined-status-for-a-specific-reference),
phân biệt chữ hoa và chữ thường. Chỉ chọn job có báo cáo trên head của
PR. Danh sách trong Factory không thay đổi quy tắc bảo vệ nhánh, danh
tính ứng dụng được phép ghi check hay quyền merge trên GitHub. Hãy cấu
hình các giới hạn đó trong repo.

Thay đổi cấu hình GitHub sẽ áp dụng cho run mới. Khi cấu hình dự án
khác bản đã chụp, run cũ dừng giao việc và xuất bản mới. Các PR đã mở
giữ điều kiện nghiệm thu ban đầu. Việc bỏ một check khỏi danh sách
không giúp vượt qua check đang trượt trên PR đã mở.

### Từ commit đến nghiệm thu

- Lượt trượt ở lại mirror. Kế hoạch tích hợp và song song chỉ mở PR cuối
  đã qua các bước Tester. Lịch sử push chứa cả commit trung gian đã sửa.
  Giới hạn 256 commit, 1.000 đường dẫn và 4 MiB dữ liệu đường dẫn.
- Với đồng bộ nguồn, nhiều commit hoặc đường dẫn bảo vệ, chủ dự án độc
  lập mở **Xem lịch sử sẽ đẩy**, kiểm tra từng diff và xác nhận trước
  khi chọn **Duyệt để mở PR**. Thay đổi một commit thông thường có thể
  mở PR tự động khi đạt. Khi đó chọn **Duyệt trong Factory**. Tất cả PR
  vẫn cần quyết định độc lập trong Factory trước khi nghiệm thu.
- Mở liên kết từ **Tiến độ**, **Git tree** hoặc chi tiết lượt bàn giao.
  Chuyển bản nháp sang **Ready for review**. Cần một review còn hiệu lực
  trên chính head của người dùng khác tác giả PR với vai trò GitHub
  `OWNER`, `MEMBER` hoặc `COLLABORATOR`. Giải quyết các yêu cầu sửa đang
  mở rồi chọn **Create a merge commit** trên GitHub bằng tài khoản
  người dùng. Factory giữ lại để đối chiếu nếu người merge là bot hoặc
  thiếu định danh.
- Worker đọc lại PR sau khoảng 90 giây hoặc khi owner chọn **Đồng bộ
  GitHub**. Giữ run đang chạy hoặc tạm dừng. Worker fetch đối tượng merge,
  kiểm tra hai parent theo thứ tự base rồi head, nội dung cây và nhánh
  đích hiện tại. Chỉ khi mirror cập nhật đúng và biên nhận được ghi, task
  mới được tính hoàn tất. Checkout của operator giữ nguyên.
- Nếu PR bị đóng, squash, rebase, đổi SHA, đổi nhánh đích hoặc nhánh
  đích đã tiến tiếp, xem [đối soát GitHub](factory-recovery.md#đối-soát-github).

### Kiểm chứng GitHub

Chạy từ thư mục gốc. Nhóm test này dùng Git tạm và API GitHub giả lập.
Đặt `FACTORY_TEST_GITEA=1` nếu đã chuẩn bị Docker để chạy thêm CI thật
và kiểm tra Git HTTP có xác thực qua một máy chủ Gitea tạm trên loopback.
Run GitHub thật không phụ thuộc Gitea.

```sh
uv run --project factory --locked pytest -c factory/pyproject.toml factory/tests/test_github_*.py -q
make -C factory web
npm --prefix factory/web run test:e2e -- github.spec.ts
```

Lệnh sau **thực sự đẩy một nhánh** và mở rồi đóng một PR nháp, không
merge. Chỉ chạy trên repo private dùng riêng để thử, có nhánh mặc định
`main` và hỗ trợ draft PR. Tắt các workflow có tác dụng phụ trước khi
thử. Lệnh giữ lại nhánh và PR để đối chiếu. Nếu mất phản hồi, kiểm tra
chúng trên GitHub trước khi chạy lại.

```sh
FACTORY_GITHUB_SMOKE_REPO=owner/disposable-repo make -C factory github-smoke
```

## Điều kiện của một PR Gitea

Mỗi run Gitea dùng repository private riêng, tạo từ mirror của dự án.
Runner dùng cổng loopback của container đã xác minh nhãn. Không có bước
đẩy thay đổi sang repository nguồn.

Factory đặt ba trạng thái bắt buộc trên PR. `factory/current-base` kiểm tra
bản gốc, `factory/acceptance` kiểm tra bản đề xuất và `factory/review` phản ánh
quyết định của người duyệt. Cả ba phải do tài khoản dịch vụ của run ghi.
Runner yêu cầu một approval độc lập, tắt push trực tiếp lên nhánh chính và
chỉ gửi lệnh fast-forward với `head_commit_id` đã duyệt. Workflow và review
của các pack benchmark vẫn có hành vi mặc định cũ.

## Phiên Tester và sửa theo nhận xét

Khi chọn quy trình có Tester, worker xác minh nhánh đích và chạy CI của
bản gốc trong container ngoại tuyến trước khi giao agent lập trình. Khi
cần Tester, worker giữ commit của Developer trong mirror ở trạng thái
`tested`. Tester đọc đúng SHA trong phiên riêng. Bản duyệt vẫn cần đủ
kết quả CI của base và head, đúng image, generation và lệnh của run.

Với kế hoạch `integrated` hoặc `parallel`, các bước giữa nằm trên nhánh riêng. Chủ dự án
độc lập duyệt một PR tổng hợp cuối cùng, bao gồm việc xác nhận thay đổi
đường dẫn bảo vệ. Các bước trước chỉ được ghi nhận đã nghiệm thu sau khi
xác minh Gitea đã merge đúng SHA và mirror cập nhật thành công.

**Yêu cầu sửa và giao lại** đóng PR bị từ chối trên Gitea riêng sau khi
kiểm tra tác giả PR, nhánh và SHA. Worker tiếp tục trên commit đã review.
Nếu quyền, revision hoặc bằng chứng thay đổi, lệnh dừng để đối soát.
Không có lệnh tự đẩy thay đổi về nguồn bên ngoài.

## Kiểm chứng với Gitea 1.22.6

Ngày 2026-12-23, trên một repository dùng một lần, sau khi approve commit A
rồi push B, lần đọc đầu tiên trả về `APPROVED`, `stale=false` và
`dismissed=false` với `commit_id` vẫn là A. Với `dismiss_stale_approvals`
và cả ba status được đặt thành công trong probe, API nhận merge B khi chỉ có
approval A. Phép thử không tác động tới repo nguồn.

Cấu hình mới bật cả `ignore_stale_approvals` và `dismiss_stale_approvals`.
Khi lặp lại, đã thấy cả hai trường hợp cờ vẫn false hoặc đã chuyển true.
Không dựa vào thời điểm Gitea đồng bộ hai cờ này. Factory đối chiếu trực tiếp
người duyệt, review ID, commit ID, quyết định cuối cùng, head, base và
trạng thái CI ngay trước khi merge. Lệnh cố tình ghim SHA A sau khi push B
bị Gitea từ chối. Khi đủ bằng chứng cho B, merge commit trùng SHA B.

Trong lần thử nâng cấp Linux, API đã đọc được ref trước khi tác vụ nền
xử lý push hoàn tất. Gitea trả HTTP 405 khi nhận lệnh merge, task vẫn chờ
duyệt. Sau mỗi push, Factory đợi `gitea manager flush-queues` xác nhận trên
đúng container riêng của run rồi mới kiểm tra SHA và mở PR. Lệnh này yêu
cầu Gitea [xử lý hàng đợi đồng bộ](https://github.com/go-gitea/gitea/blob/v1.22.6/modules/queue/manager.go#L77-L91).
Không tự gửi lại merge chỉ vì nhận 405. Bốn run riêng liên tiếp sau sửa
đã merge đúng SHA, các thử nghiệm luôn dùng tài khoản thứ hai để duyệt.
Nếu không xác nhận được publication, xem [quy trình đối soát](factory-recovery.md).

Chạy lại kiểm chứng từ thư mục gốc, với Docker và hai image cục bộ đã có.

```sh
FACTORY_TEST_GITEA=1 uv run --project factory --locked pytest -c factory/pyproject.toml \
  factory/tests/test_forge_policy.py factory/tests/test_stack.py \
  factory/tests/test_isolated_ci.py -q -s
```
