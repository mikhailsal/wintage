#!/usr/bin/env python3
"""Size limits for everything in the repository's code folders.

Limits: source files <= 500 lines, test files <= 1000 lines, Python functions <= 80 lines.
Exceptions live in tools/quality/size_allowlist.txt with their current size; an exception
may shrink, never grow, and adding one needs the owner's agreement.

    uv run python tools/quality/check_sizes.py
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST = ROOT / "tools" / "quality" / "size_allowlist.txt"
CHECKED = ("src", "tests", "tools", "hooks")
SOURCE_LIMIT = 500
TEST_LIMIT = 1000
FUNCTION_LIMIT = 80
SUFFIXES = (".py", ".sh", "")  # "" covers hooks without an extension


def checked_files() -> list[Path]:
    """Every code file under the checked folders, relative to the root."""
    return [
        path.relative_to(ROOT)
        for folder in CHECKED
        for path in sorted((ROOT / folder).rglob("*"))
        if path.is_file() and path.suffix in SUFFIXES and "__pycache__" not in path.parts
    ]


def line_count(text: str) -> int:
    """Lines as an editor shows them (a last line without a newline counts too)."""
    return text.count("\n") + (0 if text.endswith("\n") or not text else 1)


def measure(rel: Path) -> list[tuple[str, int, int]]:
    """(key, size, limit) for the file and for each of its Python functions."""
    text = (ROOT / rel).read_text(encoding="utf-8")
    limit = TEST_LIMIT if rel.parts[0] == "tests" else SOURCE_LIMIT
    out = [(rel.as_posix(), line_count(text), limit)]
    if rel.suffix == ".py":
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                end = node.end_lineno or node.lineno
                key = f"{rel.as_posix()}::{node.name}"
                out.append((key, end - node.lineno + 1, FUNCTION_LIMIT))
    return out


def load_allowlist() -> dict[str, int]:
    """Allowlisted keys and their recorded sizes."""
    allowed: dict[str, int] = {}
    if ALLOWLIST.exists():
        for raw in ALLOWLIST.read_text(encoding="utf-8").splitlines():
            line = raw.split("#", 1)[0].strip()
            if line:
                key, size = line.rsplit(None, 1)
                allowed[key] = int(size)
    return allowed


def main() -> int:
    """Print every violation; exit 1 if there is any."""
    allowed = load_allowlist()
    errors: list[str] = []
    for rel in checked_files():
        for key, size, limit in measure(rel):
            cap = allowed.get(key, limit)
            if size > cap:
                where = "allowlisted at" if key in allowed else "limit"
                errors.append(f"{key}: {size} lines ({where} {cap})")
    for error in errors:
        print("SIZE", error)
    if errors:
        print(f"{len(errors)} size violation(s). Split by responsibility; do not raise limits.")
        return 1
    print("sizes ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
