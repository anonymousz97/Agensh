# SWE-Agent-Factory — trạng thái triển khai 0.2

Bản local đã có API, persistence, Project Runs, Codex thật qua Agensh ACP và
sáu tab dùng dữ liệu thật.
Hướng dẫn chạy: [factory/README.md](../factory/README.md).
Contracts và phạm vi: [factory-contracts.md](factory-contracts.md).

## Đã triển khai

- Operator login/logout, password hashing, HttpOnly/SameSite session cookie và
  kiểm tra same-origin marker cho mutations. Một owner cho toàn factory.
- Project repository allowlist và bare mirror riêng; SQLite/MySQL với Alembic.
- Task create/edit/list, criteria/priority/dependencies, revision concurrency và
  dispatch idempotency. Một attempt hợp lệ khi hai caller giao cùng task.
- Worker process riêng, global slots, pause admission, cancel, timeout, heartbeat,
  unknown/recovery sau crash. Không nhận lại task unknown trước khi đối soát.
- Project Runs với snapshot model/workers/checks/deadline/soft budget, durable
  start/pause/resume/stop commands và observed state sau runner xác nhận.
- Agensh ACP runtime dùng AcpClient/EventTap/Codex adapter thật; exclusive
  assignment receipts, generation fencing, native session identity và live
  transactional lifecycle/usage ingestion. Không có fake Codex executor.
- Runtime checks và native Codex exec trong clone riêng; checks, diff, SHA và quyết
  định review. Nghiệm thu vào base branch mirror; yêu cầu sửa mở đường retry.
- Progress theo task đã accepted, audit timeline và session history.
- Branches, commit DAG, ahead/behind, revision diff và worktree của mirror.
- Merge-tree conflict checks theo cặp SHA, files/error và stale detection khi refs đổi.
- Native Codex usage, import proxy JSONL có dedup, cache/final-evaluation semantics,
  coverage và soft token cap. Thiếu usage không hiện thành số 0 được đo.
- Browser test deployment tách data thật, responsive và axe checks; CI job mới
  kiểm MySQL/SQLite, lint, build và browser flow.

## Kết quả kiểm chứng

Môi trường local: macOS ARM64, Python 3.13, Node 26, Git hỗ trợ merge-tree,
MySQL 8.4 trong Docker. CI Linux đã được cấu hình nhưng chưa chạy trên GitHub.

| Kiểm tra | Kết quả |
|---|---|
| Backend behavioral suite trên SQLite + MySQL | PASS — 87 tests, 1 deprecation warning |
| Concurrent dispatch, idempotency, stale edit và dependency cycle | PASS |
| Run lifecycle/idempotency/scoping, pause drain và per-run slots | PASS |
| Executor crash fencing, unknown stop và deadline/budget | PASS |
| Migration 0002 downgrade/upgrade giữ legacy task/attempt, hai DB | PASS |
| ACP cursor transaction rollback/replay, generation, rotation/symlink | PASS |
| Generation-fence mutation bị regression test phát hiện; source khôi phục | PASS |
| Failed acceptance, review/reject, schema revision và restart unknown | PASS |
| Timeout kết thúc process group và recovery chặn admission | PASS |
| Conflict thật trên fixture branch, clean/stale results | PASS |
| Usage replay/cache/final-evaluation/missing usage | PASS |
| Web TypeScript + production build | PASS |
| Browser create/start run→dispatch→checks→review→done, các tab, reload và pause/resume/stop | PASS |
| Sessions >100, polling giữ lịch sử, lỗi/retry và delayed cross-scope responses | PASS |
| Responsive 320/768/1024/1440px và không overflow trang | PASS |
| Axe trên các view đã kiểm tra | PASS sau sửa contrast và accessible navigation labels |
| Ruff lint/format, shell syntax | PASS |
| Python wheel/sdist và migration assets trong wheel | PASS |
| Ba skill packs Agensh hiện có | PASS |
| Real Codex qua local Agensh ACP: một lượt và hai lượt đồng thời | PASS |
| Full Docker/Gitea/Mattermost stack, GPU/camera production, multi-harness matrix | NOT RUN |

Lệnh tái lập, chạy ở root repository:

```bash
uv run --project factory pytest -c factory/pyproject.toml factory/tests -q
# Thêm FACTORY_TEST_MYSQL_URL cho backend MySQL theo factory/README.md.
uv run --project factory ruff check factory/src factory/tests
uv run --project factory ruff format --check factory/src factory/tests
npm run build --prefix factory/web
npm run test:e2e --prefix factory/web
```

Discovery được giới hạn rõ vào `factory/tests`: một lượt chạy mặc định trước
đó đã collect nhầm các suite trong clone camera dưới `out/`. Không cài hoặc
sửa dependencies của camera để xử lý lỗi discovery này. Factory TestClient
hiện có deprecation warning từ Starlette/httpx; chưa ảnh hưởng kết quả tests.

## Live smoke: camera-ai-application

- Repository nguồn: checkout local `camera-ai-application`, branch
  `production_rtx5060ti`, HEAD `e2154365f34eb0f5d469ae11798c3149bbe7d10a`.
