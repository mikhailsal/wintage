#!/bin/sh
# Quality gates. The pre-push hook (make install-hooks) and CI run this same script.
#   sh tools/quality/check.sh
# 1. ruff format and ruff lint (all rules, see pyproject.toml)
# 2. mypy --strict for src, tests and tools
# 3. shellcheck for every shell script that git does not ignore, new ones too
# 4. size limits (tools/quality/check_sizes.py)
# 5. no media, binaries or product keys in files and history (tools/quality/check_leaks.py)
# 6. unit tests (no emulator; `make test-integration` starts one)
set -eu
cd "$(dirname "$0")/../.."

uv run --locked ruff format --check .
uv run --locked ruff check .
uv run --locked mypy
git ls-files -z --cached --others --exclude-standard -- '*.sh' 'hooks/*' | xargs -0 shellcheck
uv run --locked python tools/quality/check_sizes.py
uv run --locked python tools/quality/check_leaks.py
uv run --locked pytest -q
