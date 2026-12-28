# Vận hành Factory bằng Compose

Bản này phục vụ một nhóm tin cậy trên một máy Linux. Muốn chạy trực tiếp
trên macOS hoặc Linux, xem [hướng dẫn cục bộ](../factory/README.md).
Các lệnh dưới đây dùng Bash từ thư mục gốc Agensh.

## Thời gian chạy

Mặc định cả CLI và Compose tính timeout của việc giao trực tiếp từ lịch sử
dự án. Nếu đã dùng mẫu cũ có `export FACTORY_TASK_TIMEOUT=300`, bỏ dòng
đó và chạy `unset FACTORY_TASK_TIMEOUT` trước khi tạo lại worker để
bật tính tự động. Giữ biến nếu muốn cố định thời gian chạy mỗi tiến trình
từ 1 đến 86.400 giây. Project Run dùng cấu hình được lưu riêng lúc tạo.

## Trước khi cài

- Chọn máy hoặc VM dành riêng cho nhóm, cấp đủ ổ đĩa cho MySQL, hai kho
  image, Git mirrors, checkout từng attempt, log và backup. Bắt đầu với
  2 slot. Môi trường thử dùng Docker Desktop, engine Linux ARM64 có khoảng
  8 GB RAM. Đây là cấu hình đã thử, chưa phải khuyến nghị tải tối đa.
- Cài Docker Engine và plugin Compose hiện đại có BuildKit, `--wait` và
  `start_interval`, cùng Bash, Git, curl, Python 3 và một tài khoản vận
  hành không phải root có quyền dùng Docker. Đảm bảo UID sở hữu thư mục cài
  và repo đầu vào. Không dùng chung `FACTORY_HOME` giữa nhiều máy.
- Host cần truy cập các registry Docker, GHCR, Gitea, PyPI, npm, Debian và
  nguồn bộ lọc seccomp khi build. Codex cần đăng nhập riêng và kết nối được
  provider. Dịch vụ CI không cần mạng để chạy check.
- Chỉ đưa mã và lệnh kiểm thử tin cậy vào hệ thống. PR mode cô lập lệnh CI.
  Worker vẫn nắm thông tin xác thực, quyền Git và quyền điều khiển daemon.
  Local checks chạy ngay trong worker. Không chia sẻ host cho tenant đối
  nghịch và không công bố API trực tiếp ra Internet.

### Các ranh giới quyền

| Thành phần | Tài nguyên |
| --- | --- |
| API và web | Cổng duy nhất trên loopback, dữ liệu và mirror, thư mục nguồn chỉ đọc, tài khoản DB ứng dụng. Không có Docker socket, Codex CLI hoặc home của worker |
| MySQL 8.4 | Volume riêng, không publish cổng. Mật khẩu root chỉ cấp cho DB |
| Worker | Không chạy root, bỏ toàn bộ capabilities, bật no-new-privileges, chỉ có socket hai daemon chuyên dụng, dùng chung loopback với control |
| Control | Docker-in-Docker quản lý Gitea của từng run. Chỉ lắng nghe qua Unix socket. Gitea dùng cổng loopback nội bộ thay đổi theo run |
| CI | Docker-in-Docker không nối mạng. Từng check dùng snapshot sạch, không có secrets, socket hay mount từ host, UID 65534, tmpfs và giới hạn tài nguyên |

