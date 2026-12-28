# Sao lưu và khôi phục Factory

Dùng CLI cùng phiên bản với dịch vụ, chạy bằng tài khoản vận hành. Mỗi cặp
`FACTORY_DATA` và DB chỉ có một host. Khóa bảo trì dùng chung thư mục dữ liệu,
không ngăn được máy khác ghi thẳng vào MySQL.

## Sao lưu

1. Tạm dừng nhận việc. Đợi agent, kiểm tra và merge hoàn tất. Dừng run
   theo quy trình nếu có thể. Giữ máy cũ và thư mục làm việc cho đến khi
   đã đối chiếu kết quả. Xem [xử lý crash](factory-recovery.md) cho trạng thái
   chưa xác định. Dừng worker, API và các lệnh ghi khác.
2. Dùng thư mục mới ngoài `FACTORY_DATA`, lưu trữ riêng tư, có mã hóa và
   kiểm soát truy cập. Đừng đưa vào Git hoặc web root.

```sh
umask 077
archive="/srv/factory-backups/$(date -u +%Y%m%dT%H%M%SZ)"
factory backup "$archive"
factory verify-backup "$archive"
```

Giữ lại ID, phiên bản ứng dụng và bản sao manifest tin cậy riêng để đối
chiếu. Mã SHA-256 trong manifest phát hiện lỗi truyền dữ liệu. Người thay đổi
được cả manifest và file có thể thay luôn checksum. Chỉ nạp bản sao tin cậy.

Bản sao chứa DB logic, lịch sử Git của mọi ref trong từng mirror, quyền thành
viên, audit, mapping run, phiên, token, bảng giá và các trích đoạn đã lập chỉ
mục. Có thể chứa mã riêng, đường dẫn nguồn, nội dung giao việc và bí mật từng
bị commit hoặc ghi vào trường tự do. Việc lọc log chỉ giảm nguy cơ lộ dữ liệu.
Không kèm mật khẩu tài khoản, browser session, signing key, credentials, cấu
hình máy chủ, checkout, tệp chưa commit, trajectory gốc, volume Gitea, registry
hay dữ liệu ngoài Git như LFS. Vận hành và sao lưu riêng các tài nguyên này.

## Chuyển sang host hoặc DB mới

Dùng đúng revision schema của bản sao. Nếu cần nâng cấp, khôi phục và đối soát
bằng release cũ trước. Đặt `FACTORY_DATA`, `FACTORY_REPOSITORY_ROOT` và kết nối
DB mới. Kiểm tra kỹ đích trống. Có thể đổi giữa SQLite và MySQL. Đặt mật khẩu
mới cho tên operator trong manifest, cấp lại cấu hình nguồn tin cậy cho host.

```sh
factory verify-backup "$archive"
factory init --username "$operator"
factory migrate
factory restore "$archive"
factory serve
```

Thêm `--map-source PROJECT_ID=SOURCE` khi đường dẫn nguồn thay đổi. Lặp lại
cho nhiều project. Restore kiểm tra Git bundle, base SHA và digest evidence.
Nếu kết quả commit DB chưa rõ, giữ nguyên cả DB và mirrors vừa cài để điều tra.
Không xóa mirrors hoặc nhập chồng. Khi cần thử lại, chọn đích sạch khác.

Màn hình chỉ đọc cho phép operator mới kiểm tra lịch sử, task, quyền truy cập,
đồ thị Git, check và token. Tất cả run cũ đều dừng. Lệnh chưa xong bị chặn.
Các attempt đang chạy, chờ, chưa rõ, chờ review hoặc merge có trạng thái
`unknown` cùng audit `restore.held`. Ghi nhận ID, SHA, nhánh, PR và ý định
merge trước khi đối chiếu với dịch vụ cũ. Kiểm tra thủ công từng side effect,
đặc biệt là PR đã merge nhưng máy cũ mất phản hồi. Không retry mù hoặc
cấp chung một nguồn cho hai máy đang chạy.

Chỉ sau khi xác nhận máy cũ đã dừng hẳn, không còn tiến trình ghi, đã giữ
lại mọi thay đổi chưa bàn giao và đã đối chiếu publication, dừng API mới rồi chạy

```sh
factory reconcile-restore "$archive_id" --confirm-old-host-stopped \
  --confirm-publications-reviewed --reason "$reason"
factory reset-password "$member"
```

Cấp lại mật khẩu riêng cho từng thành viên còn quyền. Dịch vụ dùng signing
key mới. Lệnh reconcile xác minh lại base, giữ audit và chuyển việc bị giữ
sang cancelled hoặc failed. Không tự chạy lại check, tạo PR hay gửi merge.
Khởi động API và worker, kiểm tra danh sách thành viên, remap nguồn, thông
tin xác thực và budget, sau đó chủ động bỏ pause. Tạo run mới và chỉ retry
sau khi kiểm tra SHA. Nếu cần nạp ledger mới, đăng ký ID mới và tránh nhập
trùng các khoảng đã ghi nhận.

Dữ liệu từ schema 0025 giữ liên kết giữa các lượt sửa, SHA đã ghim và đối
thoại kiểm thử. Khôi phục giữ lịch sử và đóng câu hỏi sửa đang chờ. Lượt
sửa đã xếp hàng dùng quy trình đối soát lượt đang mở. Sau đối soát, hãy
chủ động giao lại trên môi trường mới.

Từ schema `0026`, archive giữ cả lệnh chuẩn bị, quy trình của run và
liên kết với commit được Tester kiểm tra. Lúc khôi phục, Factory giữ
các commit đã ghép tạm trong Git và đánh dấu các lượt đó cùng lượt đang
chờ thực thi là `unknown`. Sau khi đối soát, các lượt ghép tạm chuyển
sang `failed`, các lượt còn trong hàng đợi chuyển sang `cancelled`.
Factory vẫn tạm dừng. Nhánh đích giữ nguyên. Cần xem lại các bằng chứng
và tạo run mới nếu muốn tiếp tục. Không thể hạ schema khi việc đó làm
mất cấu hình hoặc lịch sử mới.