- Task baseline: `python3 -m compileall -q libs/contracts/src` PASS trong clone
  riêng; review rồi accepted. Đây là kiểm tra cú pháp, không phải full camera suite.
- Task native Codex: thêm ghi chú kiểm tra cú pháp vào trang tài liệu hiện có
  `docs/development/working-on-this-repo.md`. Diff đúng một file, sáu dòng thêm.
- Acceptance PASS và diff được kiểm tra trước khi review/accept. Delivery SHA
  trong mirror: `31719ac6` (xem full SHA trong local attempt record).
- Native usage được ghi nhận: input 87.972, output 515, cache 77.555 nằm trong
  input; budget 88.487 token. Model không được CLI báo rõ nên giữ `unknown`.
- Source checkout vẫn sạch và HEAD nguyên vẹn sau kiểm tra. Không push, deploy
  hay thay đổi dữ liệu camera/GPU. Private logs nằm dưới data directory bị Git ignore.

## Live Agensh ACP: Codex thật

Dùng Codex CLI 0.180.0 đã cài và đăng nhập trên host, native default model;
không thay Codex bằng fake executable. Chạy qua chính AcpClient, EventTap và
Codex ACP adapter của source Agensh, trong clone camera riêng:

- Một lượt ACP đọc README: native session `01a2a1cd-5321-75e0-98f9-5592e8c06f33`,
  receipt completed, checks PASS, empty diff, đã nghiệm thu; 57.296 input+output tokens.
- Run `d73ad497b6fe493494004c939d8e623f`, workers=2: hai lượt Codex thật có
  thời gian chạy giao nhau, native sessions riêng:
  `01a2a1d4-c19c-73c0-a941-8bb97039c293` và
  `01a2a1d4-c6c5-70c1-b471-36bcea362b3d`.
- Cả hai đọc file được giao, receipt completed, compile contracts PASS, empty
  diff và clean clone. Đã kiểm tra checks/SHA/receipt rồi nghiệm thu cả hai.
- Tổng usage của run: 169.432 input+output tokens; telemetry_error null ở cả
  hai attempt. Không tính cache lần hai, không đoán model/chi phí khi CLI không báo.
- Sau restart API/worker bằng code 0.2 đã chốt, chạy thêm một lượt Codex
  thật: native session `01a2a1df-9d8b-77f1-acd5-d6123d282a47`, receipt
  completed, checks PASS, empty diff, telemetry không lỗi, 57.528 tokens; đã
  nghiệm thu. Dữ liệu hai lượt accepted trước restart vẫn còn nguyên.
- Pause đã chờ hai lượt kết thúc; resume được runner xác nhận running, stop
  được xác nhận stopped. Replay hai dispatch keys trả attempt cũ, không mở
  thêm native session. Evidence cục bộ: `out/factory/two-acp-evidence.json`;
  raw logs/credentials vẫn bị Git ignore.

Unit tests chỉ dùng event fixtures và fault injection để kiểm tra replay/crash;
browser flow chạy acceptance commands thật trong deployment tạm. Chúng không
được dùng thay bằng chứng chạy model thật nêu trên. Camera source checkout giữ
nguyên, không push/deploy. Smoke không chứng minh camera/GPU production runtime.

## Giới hạn và việc tiếp theo

Chưa hoàn tất 42 ticket trong [backlog](../tasks/todo.md). Bản local chưa có
multi-user project RBAC, Docker stack orchestration cho Agensh, Gitea
PR/CI/review adapters, proxy live collector, upstream sync hoặc merge queue
phân tán. Local ACP EventTap collector đã có. Token
cap chưa có reservation; pricing, backup/restore và retention tự động chưa có.

Chỉ chạy repository tin cậy trên một host với một worker service. Các commands
của project có quyền local của operator. Task/events và API attempts cũ hiện giới hạn 100 bản ghi mỗi trang; Sessions
dùng cursor API và nút tải thêm 50 bản ghi. Git graph 80 commits và 200 branches; chưa có phân trang UI đầy
đủ. Snapshot nguồn lấy lúc đăng ký, không tự theo dõi thay đổi upstream.

Các behavior source Agensh đã nêu trong source assessment chưa bị đổi ngầm:
strict CI/review của full factory stack sẽ triển khai bằng opt-in policy riêng.
Core Codex adapter chỉ thêm hooks create_process/session_options để tái sử
dụng transport; default benchmark options được regression test bảo vệ.

## Self-development: F37a/F37b

Factory đã dùng Codex thật để phát triển chính repo này, tạo backend cursor API
và UI Sessions từ hai task phụ thuộc. Đã nghiệm thu vào mirror, review và
fast-forward vào nhánh `factory/self-development`. Ba browser E2E gồm lịch sử
185 attempt sau polling, lỗi/retry và scope switch. Badge failed đã được sửa
contrast theo lỗi axe phát hiện. API dùng indexes trong migration 0003; schema
upgrade giữ nguyên dữ liệu local sau khi backup. Chi tiết và failure evidence:
[self-development report](factory-self-development.md). Chưa xác định đầy đủ
lỗi EPERM sau receipt completed ở lượt đầu; đã mở F39a, không ghi lượt đó PASS.
