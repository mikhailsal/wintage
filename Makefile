.PHONY: sync check test test-integration install-hooks

sync:
	uv sync --locked

check:
	sh tools/quality/check.sh

test:
	uv run --locked pytest

test-integration:
	uv run --locked pytest -m integration

install-hooks:
	git config core.hooksPath hooks