Từ `0027`, archive giữ `auto_recover` của run và `waiting`, `recovery`
của attempt. Quan sát của worker về tài khoản, model và quota không
nằm trong archive. Sau restore, cần kiểm tra lại công cụ, profile, quyền
và tình trạng run. Việc bật tự phục hồi không cấp quyền chạy lại các lệnh
được khôi phục từ bản sao lưu.

Từ `0028`, bản sao lưu giữ mốc gia hạn `renewed_at` cùng mốc bắt đầu
ban đầu. Restore không cấp thêm thời gian hoặc làm mới ngân sách.

Từ `0029`, bản sao giữ bản chụp đích GitHub của run và bằng chứng đã
đồng bộ trên delivery. Restore xóa quyền xuất bản theo dự án, ngừng lịch
đồng bộ và cả lệnh đóng PR bị từ chối. Kiểm tra trạng thái nhánh, PR,
review và merge trên GitHub trước khi bỏ chế độ giữ. Quản trị viên phải
bật lại GitHub cho dự án trên host mới và tạo run mới. Bản sao không
chứa thông tin đăng nhập của GitHub CLI hay dữ liệu phía GitHub.

Các phiên bản `0030`–`0034` bổ sung kết quả Affected CI, checkpoint, quỹ
token và lịch sử giữ chỗ, đánh giá theo tiêu chí và các bài học đã cấp.
Archive cần được bảo vệ như mã nguồn và ghi chú riêng của chủ dự án.
Ref checkpoint nằm trong Git bundle. Workspace cũ bị cho nghỉ khi khôi phục,
nên không được dùng ref đó để tự phát lại lượt. Kiểm tra quỹ, tài khoản và
quyền người xác minh bài học trước khi giao việc mới. ZIP bàn giao chỉ
được tạo theo yêu cầu từ mirror và bằng chứng còn hợp lệ.
Xem [kiểm thử chuyển máy](../factory/tests/test_delivery_restore.py).

## Kiểm chứng

`factory/tests/test_backup.py`, `test_maintenance.py`, `test_restore.py` và
`test_restore_state.py` kiểm tra lỗi file, khóa, khôi phục qua hai loại DB,
hủy quyền đăng nhập cũ, lệnh pending và merge mất phản hồi. Ngày 2026-12-23,
bản sao schema 0020 từ hệ đang dùng được nạp vào SQLite tạm. Hai project
giữ nguyên SHA, 13 task, 9 run, 16 attempt, 535 event, 51 digest trích đoạn,
10 session, 93 dòng usage và 4.175.410 token. Đã kiểm tra API đọc và lệnh ghi
bị chặn. Chỉ diễn tập mở khóa trên fixture riêng vì máy nguồn vẫn hoạt động.

Sau nâng cấp 0021 cùng ngày, kiểm tra lại bằng `backup`,
`verify-backup` và `restore` vào thư mục trống với thông tin đăng nhập
mới. Bản khôi phục giữ đủ 2 project, 15 task, 11 run, 19 attempt,
589 event, 12 phiên, 12 turn, 71 trích đoạn và 95 bản ghi usage với
4.410.006 token. Đã so sánh liên kết task với attempt nghiệm thu, run
với generation, digest trích đoạn và token của từng dòng. SQLite trả
`ok` cho `integrity_check`. API trả đúng hai head `31719ac615` và
`3ec729bb06`, lần lượt 6 và 8 task đã nghiệm thu. Lệnh mở lại nhận
việc bị chặn với HTTP 409 khi bản khôi phục còn ở chế độ chỉ đọc.
Đây là dữ liệu tại thời điểm sao lưu, trước đồng bộ bản phát hành.

## Hạn giữ log và trích đoạn

Dừng API và worker như khi backup. Xem trước rồi so sánh danh sách attempt,
số byte, số file, số trích đoạn và mục bị bỏ qua. Ví dụ với mốc 30 ngày

```sh
factory retention --project-id "$project" --older-than-days 30
factory retention --project-id "$project" --older-than-days 30 --apply
```

Chỉ log agent, check, transcript, activity, assignment và event ACP đã quá
hạn mới được chọn. Chỉ xét lượt accepted, rejected, cancelled hoặc failed
đã kết thúc đủ lâu, không còn slot hoặc lease, không có lượt cùng task
chưa xong, có run đã stopped hoặc không thuộc run, không chờ tích hợp.
Giữ dữ liệu ACP chưa đóng hoặc lỗi telemetry. Bỏ qua file đặc biệt, liên
kết và đường dẫn bất thường. Không xóa checkout, Git, receipt, audit, token
hay evidence đã lập chỉ mục. Không thể dùng log gốc đã xóa để lập lại chỉ mục.

Muốn bỏ cả nội dung trích đoạn, thêm `--expire-excerpts` vào **cả bước xem
trước và bước áp dụng**. Chỉ áp dụng cho trích đoạn quá hạn, giữ lại digest,
kích thước và thời điểm. UI hiển thị hết hạn. Bản sao cũ vẫn có thể chứa dữ
liệu, cần áp dụng chính sách lưu trữ riêng cho chúng.

Đối chiếu cặp audit `retention.requested` và `retention.applied` theo mã
operation. Nếu thiếu kết quả, kiểm tra dữ liệu trên đĩa rồi xem trước lại.
Lệnh chỉ xử lý phần còn lại. Không có lịch dọn tự động.
