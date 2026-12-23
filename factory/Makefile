.PHONY: test check web
test:
	uv run --project . pytest -c pyproject.toml tests -q
check:
	uv run --project . ruff check src tests
	uv run --project . ruff format --check src tests
web:
	npm --prefix web run build
