# Kiểm tra Factory bằng Codex thật

`factory/tests/test_live_factory.py` chỉ chạy nếu bật rõ ràng. Test dùng một
repo Git tạm và DB SQLite tạm, tạo project qua API, giao việc qua worker và
Agensh ACP hoặc `codex exec`. Cần cài Codex, đăng nhập trên host và có
ngân sách model. Hai ca ACP và một ca trực tiếp đều dùng token thật.
Không đưa thông tin đăng nhập vào browser hay fixture.
Thư mục tạm của pytest có thể giữ log riêng tư đến lúc dọn dẹp.

```bash
FACTORY_LIVE_CODEX=1 uv run --project factory --locked pytest \
  -c factory/pyproject.toml factory/tests/test_live_factory.py -q -s
```

Để chạy thêm bàn giao Gitea, định tuyến theo vai trò và phục hồi sau
SIGKILL, dùng `make -C factory live`. Sáu ca dùng tổng cộng chín lượt
Codex thật khi chạy đủ, gồm ba lượt trong bài thử PR và hai lượt trong
bài thử vai trò. Cần Docker, hai image trong
[hướng dẫn kiểm tra](../factory/README.md#kiểm-tra) và hai model hỗ trợ
reasoning `low`. `make -C factory live-browser` dùng thêm một lượt riêng.

Hai ca ACP đầu dùng một worker, timeout 150 giây, giới hạn ngoài 200
giây mỗi bài. Ca trực tiếp dùng timeout 160 giây. Mỗi lượt có
một generation, một native session và receipt. Tài liệu giao thức
[Codex App Server](https://learn.chatgpt.com/docs/app-server) và schema do
`codex app-server generate-json-schema` của phiên bản đã cài cung cấp cấu trúc
thread/start, model/rerouted và thread/tokenUsage/updated. Collector lấy model
đã xác nhận và lưu delta. Khi không có định danh model tin cậy, chi phí sẽ
không được ước tính.

## Định tuyến theo vai trò ngày 24 tháng 12 năm 2026

Chạy riêng bài thử [Main và Helper](factory-agents.md) bằng lệnh sau
trên máy đã đăng nhập Codex. Bài thử lấy hai model từ worker và dùng
repo Git tạm, không cần Docker.

```bash
env -u FACTORY_TEST_MYSQL_URL FACTORY_LIVE_CODEX=1 uv run --project factory --locked pytest \
  -c factory/pyproject.toml factory/tests/test_live_agents.py -q -s
```

| Lượt đã chạy | Token đo được | Bằng chứng |
| --- | ---: | --- |
| Main qua Agensh ACP | 31.425 | Đúng model đã chọn, chỉ đọc, HEAD giữ nguyên, check qua |
| Helper qua Codex exec | 55.313 | Model khác trong lệnh, nội dung tệp đầu ra đúng, check qua. Telemetry không trả tên model |
| Hai repo riêng qua ACP | 34.715 và 30.931 | Một repo kế thừa Main của Factory, repo còn lại ghi đè. Mỗi lượt ghi nhận đúng ID đã chọn, hai nguồn giữ nguyên |
| Web đến Gitea qua ACP | 69.889 | Chọn model trong hồ sơ dự án, kiểm tra model thực tế và nghiệm thu PR đúng SHA bằng tài khoản thứ hai |

Hai dòng cuối là kiểm tra riêng trên bản sao chỉ đọc và bằng
`make -C factory live-browser`. Các con số ghi nhận một lần chạy.
Danh sách model và số token sẽ thay đổi theo tài khoản và thời điểm.

## Kết quả ngày 23 tháng 12 năm 2026

Máy macOS arm64, Codex CLI 0.180.0, model do app-server trả về
`gpt-6.3-astra`, transport `agensh-acp-stdio`, sandbox `workspace-write`.
Cả hai trường hợp qua trong 26,18 giây. Các số dưới đây là số đo của lần
kiểm tra này. Chạy lại tạo ID, SHA và usage mới.

| Kiểm tra | Attempt | Generation | Token đã đo | Kết quả |
| --- | --- | --- | ---: | --- |
| Dừng ở hạn mềm 1 token | a68876a952944561bcc99337783922cd | 2192e6b4912a4410b82d1276b59dd1d0 | 16.002 | 1 bản ghi, cancelled, run stopped với lý do tokens, không có head bàn giao |
| Bàn giao ở hạn mềm 250.000 | 914fcf45b2bf4205b2b73a35b888638b | f88582d77a6e40ef9eeba125b2cb017a | 48.549 | 3 bản ghi, có commit mới, check đọc nội dung file qua, trạng thái review |

Ở lần thứ hai, base `65e5b60200bef403335a0ccbbc90115d80774314` và head
`b42e51af192c5b47541486e20053e8fbc153acdd` khác nhau. Source gốc vẫn nguyên
và accepted = 0 trước duyệt. Run được dừng qua command sau kiểm thử.

Giới hạn mềm chỉ phát hiện được chi phí của lượt đang chạy khi nhận được
usage. Với ngưỡng 1 token, số đo đầu tiên đã vượt ngưỡng. Không dùng mức
này như đảm bảo chi phí tối đa. Phiên mất kết nối và giữ chỗ được kiểm tra
riêng trong `test_assignments.py`, `test_runner_failures.py`,
`test_proxy_admission.py` và `test_budget_admission.py`.

## Bàn giao PR trên Docker và Codex thật

Ngày 2026-12-23, `factory/tests/test_live_delivery.py` chạy ba task nối tiếp
trên một run Agensh ACP. Một worker, thời hạn run 630 giây, tối đa 160 giây
mỗi process, hạn mức mềm 480.000 token và dự trù 30.000 mỗi lượt.
Hai PR đầu được đưa vào hàng đợi trước khi tích hợp. Run dùng SQLite trên
macOS arm64, Docker Linux arm64 29.7.2, Compose 5.5.1, Gitea 1.22.6,
Codex CLI 0.180.0 và model `gpt-6.3-astra` do harness xác nhận.
Số đo là 148.597 token qua 9 bản ghi usage.

- Run `f9e92999c1504248b657f1ec7c072e07` bắt đầu từ `89d5948a9b5e84e56caa920b77a7493213106f36`.
- Gitea `docker.gitea.com/gitea:1.22.6` có image ID `sha256:538658de667c5d098a274f2f63aa6ec891d88f670cdd5282cf27221ba747dda4`.
- CI `python:3.13-slim-bookworm` có image ID `sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7`.

| PR | Attempt | Generation | Kết quả |
|---|---|---|---|
| #2 | `236c1ea6742540278c85a3d4604135d5` | `296516cf1f3d455faf326e838e8d4054` | Review 1, merge đúng `4618172e0856c358099e65c6f9575a5a0b405d7a` |
| #4 | `b62e2361d7f34c7fb82217b96ca17fa1` | `5d637827b23342ff8db35afd2da4b93b` | Head `a7aac1d76967a9852b1ee78a8a2d8dfddf8b1159` bị chặn vì base thay đổi |
| #6 | `f72baf37401e41e08fbfbb996475631c` | `03fdc95bcebf4712bd8b42f913ef518e` | Head `663ca4d47e1ebcb11b402d0234cb3907520dc5c0` trượt CI do file cố ý vi phạm tiêu chí |

Chỉ PR #2 được tính vào số task hoàn tất. Checkout nguồn giữ nguyên. Test
xóa container và volume riêng sau khi kiểm chứng. Reviewer là tài khoản chủ
dự án thứ hai trong bộ thử, được điều khiển qua HTTP. Playwright
`delivery.spec.ts` xác minh quy trình duyệt từ hai cửa sổ cho sync PR và
kiểm tra accessibility. Lệnh lặp lại bên dưới có sử dụng quota Codex.

```sh
FACTORY_TEST_GITEA=1 FACTORY_LIVE_CODEX=1 uv run --project factory --locked \
  pytest -c factory/pyproject.toml factory/tests/test_live_delivery.py -q -s
FACTORY_TEST_GITEA=1 npm run test:e2e --prefix factory/web -- delivery.spec.ts
```

### Đối chiếu bằng chứng sau migration 0016

Ngày 2026-12-23, chạy lại `test_live_delivery.py` với cả hai biến opt-in.
Run `077cf0329fb943699bbe1f8c7809f4d3` từ base `c4e9b7fb` qua Agensh ACP
với Codex CLI 0.180.0, Docker và Gitea riêng. Thời gian 69,10 s, 11 bản ghi
usage, 181.802 token gồm cache, model `gpt-6.3-astra`.

| Attempt | PR | Head | Kết quả |
| --- | --- | --- | --- |
| `108c704222b5469591c0d602a25ec124` | 2 | `9ec89273` | Owner thứ hai duyệt, merge đúng head |
| `645d65ed4759441999fa80112b9f8b28` | 4 | `e404f24f` | Base đã đổi khi chạy lệnh, chặn tích hợp |
| `43b7843bb96944ce9d228a823346d07f` | 6 | `b519a3be` | Check head thất bại, từ chối duyệt |

Ở cả ba lượt, phiên owner độc lập qua HTTP đọc được trích đoạn base và head,
số sự kiện và thời điểm đóng archive ACP, cùng báo cáo tự khai của agent.
Bài kiểm thử tự đăng nhập tài khoản duyệt trên fixture cục bộ. Trạng thái
done chỉ tính một task. Không lưu nội dung báo cáo, log thô hay credential
trong tài liệu này.

## Codex trực tiếp

Chạy `FACTORY_LIVE_CODEX=1 uv run --project factory --locked pytest -c factory/pyproject.toml factory/tests/test_live_factory.py::test_real_direct_codex_dispatch -qs`
để kiểm tra lệnh giao ngoài Project Run. Lệnh có dùng quota của tài khoản
Codex đã đăng nhập. Test yêu cầu worker báo sẵn sàng, thêm một tệp trên
checkout riêng, kiểm tra đúng SHA và ghi nhận nghiệm thu. Gửi lại cùng
lệnh phải trả đúng attempt ban đầu.

Worker đọc [JSONL của Codex exec](https://learn.chatgpt.com/docs/non-interactive-mode)
trong lúc tiến trình chạy. Phiên trực tiếp dùng một prompt tạm thời. Thời gian
hiển thị là lúc worker nhận sự kiện. Chỉ kết thúc thành công khi CLI thoát
với mã 0, thread đã được nhận diện và turn có `turn.completed`. Mã thoát
cũng như kết quả của agent đều không tự nghiệm thu task. Ghi usage khi
tiến trình kết thúc, giữ model ở `unknown` nếu JSONL không cung cấp model.
Với đường chạy này, giới hạn mềm có thể vượt cả một lượt.

Ngày 23 tháng 12 năm 2026, lần đầu nhận commit `28bc2c0311f0` và 53.288 token.
Sau khi nối timeline, lần chạy trên macOS arm64 với Codex 0.180.0 nhận
commit `44df0ef10209` và 53.194 token. API ghi nhận một thread, một turn và
trạng thái `stopped`. Cả hai lần checkout nguồn vẫn giữ nguyên.

## Nghiệm thu lại khi phát hành 0.3

Ngày 23 tháng 12 năm 2026, chạy `make -C factory live` trên macOS ARM64
với Codex CLI 0.180.0 và Gitea 1.22.6. Lượt đầu phát hiện một lần dừng
theo ngân sách ở trạng thái `unknown`. Sau khi nhận lệnh dừng, worker
gặp EPERM khi quan sát nhóm tiến trình đang thoát. Lần xác minh sau đó
cho thấy nhóm đã biến mất. Không tự chuyển kết quả cũ thành thành công.

Sau thay đổi `bedb1b3`, cả năm ca qua trong 158,20 giây. Bảy lượt Codex
dùng tổng cộng 334.435 token theo sổ của các project thử nghiệm tạm.
Các số ở đây chỉ tính lần chạy lại này.

| Ca | Bằng chứng | Token |
| --- | --- | ---: |
| Ba PR | `d654f604` tích hợp PR #2 đúng `dff25265f5d3`. PR #4 `f4c309be` bị chặn do base đã đổi. PR #6 `a6fac221` không qua CI | 165.042 |
| Dừng do token | `91679749` cancelled, run stopped, lý do tokens, không có commit bàn giao | 17.251 |
| ACP có thay đổi | `27c9a67e` tới review, chưa nghiệm thu | 49.297 |
| Codex trực tiếp | `748de2a3` bàn giao `6dac205f07ce`, nhận lại cùng ID khi gửi trùng và được duyệt | 53.316 |
| Ngắt worker sau grant | `3f5cc590` đối soát về failed, không gửi prompt lần hai, không cộng lại usage | 49.529 |

Bài thử có chủ ý kiểm tra các kết quả thất bại và hủy. Chỉ một trong
ba PR được tích hợp. Xem [phục hồi](factory-recovery.md) và
[kiểm tra tự phát triển trên Agensh](factory-self-development.md).

## Giao việc và duyệt PR từ trình duyệt

Chạy `make -C factory live-browser` khi đã đăng nhập Codex trên host,
có Chromium và các image nêu trong [hướng dẫn](../factory/README.md#kiểm-tra).
Lệnh dùng quota thật và tạo một project tạm. Bộ nghiệm thu mặc định bỏ
qua ca này. [Kịch bản Playwright](../factory/web/e2e/live.spec.ts) dùng
hai phiên đăng nhập riêng.

Ngày 23 tháng 12 năm 2026, lượt `7f350f80a9d64a81ab3b62f1890832f8`
tạo PR #2 qua Agensh ACP và Gitea. Người giao thấy ID phiên và nút
duyệt bị khóa. Tiến độ vẫn là 0 task đã nghiệm thu. Owner thứ hai
kiểm tra kết quả base và head đều đạt 1/1, đối chiếu diff chỉ thêm
một dòng `verified` vào tệp mới `proof.txt` rồi duyệt.

Mirror tích hợp đúng `50239ac071ebc097806f598e6c2468efe2abc8c1`.
Checkout nguồn vẫn ở commit ban đầu. Trình duyệt đầu tiên nhận trạng
thái đã nghiệm thu, API ghi nhận 1 task hoàn tất, 1 phiên đã đóng,
0 slot đang giữ và 66.114 token. Worker xác nhận run đã dừng.
Lượt này được đo riêng với năm ca ở bảng trên.

## Chạy song song tới một PR thử nghiệm

Bài [test_live_parallel_plan.py](../factory/tests/test_live_parallel_plan.py)
dùng Codex thật, worker chạy độc lập, Gitea tạm và CI Docker. Chỉ chạy
khi đã đăng nhập Codex và sẵn sàng dùng token. Từ thư mục gốc Agensh,
với các image Gitea và CI đã chuẩn bị như trong phần vận hành, chạy

```bash
FACTORY_LIVE_CODEX=1 FACTORY_TEST_GITEA=1 \
  uv run --project factory --locked pytest -c factory/pyproject.toml \
  factory/tests/test_live_parallel_plan.py -qs --tb=short
```

Một mục tiêu yêu cầu hai tiện ích độc lập. Bài thử xác nhận hai nhánh
thực sự chạy đồng thời, đủ hai commit trong bản ghép, Tester có phiên
riêng và chỉ PR cuối mở để duyệt. Tài khoản giao việc bị từ chối tự duyệt.
Một chủ dự án khác trong fixture nghiệm thu. Kiểm tra sau cùng đối chiếu
SHA trên Gitea và mirror, repo nguồn phải giữ nguyên. Không dùng bài này
để phê duyệt thay đổi đang chờ trên hệ thống đang vận hành.

Ngày 27/12/2026, kế hoạch `b188a008` dùng `gpt-6.2-sol` đã nghiệm thu
đúng `835d9e6ec600eee41d98213cf98d3f7ea6d5b111` trên Gitea tạm và
mirror. Thời gian bài thử là 133,21 giây. Có 7 lượt, trong đó có 3
Tester, không hỏi lại và không tự sửa. Tổng 374.818 token đã gồm
296.108 token đọc cache. Đây là phép thử có phạm vi nhỏ và tiêu chí
xác định trước, không đại diện cho chi phí sửa một repo lớn.
