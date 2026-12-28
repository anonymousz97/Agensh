# Nghiệm thu SWE-Agent-Factory 0.3.0

Ngày 23 tháng 12 năm 2026. Phạm vi là một nhóm tin cậy, nhiều project
trên cùng một máy và một dịch vụ worker nhiều slot. Factory nhận việc,
chạy Codex hoặc bộ kiểm tra, lưu bằng chứng và tích hợp kết quả đã được
duyệt vào mirror riêng. Việc đưa thay đổi về repository nguồn thuộc
quyền quyết định của người vận hành.

- [Chạy cục bộ và giao task đầu tiên](../factory/README.md)
- [Cấu hình cho nhóm, nâng cấp và xử lý sự cố](factory-operations.md)
- [Kiến trúc](factory-implementation.md), [hợp đồng](factory-contracts.md)
  và [backlog](../tasks/todo.md)
- [Tính năng và kiểm thử sau 0.3.0](factory-implementation.md#sáu-mốc-bàn-giao-m1m6)
  gồm thay đổi đến schema `0034`. Ma trận phát hành bên dưới giữ nguyên
  phạm vi kiểm chứng ngày 23/12.

## Sáu tab trên dữ liệu thật

Đã mở cả hai project Agensh và camera-ai-application bằng Chromium trên
API đã nâng cấp. Kiểm tra 6 tab × 2 project × 4 độ rộng 320, 768, 1024,
1440 px. Cả 48 trường hợp không tràn ngang trang, không có lỗi JavaScript
chưa xử lý và axe không báo vi phạm. Bộ [Playwright](../factory/web/e2e/)
còn kiểm tra bàn phím, dialog, đổi project và run, phân trang, mất mạng
và thu hồi quyền. Kết quả axe chỉ áp dụng cho các trạng thái đã quét.

| Tab | Kết quả đã đối chiếu |
| --- | --- |
| Giao việc | Trên Agensh, F37b chỉ được giao sau khi F37a đã nghiệm thu. F42b trượt định dạng ở lần đầu, giữ nguyên lần lỗi và giao lại trong clone mới. [Lịch sử](factory-self-development.md) |
| Tiến độ | [Ca trình duyệt với Codex](factory-smoke.md) tạo PR #2. Khi CI qua, số task nghiệm thu vẫn là 0. Sau khi owner khác kiểm tra diff, duyệt và merge, số này tăng lên 1. |
| Git tree | Kiểm tra DAG, liên kết diff theo SHA, ahead/behind, PR, checkout worker và yêu cầu đồng bộ. Đã đồng bộ `758c3db` qua sáu bước kiểm tra trước F42b. Nguồn camera giữ nguyên `e2154365`. |
| Sessions | Sau F42e9, Agensh có 9 thread Codex đã xác minh. Camera có 4 thread và 1 generation cũ thiếu ID. Không có thread đang mở ở thời điểm đối chiếu. |
| Token burn | Đối chiếu API và SQLite trên 109 bản ghi. Agensh dùng 4.518.690 token, camera dùng 372.743. Camera có 15 dòng báo cache read. Không hiển thị số đo giả cho cache write hay reasoning còn thiếu. |
| Conflicts | [Kịch bản Git thật](../factory/web/e2e/conflicts.spec.ts) tái hiện tranh chấp nhận việc và merge conflict, gán người xử lý, sửa và recheck. Bộ kiểm tra riêng phân biệt chạm cùng file với conflict đã xác nhận. |

Trong project tự phát triển, lần đồng bộ `3b4cb296` ở SHA
`ddfb2a5` vẫn có trạng thái failed. Lần đó `source.spec.ts` trượt
vì tác vụ đồng bộ nằm trong hàng đợi quá 15 giây. Bản `5457f77`
sửa dữ liệu thử của Sessions để cấp và trả slot sau mỗi ca. Lần
đồng bộ `bf0eeba6` ở `2a12dc7` bao gồm SHA cũ và bản sửa, qua đủ
tám ca trình duyệt lúc đó và được nghiệm thu. Trên `ae29a2a`, chạy
liền `sessions.spec.ts` và `source.spec.ts` ba lần, mỗi lần dùng
server mới. Cả ba lượt qua 4/4 ca. Tab Tiến độ giữ lần lỗi cũ để
truy vết. Tổng task bao gồm từng yêu cầu đồng bộ và khác số ticket
F01–F42.

## Tám tình huống nghiệm thu

Đối chiếu với [mục 7 trong kế hoạch](../tasks/plan.md#7-kiểm-chứng-và-tiêu-chuẩn-hoàn-tất).
Các tệp `test_*.py` nằm trong [factory/tests](../factory/tests/).

| Tình huống | Bằng chứng và kết quả |
| --- | --- |
| 1. Cách ly project | `test_auth.py`, `permissions.spec.ts` và `test_concurrent_slots.py` kiểm tra từ chối truy cập ngoài quyền, thu hồi quyền ngay trong phiên và bốn tiến trình đồng thời trên hai project. |
| 2. Dependency và giao trùng | `test_control_plane.py`, `test_claim_collisions.py` kiểm tra một owner khi hai người cùng giao, phát lại trả cùng attempt, chặn chu trình và công việc có tiền đề chưa đạt. |
| 3. Agent tạo PR | `live.spec.ts` giao qua Agensh ACP, Codex thật thêm `proof.txt`. CI base và head đều đạt 1/1. Tài khoản giao không thể duyệt. Người thứ hai duyệt, mirror nhận `50239ac0`. |
| 4. Thay đổi revision | `test_forge_policy.py`, `test_strict_policy.py`, `test_integration.py` và [kiểm tra Gitea](factory-delivery.md) chặn approval cũ, CI thiếu, CI lỗi, thiếu điều kiện và sai người duyệt. Trong lượt Codex có ba PR, chỉ một PR được tích hợp. |
| 5. Hai nhánh xung đột | `test_conflicts.py`, `test_conflict_actions.py` và `test_source_sync.py` so sánh checkout trước và sau merge thử, kiểm tra nhánh đổi SHA, xử lý conflict và đồng bộ khi nguồn còn thay đổi chưa commit. |
| 6. Telemetry và ngân sách | `test_session_ingestion.py`, `test_usage_ingestion.py`, `test_codex_telemetry.py`, `test_budget_control.py` kiểm tra replay, rollback, thiếu dữ liệu và cache. Lượt thật `91679749` bị hủy do token, run dừng và không đưa commit vào mirror. |
| 7. Dừng đột ngột và phục hồi | [Ma trận recovery](factory-recovery.md) gồm SIGKILL API, worker, lỗi collector và mất phản hồi khi merge. Collector chạy cùng worker. Bản [restore 0021](factory-backup.md) giữ đúng liên kết và chặn ghi đến khi đối soát. |
| 8. Hủy và lưu trữ | `test_budget_control.py` giữ công việc chưa commit khi dừng. `test_retention.py` kiểm tra xem trước, áp dụng, hết hạn trích đoạn và tiếp tục sau gián đoạn. Giữ Git, biên nhận, digest và audit. |

## Môi trường và giới hạn

| Thành phần | Phạm vi đã chạy | Giới hạn cần tính đến |
| --- | --- | --- |
| Máy chủ trực tiếp | macOS 26.5.2 ARM64, Git 2.50.1, Python 3.11, 3.13.11 và 3.14.3, uv 0.11.7. Khởi động mới, dừng bằng Ctrl+C và khởi động lại bằng `bash factory/dev.sh` | Lệnh kiểm tra local chạy với quyền tài khoản worker. Chỉ nhận mã và cấu hình tin cậy. |
| Linux | Python 3.13 trên Debian Bookworm ARM64, người dùng thường, SQLite, chạy test khi đã tắt mạng | Việc build image và cài dependency thực hiện trước. Chưa chạy trên máy Linux x86-64 riêng, Windows hay cụm nhiều host. |
| Compose | Docker Desktop, engine Linux ARM64 29.7.2, Compose v5.5.1. Năm dịch vụ, MySQL 8.4, nâng từ schema 0003, kiểm tra lại sau restart | Hai Docker daemon lồng nhau cần đặc quyền. Cần host dành riêng, xem [ranh giới quyền](factory-operations.md#các-ranh-giới-quyền). |
| Git và PR | Mirror riêng, đồng bộ local, Gitea 1.22.6 riêng từng run. Đăng ký repo riêng qua alias. Kiểm tra base và head trong Python 3.13 offline, UID 65534 | Không lấy dependency qua mạng hoặc khởi tạo submodule trong CI này. Chưa chứng nhận PR qua GitHub hay GitLab. |
| Agent | Codex CLI 0.180.0 đã đăng nhập trên macOS, chạy thật qua Agensh ACP và `codex exec`. Baseline và đồng bộ Git không cần model | Trong Compose đã kiểm tra sandbox Codex. Chưa dùng quota tài khoản thật trong container. Chưa kiểm chứng Claude Code, Copilot và Pi qua Factory. |
| Web | Node 22.24.0, npm 11.19.0, Chromium 161.0.8219.4. Dùng cùng origin với API | Chưa chạy bộ này trên Safari hay Firefox. Chỉ mở loopback theo mặc định. |
| Agensh | Bốn skill pack, mini-router và render diff. ACP dùng AcpClient, EventTap và adapter Codex trong repo | Không khởi chạy toàn bộ Mattermost, board-service và pool benchmark cho mỗi project. Chưa chạy trọn bộ ProgramBench hoặc DeepSWE. |
| Usage | Native event, CLI import ledger proxy, định giá theo phiên bản và mức giữ chỗ cho các cấp | Không nhập cùng lượt từ cả proxy và native. Không suy ra số tiền nếu thiếu đơn giá hoặc thành phần ảnh hưởng đến giá. |

### Ngân sách và hiệu năng

Hạn mức token là ngưỡng mềm. Tạm dừng sẽ chặn giao thêm việc, còn lượt
đang chạy có thể dùng thêm token đến khi hết thời gian chờ. Khi ưu tiên
giảm mức vượt, chọn **Yêu cầu dừng ngay**. Hệ thống chỉ có thể phản ứng
sau khi nhận được số đo. Codex trực tiếp có thể chỉ báo tổng lúc kết thúc.
Ví dụ [F42e9](factory-self-development.md#f42e9-và-bản-xuất-git) có ngưỡng
260.000, thời gian chờ 60 giây và tổng cuối 481.427 token. Lượt bị hủy
vẫn tính usage.

Hai project trên máy đang dùng ghi nhận tổng cộng 4.891.433 token.
Con số này gồm 4.410.006 token ở lần [khôi phục](factory-backup.md)
trước đó và 481.427 token của F42e9. Nó bao gồm cả các lượt cũ, không
tính các bộ thử trên database tạm. Cache read đã nằm trong input.
Không quy đổi thành tiền khi thiếu dữ liệu giá.

[Bài đo trên 20.000 attempt](factory-performance.md) dùng bốn tài khoản
và 100 mẫu mỗi API. Khi đo riêng trên MySQL, p95 báo cáo Sessions đạt
183,64 ms và báo cáo token đạt 469,37 ms. Một lần chạy chung với build
image và render đã vượt ngưỡng 250 ms ở Sessions và tổng tiến độ.
Cần đo lại nếu tăng tải hoặc dùng chung Docker host với tác vụ nặng.
Đã kiểm tra thêm [144 request trên hai project đang dùng](factory-performance.md#kiểm-tra-thêm-trên-instance-đang-dùng).

## Kiểm tra bản phát hành

Mã ứng dụng chốt tại `ae29a2a` trên nhánh `factory/self-development`.
Schema là `0021`. Lần sửa cuối trong Python runtime là `9e7c2ae`.
Bản `aa962b9` thêm kiểm tra gói và hướng dẫn về thời gian chờ. Thay
đổi mã duy nhất sau đó là CSS tách nhãn trong bảng và test Playwright
đo khoảng cách giữa các dòng. Các lệnh chạy tại máy phát triển. [Workflow CI](../.github/workflows/ci.yml) đã được kiểm tra
bằng actionlint, chưa chạy trên GitHub Actions.

### Bộ kiểm tra theo môi trường

| Phép kiểm tra | Kết quả |
| --- | --- |
| `make -C factory setup` rồi `make -C factory acceptance`, `aa962b9` | Clone sạch, Python 3.13.11, Node 22.24.0, SQLite, MySQL 8.4 và Gitea 1.22.6. 502 test và 4 subtest qua trong 26 phút 21 giây, 14 bỏ qua. Chromium qua 21 ca trong 2,8 phút, bỏ qua một ca. Xác nhận 230 mục trong gói nguồn Python và 88 tệp runtime trong wheel. |
| `make -C factory acceptance`, `9e7c2ae` | Archive sạch. Trên SQLite và MySQL 8.4, 502 test và 4 subtest qua trong 32 phút 10 giây, 14 bỏ qua. Chromium qua 21 ca trong 3 phút, bỏ qua một ca gọi model. |
| `make -C factory setup check e2e package-check`, `ae29a2a` | Clone sạch, Gitea thật, 21 ca Chromium qua trong 3,2 phút, bỏ qua một ca gọi model đã chạy riêng. Kiểm tra định dạng 162 tệp và nội dung gói sau E2E đều qua. |
| Python 3.11 trên macOS, `9e7c2ae` | 261 test và 4 subtest qua, 20 bỏ qua. SQLite, cảnh báo DeprecationWarning được coi là lỗi. Đã kiểm tra đăng nhập Codex, không gọi model trong bộ này. |
| Python 3.14.3 trên macOS, `ae29a2a` | 261 test và 4 subtest qua trong 263,59 giây, 20 bỏ qua. SQLite, môi trường Python tách biệt, dependency từ lockfile. |
| Khởi động bằng `bash factory/dev.sh`, `ae29a2a` | Node 26.7.0, `uv` tự chọn Python 3.13.11. Cả hai lần đều đăng nhập được, worker thấy Codex và Ctrl+C dừng sạch nhóm tiến trình. |
| Python 3.13 trong Linux container, `9e7c2ae` | 260 test và 4 subtest qua, 21 bỏ qua. SQLite, UID 1000, không mở kết nối ra mạng khi chạy pytest. |
| `make -C factory compose-smoke`, `aa962b9` | Qua trong 208,56 giây. Giữ task và review cũ sau nâng cấp. Lượt `27dd6ed2` tích hợp PR #2 tại `03c1f836422546787b728133ab44643772c9f677` và kiểm tra lại sau restart. |
| `make -C factory live` sau `bedb1b3` | Cả năm ca qua bằng Codex thật, gồm hủy vì token, gián đoạn receiver và kiểm tra các PR bị chặn. Tổng 334.435 token cho lượt chạy lại thành công. |
| `make -C factory live-browser`, `f931f48` | Từ giao việc tới kiểm tra và duyệt bằng hai tài khoản. Một lần gọi thật, 66.114 token. [Chi tiết từng ca](factory-smoke.md). |
| `make -C factory package-check` | Sau khi build UI và chạy Playwright, sdist loại kết quả trình duyệt. Wheel chứa đúng 88 tệp runtime, gồm 21 migration. Đã thử thêm 17 tệp giả lập, cả hai gói và wheel build trực tiếp đều không chứa tệp này. |

Trong `acceptance`, 10 ca bỏ qua là năm ca Codex có tính quota được
thu thập cho hai loại DB. Lệnh `live` chạy riêng năm ca này trên SQLite.
Một ca Compose chạy riêng. Ba lượt bỏ qua còn lại kiểm tra chiều
khôi phục và hành vi khóa tùy DB. Mỗi lượt chạy ở DB phù hợp. Ca
trình duyệt cần quota được tách thành `live-browser`.

Không cộng số test giữa môi trường vì có ca lặp lại. Các lượt `live`
và `live-browser` nêu trên cộng lại là 400.549 token. Đây chỉ là hai
bộ thử thành công ở bảng này. Những lần chẩn đoán, thử lại trước đó và
[tự phát triển Agensh](factory-self-development.md) có sổ sử dụng riêng.

### Cài mới và bàn giao

Đã cài wheel vào môi trường mới cùng dependency runtime từ `uv.lock` có
kiểm tra hash. `uv pip check` xác nhận tương thích. Chạy migration hai
lần, kiểm tra đăng nhập và trạng thái worker. Dùng `FACTORY_AGENSH_ROOT`
trỏ tới repo này, `FACTORY_WEB_DIST` trỏ tới web đã build. Wheel chỉ
cung cấp gói Python. Cài từ repo theo [hướng dẫn](../factory/README.md)
để có đủ profile, adapter và giao diện.

Thử lại trên `ae29a2a` bằng các tệp bàn giao riêng. Kiểm tra SHA-256
của bốn gói, đối chiếu 483 tệp và quyền thực thi với Git. Giải nén
source và giao diện vào thư mục mới không có `.git`. Đặt hai biến trên
trỏ tới nội dung vừa giải nén. Cài wheel với `UV_OFFLINE=1` và cache
đã có sẵn trên máy. Xác nhận API báo 0.3.0 và ba tệp HTML, CSS,
JavaScript nhận qua HTTP giống từng byte trong gói giao diện.

Trên bản cài thử đó, tạo hai repository và ba tài khoản. Project A có
hai task phụ thuộc. Xác nhận operator chỉ được truy cập A, bị chặn khi
giao task thứ hai sớm và không được duyệt kết quả. Dừng cả API lẫn
worker trong lúc chờ review rồi mở lại. Gửi lại lệnh cũ nhận cùng ID.
Owner duyệt hai kết quả theo đúng thứ tự. Thu hồi quyền có tác dụng ngay
trong phiên. Bản xuất chỉ có nhánh đã tích hợp, đúng SHA và không có
remote. Hai checkout nguồn sạch.

### Tương thích với Agensh

- `python3.13 -m skills check --skill-config tasks/<profile>/skill_pack.py`
  qua cho programbench, deepswe, software_project_example và software_factory.
- Mini-router qua `npm ci`, `npm run build` và
  `node --test tests/external-dispatch.mjs` trên Node 20.10.0, 22.24.0 và 24.24.0.
- Đã biên dịch mọi module Python được Git theo dõi bằng Python 3.11 và
  nhóm module worker, skills, tester bằng Python 3.10. Kiểm tra cú pháp
  các tệp shell theo interpreter.
- `bash core/scripts/render_check.sh main` trả mã 3 trên macOS. So với
  Agensh 1.5 `b1b4a11`, 336 tệp sinh ra giữ nguyên, chỉ thêm hai tệp
  trong `stacks/software_factory`. So sánh độc lập trong container Linux
  ARM64 không nối mạng cũng chỉ thêm stack này. Kết quả nhất quán với
  lần so sánh mốc phát triển `1d454dc`. Xem
  [bằng chứng F42b](factory-self-development.md#f42b-với-codex-trực-tiếp).