Hai service `control` và `ci` cần **privileged**. Chúng có volume riêng, không
gắn thư mục hay socket Docker của máy chủ. Đây là quyền mạnh, chỉ chạy trên
máy được quản trị cho mục đích này. Xem hướng dẫn Docker về
[Docker-in-Docker](https://docs.docker.com/engine/security/rootless/tips/#rootless-docker-in-docker)
và [quyền truy cập daemon](https://docs.docker.com/engine/security/protect-access/).

Worker cần hỗ trợ user namespaces để chạy [sandbox của Codex](https://learn.chatgpt.com/docs/agent-approvals-security).
`worker_profile.py` kiểm tra digest profile mặc định của Moby, cho phép
tạo user namespace và các thao tác mount của bwrap. Profile này áp dụng
cho worker. Kiểm tra thay đổi profile khi nâng Docker. Nếu kernel, AppArmor
hoặc chính sách tổ chức không cho phép, preflight báo lỗi. Dùng máy tương
thích. Không tắt sandbox để làm cho preflight qua.

Sau khi khởi động cụm và trước khi đăng nhập Codex, kiểm tra trực tiếp
trên worker đang chạy. Dùng đúng `FACTORY_HOME` của cụm.

```bash
factory/deploy/stack.sh check-sandbox
```

Lệnh chỉ chạy chương trình thử trong thư mục tạm, không gọi model. Kết quả
`Codex sandbox OK` xác nhận ghi được trong vùng làm việc và không ghi được
vào thư mục cha. Nếu thấy `Codex sandbox mount denied`, quản trị viên cần
kiểm tra chính sách của máy và container. Trạng thái healthy của API và
worker chỉ xác nhận kết nối và heartbeat. Khi quyền mount bị từ chối rõ
ràng hoặc phép thử ranh giới ghi thất bại, Factory dừng khởi động run
ngay cả khi bật tự phục hồi. Thử lại trên worker tương thích.

## Khởi tạo

Xem [env.example](../factory/deploy/env.example). Chỉ đặt cấu hình không bí mật
trong biến môi trường. Chọn đường dẫn mới ngoài Git, tên user và cổng còn trống.
Giữ các biến này nhất quán giữa các lần vận hành.

```bash
source factory/deploy/env.example
factory/deploy/stack.sh init
factory/deploy/stack.sh status
curl -fsS "http://127.0.0.1:$FACTORY_PORT/readyz"
```

`init` tạo mã instance riêng, mật khẩu ngẫu nhiên, build hai image, tạo volume,
nạp Gitea và Python vào đúng daemon, bootstrap operator, chạy migration và đợi
dịch vụ sẵn sàng. Không chạy `init` đè thư mục cũ. Nếu đứt khi tải image sau
khi đã tạo đủ tệp, kiểm tra Docker context, file instance và secrets rồi tiếp
tục bằng `build`, `bootstrap`, `start`.

Mở địa chỉ localhost ở trên, bỏ phần `/readyz`. Khi máy chủ ở xa, dùng SSH
tunnel hoặc VPN kèm reverse proxy TLS được quản trị. Với cổng mặc định có
thể dùng `ssh -L 8787:127.0.0.1:8787 user@host` rồi mở
[http://127.0.0.1:8787](http://127.0.0.1:8787). Khi kết thúc TLS ở proxy,
đảm bảo ứng dụng biết đúng host, scheme và origin, chỉ tin proxy của mình
và đặt `FACTORY_SECURE_COOKIE=1`. Smoke của bản này dùng loopback.

Tài khoản ban đầu là `operator` hoặc giá trị `FACTORY_OPERATOR` lúc init.
Đọc `$FACTORY_HOME/secrets/operator` trong môi trường riêng, lưu mật khẩu
vào kho bí mật. Chỉ lệnh init nhận tệp này. Sau khi đổi mật khẩu, bản ban
đầu không còn hiệu lực. Không gửi tệp qua chat hoặc commit vào repo.

`secrets/db` và `secrets/root` phải giữ nguyên qua restart. Thư mục cha có
quyền 0700. Từng file cho DB cần đọc được bởi UID của dịch vụ trong container
vì [Compose gắn secret dưới dạng file](https://docs.docker.com/compose/how-tos/use-secrets/).
Không chép các file này sang thư mục chung. Thay mật khẩu DB đòi hỏi cập nhật
tài khoản trong MySQL và file tương ứng trong cùng cửa sổ bảo trì.

### Tài khoản nhóm và Codex

```bash
read -rs -p 'Mật khẩu mới cho reviewer: ' pass
printf '%s\n' "$pass" | factory/deploy/stack.sh admin add-user reviewer --password-stdin
unset pass
factory/deploy/stack.sh login
factory/deploy/stack.sh compose exec worker codex login status
```

Lệnh `login` dùng xác thực thiết bị của Codex. Hoàn tất đăng nhập bằng tài
khoản dành riêng cho worker. Không chuyển cả home Codex cá nhân sang máy
chạy dự án. CLI lưu cấu hình trong `$FACTORY_HOME/worker`. Worker kiểm tra
phiên bản, đăng nhập và sandbox định kỳ. Có thể mất một phút để Giao việc
cập nhật. `checks` và đồng bộ Git dùng được trước khi cấp model.

Operator tạo project rồi cấp quyền thành viên. Viewer được đọc, operator
theo project được vận hành, owner được sửa cấu hình và nghiệm thu. Để
duyệt PR cần một owner khác người yêu cầu thực thi. Gỡ quyền ngay khi
thành viên rời nhóm. Đổi mật khẩu thành viên bằng `admin reset-password
reviewer --password-stdin` theo cùng cách như trên. Đổi mật khẩu bootstrap
cần dừng API và worker bằng `stop`, chạy `admin reset-password operator
--password-stdin` với đúng username rồi `start`. Đổi mật khẩu thu hồi
các phiên của tài khoản tương ứng.

## Chạy một project

Stack Compose dùng mirror nội bộ hoặc Gitea. Tùy chọn
[PR GitHub.com](factory-delivery.md#pr-githubcom) trên nhánh phát triển
dành cho worker native có GitHub CLI. Không gắn thư mục đăng nhập của
host vào các container để dùng tính năng này.

1. Clone nguồn vào `$FACTORY_HOME/sources/ten-du-an` bằng chính tài khoản
   vận hành. Chọn **Kết nối dự án**, dùng đường dẫn trong container
   `/sources/ten-du-an`, nhánh chính thực tế và lệnh nghiệm thu dạng mảng
   đối số. Một ví dụ là `[["python3","-m","unittest","discover"]]`.
   Với nguồn riêng qua HTTP(S), xem [cấu hình nguồn](../factory/README.md).
2. Nếu cần bắt buộc PR, chọn chính sách này khi tạo project. Chọn Gitea,
   runtime Agensh ACP, kiểm tra preflight và Start. Image CI đi kèm dùng
   Python 3.13, không có bước tải dependency hay khởi tạo submodule. Chọn
   lệnh phù hợp với image. Không truyền credentials trong câu lệnh.
3. Nhập tiêu chí nghiệm thu, độ ưu tiên và dependencies. Giao vào đúng
   run. Kiểm tra Sessions và Token burn. Mở Tiến độ để xem từng check,
   diff, review, SHA và lý do chặn. Đối chiếu Git tree và Conflicts khi
   nhánh thay đổi. Xem [quy tắc giao hàng](factory-delivery.md).
4. Sau nghiệm thu, commit nằm trong mirror riêng. Dùng Git tree để đồng
   bộ thay đổi mới từ nguồn qua một lần review mới. Để đưa kết quả ra
   ngoài, chạy `factory/deploy/stack.sh admin export "$project" /archives/reviewed`
   với đích chưa tồn tại. Kiểm tra clone ở `$FACTORY_HOME/archives/reviewed`.
   Với mirror nội bộ và Gitea, Factory giữ thay đổi trong stack.

## Phát hiện và xử lý sự cố

- Kiểm tra `status`, `/readyz`, heartbeat worker và preflight của run.
  `factory/deploy/stack.sh compose logs --tail=100 worker` dành cho quản trị
  viên. Không chia sẻ raw logs. Với lỗi CI, kiểm tra `compose exec ci docker
  ps -a`. Với PR, dùng `compose exec control docker ps -a`. Chỉ thao tác trên
  tài nguyên có đúng nhãn. Nếu ID daemon hoặc policy thay đổi, kiểm tra
  instance và volume ban đầu trước khi quyết định tạo run mới.
- Nếu command bị ngắt, tra lại trạng thái và idempotency key. Không bấm
  gửi lại khi chưa rõ kết quả. Với attempt unknown, xem
  [quy trình phục hồi](factory-recovery.md). Kiểm tra process group ngay
  trong worker, đối chiếu generation, Git, CI và PR. Sau khi xác nhận đã
  dừng, dùng `factory/deploy/stack.sh recover "$attempt" --confirm-stopped
  --reason "$reason"`. Lệnh cần worker đang hoạt động để thấy đúng các PID.
- Budget là giới hạn mềm. Token đã phát sinh có thể tới muộn, phần đang
  chạy có thể vượt mức. Kiểm tra phạm vi host, project, run, slot và phần
  dự trữ. Nếu pause, đợi **Đã pause**. Chủ dự án có thể tăng hoặc gỡ trần
  riêng của run trong **Tăng ngân sách run** và phải ghi lý do. Kiểm tra các
  hạn mức khác trước khi Resume. Nếu stop, đợi xác nhận dừng và đối soát, tạo run mới theo
  quyết định của owner. Dữ liệu thiếu vẫn là unknown.
- Khi dừng run, giữ lại DB Factory, Git mirror và volume Gitea. Theo dõi
  dung lượng cả thư mục host lẫn volume. Dùng [retention có xem trước](factory-backup.md)
  cho log. Không dùng lệnh prune toàn bộ Docker để xử lý một project.

## Dừng và nâng cấp

Dừng cấp việc, đợi task ổn định và xử lý review, command hoặc merge còn
treo. Stop các run trước khi thay engine. Dừng dịch vụ ứng dụng bằng
`stop`. `down` tháo container và network, giữ các volume. `start` khởi động
lại. Không dùng tùy chọn xóa volume của Compose trên dữ liệu thật.

```bash
factory/deploy/stack.sh stop
archive="/archives/pre-upgrade-$(date -u +%Y%m%dT%H%M%SZ)"
factory/deploy/stack.sh admin backup "$archive"
factory/deploy/stack.sh admin verify-backup "$archive"
```

Sao lưu riêng cấu hình, bí mật, volume, checkout chưa giao và mã release cũ.
Sau khi chuyển source Agensh sang release cần cài, giữ nguyên tài khoản, biến
môi trường, thư mục và Docker context rồi chạy

```bash
factory/deploy/stack.sh build
factory/deploy/stack.sh bootstrap
factory/deploy/stack.sh start
factory/deploy/stack.sh status
```

`bootstrap` chỉ khởi tạo operator nếu thiếu file và nâng DB bằng migration.
Nếu migration lỗi, giữ API và worker dừng, đối chiếu schema và log riêng.
Khôi phục từ bản sao vào đích mới cùng phiên bản schema cũ khi cần
rollback. Không chạy downgrade thử nghiệm trên dữ liệu vận hành.

## Chuyển máy hoặc khôi phục

Làm theo [runbook backup](factory-backup.md). Trên đích sạch, dùng đúng
username operator, release và schema của bản sao. Chạy `init-offline`
để tạo DB mà chưa có heartbeat. Chép archive tin cậy vào
`$FACTORY_HOME/archives/move`, cấp lại sources và bí mật. Không sao chép
file đăng nhập operator từ máy cũ.

```bash
factory/deploy/stack.sh init-offline
# Chép archive và nối lại nguồn trước các lệnh sau.
factory/deploy/stack.sh admin verify-backup /archives/move
factory/deploy/stack.sh admin restore /archives/move
factory/deploy/stack.sh compose up -d --no-build --wait api
```

Xác nhận API chỉ đọc, đối chiếu từng SHA, quyền, log, token, publication và
các việc còn treo. Chỉ sau khi dừng máy cũ và xác nhận đầy đủ mới chạy

```bash
factory/deploy/stack.sh stop
factory/deploy/stack.sh admin reconcile-restore "$archive_id" \
  --confirm-old-host-stopped --confirm-publications-reviewed --reason "$reason"
factory/deploy/stack.sh start
```

Việc nhận lệnh vẫn tạm dừng. Cấp lại mật khẩu thành viên, kiểm tra budget,
cấu hình Codex, run và nguồn trước khi chủ động mở lại.

## Kiểm thử chạy bền

Chạy trên máy kiểm thử đã cài Git và môi trường Factory. Từ gốc repo,
ví dụ sau chạy trong 48 giờ. Đặt `SOAK_SECONDS=604800` cho bảy ngày.
Giữ máy hoạt động và theo dõi dung lượng thư mục tạm.

```bash
make -C factory setup
make -C factory endurance SOAK_SECONDS=172800 SOAK_INTERVAL=25
```

`tests/endurance.py` tạo DB SQLite, API, worker và hai repo Git riêng
trong thư mục tạm. Hai repo luân phiên giữa đồng bộ nguồn ở chu kỳ
lẻ và kiểm tra trên mirror ở chu kỳ chẵn. Mỗi chu kỳ đều gửi lại cùng
mã lệnh, đối chiếu kết quả, nghiệm thu trong mirror thử và xác nhận
không nhầm dữ liệu dự án. Theo mặc định, sau mỗi 60 chu kỳ, bài thử ngắt
tiến trình giữa các lượt, khởi động lại và đối chiếu lịch sử. Có thể
đổi tần suất bằng `--restart-every` khi chạy script trực tiếp.

Đọc dòng JSON cuối khi lệnh thoát thành công. So sánh `cycles` với
`overlaps` để biết có bao nhiêu chu kỳ hai repo chạy đồng thời.
`accepted` và `generations` phải bằng hai lần số chu kỳ. `replays` là
số lần gửi lại lệnh, không phải số lần chạy lại agent. Phép thử này
đo hàng đợi, Git, DB và bằng chứng qua HTTP, không gọi model hay Gitea.
Kiểm tra ngắt ngay trước và sau khi nhận lệnh nằm riêng ở
[test_safe_recovery.py](../factory/tests/test_safe_recovery.py).

Để kiểm tra MySQL, dùng một instance thử riêng có schema `factory_test`
rỗng. Đặt `FACTORY_TEST_MYSQL_URL` trong môi trường của tiến trình, theo
dạng `mysql+pymysql://USER:PASSWORD@HOST:PORT/factory_test`. Không thêm
tham số vào URL. Lệnh sau chỉ khởi tạo khi lấy được khóa riêng và không
có bảng. Thư mục Git và dữ liệu tạm cục bộ được dọn sau phép thử. Dữ
liệu DB còn lại để kiểm tra, có thể bỏ instance thử sau khi đối chiếu.

```bash
make -C factory endurance-mysql SOAK_SECONDS=172800 SOAK_INTERVAL=25
```

## Diễn tập đã thực hiện

Ngày 2026-12-23, `factory/tests/test_compose.py` dựng cụm riêng trên Docker
Desktop với engine Linux ARM64, MySQL 8.4, Docker-in-Docker 29.5.3 và Compose
v5.5.1 ở ngoài. Đã nâng schema thử từ 0003, xác minh Gitea, container CI,
hai tài khoản duyệt, sandbox Codex, dừng và khởi động lại. Sau đó một lần
chuyển giữa hai instance MySQL giữ đủ 6 project, 5 biên nhận merge đúng
SHA, 10 trích đoạn và chặn mật khẩu cũ. Worker mới chỉ nhận việc khi chủ
hệ thống bỏ pause. Đã đổi mật khẩu operator và kiểm tra đăng nhập lại.

Chạy lại smoke bằng tài khoản không phải root trên **host thử riêng**.
Lệnh tạo hai daemon đặc quyền trong thời gian thử, không gửi prompt tới
model và dọn container cùng volume của fixture khi xong.

```bash
FACTORY_TEST_DEPLOY=1 uv run --project factory --locked pytest \
  -c factory/pyproject.toml factory/tests/test_compose.py -q -s
```

Lần chạy lại `make -C factory compose-smoke` trên mã `628b7f9`
hoàn tất trong 124,46 giây. Sau nâng cấp 0003 → 0021, task cũ,
thông tin review, SHA và trạng thái nghiệm thu còn nguyên. Lượt
`5958adf8` tích hợp PR #2 tại `69447f0d9fc9caec2298ce9dfebdc2df7961131b`.
Đã kiểm tra lại sau restart. Phép thử này chỉ kiểm tra sandbox của
Codex trong worker. Các [ca dùng tài khoản Codex thật](factory-smoke.md)
chạy từ worker trên macOS.
