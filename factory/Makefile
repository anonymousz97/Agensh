.DEFAULT_GOAL := test
.PHONY: setup test check web e2e package-check acceptance acceptance-part compose-smoke live live-browser github-smoke endurance endurance-mysql

SOAK_SECONDS ?= 3600
SOAK_INTERVAL ?= 15

# No model calls. This commands only disposable HTTP/worker processes and repositories.
endurance:
	uv run --locked python tests/endurance.py --seconds "$(SOAK_SECONDS)" --interval "$(SOAK_INTERVAL)"

endurance-mysql:
	uv run --locked python tests/endurance.py --mysql --seconds "$(SOAK_SECONDS)" --interval "$(SOAK_INTERVAL)"

setup:
	uv sync --locked
	npm ci --prefix web --no-audit --no-fund

# Limit collection to this checkout even if the repo hosts its own workspaces.
test:
	uv run --locked pytest -c pyproject.toml tests -q --tb=short -rs

check:
	uv run --locked ruff check src tests deploy
	uv run --locked ruff format --check src tests deploy
	bash -n dev.sh
	bash -n deploy/stack.sh

web:
	npm --prefix web run build

e2e: web
	npm --prefix web run test:e2e

package-check:
	uv run --locked python tests/check_package.py

# Requires a disposable factory_test database, local images and Chromium.
acceptance acceptance-part: export FACTORY_TEST_GITEA = 1
acceptance acceptance-part: export FACTORY_LIVE_CODEX = 0
acceptance acceptance-part: export FACTORY_LIVE_PLANNER = 0
acceptance acceptance-part: export FACTORY_LIVE_GITEA_REPAIR = 0
acceptance acceptance-part: export FACTORY_LIVE_GITHUB = 0
acceptance acceptance-part: export FACTORY_LIVE_ANTIGRAVITY = 0
acceptance acceptance-part: export FACTORY_TEST_AGY = 0
acceptance acceptance-part: export FACTORY_TEST_DEPLOY = 0
acceptance acceptance-part: require-test-db
.PHONY: require-test-db
require-test-db:
	@test -n "$$FACTORY_TEST_MYSQL_URL" || { echo "Set FACTORY_TEST_MYSQL_URL to a disposable MySQL factory_test database" >&2; exit 2; }

acceptance:
	$(MAKE) check test e2e
	$(MAKE) package-check

# Every backend partition must have a separate disposable database.
acceptance-part:
	@case "$$FACTORY_CI_PART" in \
	    1|2|3) uv run --locked pytest -c pyproject.toml tests -q --tb=short -rs --factory-part "$$FACTORY_CI_PART" ;; \
	    browser) $(MAKE) check e2e && $(MAKE) package-check ;; \
	    *) echo "Use FACTORY_CI_PART=1, 2, 3 or browser" >&2; exit 2 ;; \
	esac

# Only on a trusted host. Starts two privileged nested Docker daemons.
compose-smoke:
	FACTORY_TEST_DEPLOY=1 uv run --locked pytest -c pyproject.toml tests/test_compose.py -qs --tb=short

# Explicitly opt in to billable real Codex calls. Run once on disposable SQLite.
live:
	env -u FACTORY_TEST_MYSQL_URL FACTORY_TEST_GITEA=1 FACTORY_LIVE_CODEX=1 FACTORY_LIVE_ANTIGRAVITY=0 \
		uv run --locked pytest -c pyproject.toml tests/test_live_*.py -qs --tb=short

# Separate opt-in for one billable browser-to-PR workflow on a temporary project.
live-browser: web
	FACTORY_TEST_GITEA=1 FACTORY_LIVE_CODEX=1 npm --prefix web run test:e2e -- live.spec.ts

# Writes to a chosen disposable private GitHub.com repo. Leaves its branch and closed draft for inspection.
github-smoke:
	@test -n "$$FACTORY_GITHUB_SMOKE_REPO" || { echo "Set FACTORY_GITHUB_SMOKE_REPO to a disposable private owner/repo" >&2; exit 2; }
	env -u FACTORY_TEST_MYSQL_URL FACTORY_LIVE_GITHUB=1 uv run --locked pytest -c pyproject.toml tests/github_smoke.py -qs --tb=short
