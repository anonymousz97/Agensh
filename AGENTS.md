# SWE-Agent-Factory

## Product direction

Evolve Agensh into an operator-facing software engineering agent factory. Keep
the existing multi-agent harness and add a control plane for assigning work,
observing delivery, managing sessions and budgets, and reviewing integration
conflicts. The operator should be able to trace a requirement through task,
agent session, branch, pull request, checks, review and merge.

Communicate with the project owner in Vietnamese by default. Use English for
code identifiers. See [the factory roadmap](docs/swe-agent-factory.md) for the
proposed architecture, milestones and acceptance criteria.

The factory implementation lives in `factory/`; read its
[README](factory/README.md) and [implementation status](docs/factory-implementation.md)
before extending it. For the verified runtime matrix and limits, read the
[release report](docs/factory-release.md). The supported deployment is a
single host with project roles, local mirror delivery or isolated Gitea PRs,
real Codex via Agensh ACP or direct execution, and checks-only operation.
Use explicit test paths so private project clones under `out/` stay out of
discovery.

## Required operator views

- **Giao việc / Tasks:** project backlog, acceptance criteria, priority,
  dependencies, assignment, execution status and links to delivery evidence.
- **Tiến độ / Progress:** pipeline, blockers, activity timeline, CI and review
  results. Derive completion from accepted deliverables, not agent activity.
- **Git tree:** branches, commits, worktrees, ahead/behind state, diffs and PRs.
- **Sessions:** worker slots, session generations, current turns, idle/running/
  stopped/unknown states, lifecycle history and stop reasons.
- **Token burn:** input/output/cache usage, burn rate, budget and provider
  coverage. Show estimated money only with explicit model pricing metadata.
- **Conflicts:** confirmed merge conflicts, potential file overlap, ownership
  collisions and stale branches, each with evidence, owner and resolution state.

## Repository facts

- `core/agent/`: Python worker supervision, ACP adapters, session rotation,
  event emission and archives; supported harnesses include Copilot, Pi, Codex
  and Claude Code.
- `core/mini-router/`: TypeScript per-worker event router, not a web frontend.
- `core/board-service/`: FastAPI shared-context service backed by MySQL.
- `core/proxy/`: model proxy, per-agent usage ledger and token budget checks.
- `core/common/`: run clock and worker wake scheduling.
- `core/docker/`, `core/tools/`, `core/scripts/`: provisioning, stack generation
  and host utilities. Compose files are generated; update their source inputs.
- `skills/`: Python organization policies and event-driven runtime.
- `tasks/`: benchmark profiles and a real software-project example.
- `tasks/software_project_example/`: reusable CI, peer review, backlog and budget
  policies; its README explicitly states that a project runner is missing.
- `tasks/software_factory/` holds the assignment policy and per-run delivery
  profile. Keep benchmark behavior independent.
- `factory/src/agensh_factory/` is the FastAPI control plane, worker, adapters
  and Alembic migrations. `factory/web/` is the React operator UI.
  `factory/deploy/` defines the single-host Compose deployment.

## Architecture rules

1. Add the factory as a separate control plane with adapters to existing
   infrastructure. Preserve benchmark launchers and native harness behavior.
2. Keep worker credentials, gateway tokens, internal service secrets and Docker
   access on the server. Browsers must use the factory API.
3. Treat tasks, worker slots, sessions, turns and runs as distinct entities.
   A reconnect is not automatically a new session. Include project/run scope in
   records and authorization checks.
4. Use explicit task transitions, durable records and idempotent dispatch.
   Concurrent claims must have one owner; process restarts must not dispatch the
   same work twice. Record operator actions in an audit trail.
5. Reuse ACP lifecycle events and proxy usage data. Account for log replay,
   truncation, process restarts, missing events and unavailable providers.
   Missing telemetry is unknown, never a fabricated zero or healthy status.
6. Budget tokens are input plus output. Cached tokens are already included in
   normalized input; reasoning tokens can be part of output. Never add them
   again. Preserve the proxy's separate final-evaluation accounting.
7. Label overlapping files as potential conflicts. Confirm merge conflicts with
   a merge check against recorded commit SHAs in an isolated workspace. Never
   reset, clean or merge an operator's working checkout to inspect a conflict.
8. Preserve CI, review and protected-path policies. An agent's completion claim
   alone cannot mark a task accepted or authorize merge.
9. Separate demo fixtures from live adapters and clearly label data mode and
   freshness. A browser-only mock is not an integrated factory.
10. Support keyboard operation, useful loading/empty/error/stale states and
    responsive layouts. Prefer a compact operations interface with visible
    project/run context and actionable evidence.

## Working conventions

- Read the relevant component README and implementation before changing it.
- Keep task-specific prompts and settings in `tasks/`, reusable policies in
  `skills/`, and neutral infrastructure in `core/`.
- Build small vertical slices: persisted operation, adapter, API, operator
  view and validation. Document what works end to end and what remains planned.
- Avoid introducing infrastructure or replacing services without a concrete
  requirement. Use the existing factory stack unless a change has a clear benefit.
- Never commit credentials, private trajectories, generated stacks, logs,
  dependency folders or local run configuration.
- Preserve the existing MIT license and upstream attribution.

## Validation

Run checks relevant to changed files. Documentation-only work needs link and
diff review; it does not require provisioning Docker or consuming model tokens.
CI is defined in `.github/workflows/ci.yml`.

```bash
# Organization skill configurations, from repository root
python3 -m skills check --skill-config tasks/programbench/skill_pack.py
python3 -m skills check --skill-config tasks/deepswe/skill_pack.py
python3 -m skills check --skill-config tasks/software_project_example/skill_pack.py
python3 -m skills check --skill-config tasks/software_factory/skill_pack.py

# Factory, scoped to factory/tests and a disposable browser deployment
make -C factory setup check test
(cd factory/web && npx playwright install chromium)
make -C factory e2e

# Router (Node >=20.10; CI's primary build uses Node 22)
cd core/mini-router
npm ci --no-audit --no-fund
npm run build
node --test tests/external-dispatch.mjs
```

For Python edits, compile changed modules; worker-side code must remain Python
3.10 compatible, while host CI checks Python 3.11 and skill validation uses
3.13. For shell edits, run `bash -n` (or `sh -n` for POSIX scripts).
For prompt/profile/stack changes, run `bash core/scripts/render_check.sh <base-ref>`;
exit 3 means rendered differences that need review, not a successful no-op.
Add meaningful tests for task transitions, concurrent claims, dispatch replay,
authorization, metering and conflict classification when implementing them.
Report exactly which checks ran and any integration checks not performed.
