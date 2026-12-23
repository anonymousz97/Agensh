# Kiểm tra Factory bằng Codex thật

`factory/tests/test_live_factory.py` chỉ chạy nếu bật rõ ràng. Test dùng một
repo Git tạm và DB SQLite tạm, tạo project qua API, giao việc qua worker và
Agensh ACP. Cần cài Codex, đăng nhập trên host và có ngân sách model. Hai ca
có phát sinh usage. Không dùng thông tin đăng nhập ở browser hay trong fixture.
Thư mục tạm của pytest có thể giữ log riêng tư đến lúc dọn dẹp.

```bash
FACTORY_LIVE_CODEX=1 uv run --project factory --locked pytest \
  -c factory/pyproject.toml factory/tests/test_live_factory.py -q -s
```

Một worker, timeout 150 giây, thời hạn ngoài 200 giây mỗi bài. Mỗi lượt có
một generation, một native session và receipt. Tài liệu giao thức
[Codex App Server](https://learn.chatgpt.com/docs/app-server) và schema do
`codex app-server generate-json-schema` của phiên bản đã cài cung cấp cấu trúc
thread/start, model/rerouted và thread/tokenUsage/updated. Collector lấy model
đã xác nhận và lưu delta. Khi không có định danh model tin cậy, chi phí sẽ
không được ước tính.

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
