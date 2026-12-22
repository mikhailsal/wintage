#!/usr/bin/env python3
"""Keep installation media and product keys out of git: the repository is public.

Fails when
- a path in git (tracked now, staged, or anywhere in the history) has a disk image, CD image,
  archive, executable, driver or font extension;
- a tracked or staged file is binary or bigger than 1 MB (binary files that belong in git go
  into tools/quality/binary_allowlist.txt, with the owner's agreement);
- a value from the [secrets] table of local.toml appears in a tracked file, in the staged
  changes or anywhere in the history, commit and tag messages included. Values are compared as
  letters and digits in upper case, so "ABCDE-FGHIJ" also catches "abcde fghij". A secret is
  never printed, only its name;
- anything shaped like a Windows product key appears there: five dash-joined groups of five
  letters or digits (Windows 98 and later), or the OEM form NNNNN-OEM-NNNNNNN-NNNNN, in any
  case. A placeholder made of one repeated character (XXXXX-XXXXX-...) is allowed. This check
  needs no local.toml, so CI runs it too;
- git fails, or the clone is shallow: a check that could not look does not pass.

Without local.toml (CI) the [secrets] check is skipped; the other checks run everywhere.

    uv run python tools/quality/check_leaks.py           # files and history (pre-push, CI)
    uv run python tools/quality/check_leaks.py --staged  # the index only (pre-commit)
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
SIZE_LIMIT = 1_000_000
MIN_SECRET_LENGTH = 8
KEY_SHAPES = (
    re.compile(r"(?<![0-9A-Z-])[0-9A-Z]{5}(?:-[0-9A-Z]{5}){4}(?![0-9A-Z-])"),
    re.compile(r"(?<![0-9A-Z-])[0-9]{5}-OEM-[0-9]{7}-[0-9]{5}(?![0-9A-Z-])"),
)
# fmt: off
MEDIA_SUFFIXES = frozenset({
    # disk, floppy and CD images
    ".iso", ".img", ".ima", ".vfd", ".dsk", ".flp", ".qcow2", ".vmdk", ".vdi", ".vhd", ".vhdx",
    ".hdd", ".dmg", ".chd", ".wim", ".cue", ".bin", ".nrg", ".mdf", ".mds", ".ccd", ".rom",
    # archives and installers
    ".zip", ".7z", ".rar", ".arj", ".lzh", ".cab", ".msi",
    # executables, drivers and their descriptions, fonts
    ".exe", ".com", ".dll", ".sys", ".vxd", ".386", ".drv", ".cpl", ".ocx", ".inf", ".pnf",
    ".fon", ".fnt", ".ttf",
})
# fmt: on


@dataclass(frozen=True)
class Secrets:
    """Secret values by name, normalized for searching."""

    values: dict[str, str]

    def found_in(self, text: str) -> list[str]:
        """Names of the secrets whose value occurs in the text."""
        flat = normalize(text)
        return sorted(name for name, value in self.values.items() if value in flat)


def normalize(text: str) -> str:
    """Letters and digits only, upper case: the form secrets are compared in."""
    return re.sub(r"[^0-9A-Z]", "", text.upper())


def key_shaped(text: str) -> int:
    """Count the strings shaped like a product key, placeholders aside."""
    upper = text.upper()
    found = (match.group() for shape in KEY_SHAPES for match in shape.finditer(upper))
    return sum(1 for key in found if len(set(normalize(key.replace("OEM", "")))) > 1)


def load_secrets(path: Path) -> Secrets:
    """Read the [secrets] table of local.toml, skipping placeholders and very short values."""
    if not path.exists():
        return Secrets({})
    table = tomllib.loads(path.read_text(encoding="utf-8")).get("secrets", {})
    values: dict[str, str] = {}
    for name, raw in table.items():
        value = normalize(raw) if isinstance(raw, str) else ""
        if len(value) >= MIN_SECRET_LENGTH and len(set(value)) > 1:
            values[str(name)] = value
    return Secrets(values)


def is_media_path(path: str) -> bool:
    """Tell whether the path's extension marks installation media or a part of one."""
    return PurePosixPath(path.lower()).suffix in MEDIA_SUFFIXES


def is_binary(data: bytes) -> bool:
    """Tell whether the data is binary: a NUL byte near the start, as git decides."""
    return b"\0" in data[:8192]


def git(root: Path, *args: str) -> bytes:
    """Run git in the repository and return its output; a failure is an error, not "no leaks"."""
    return subprocess.run(["git", *args], cwd=root, capture_output=True, check=True).stdout


def log(root: Path, *args: str) -> bytes:
    """Run git log over every ref; -m shows what a merge commit itself brought in."""
    options = ("--all", "-m", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color")
    return git(root, "-c", "log.showRoot=true", "log", *options, *args)


def split_paths(output: bytes) -> list[str]:
    """Paths from NUL-separated git output."""
    return [part.decode("utf-8", "replace") for part in output.split(b"\0") if part.strip()]


def load_allowlist(root: Path) -> set[str]:
    """Binary files allowed in git."""
    path = root / "tools" / "quality" / "binary_allowlist.txt"
    if not path.exists():
        return set()
    lines = (raw.split("#", 1)[0].strip() for raw in path.read_text(encoding="utf-8").splitlines())
    return {line for line in lines if line}


def check_file(path: str, data: bytes, allowed: set[str], secrets: Secrets) -> list[str]:
    """Problems with one file's content."""
    errors: list[str] = []
    if is_media_path(path):
        errors.append(f"{path}: media file extension")
    if len(data) > SIZE_LIMIT:
        errors.append(f"{path}: {len(data)} bytes (limit {SIZE_LIMIT})")
    if is_binary(data) and path not in allowed:
        errors.append(f"{path}: binary file (not in tools/quality/binary_allowlist.txt)")
    text = data.decode("utf-8", "replace")
    errors.extend(f"{path}: contains secret {name!r}" for name in secrets.found_in(text))
    if shaped := key_shaped(text):
        errors.append(f"{path}: {shaped} string(s) shaped like a product key")
    return errors


def check_staged(root: Path, secrets: Secrets) -> list[str]:
    """Every added or changed file in the index."""
    allowed = load_allowlist(root)
    errors: list[str] = []
    names = git(root, "diff", "--cached", "--name-only", "-z", "--no-renames", "--diff-filter=d")
    for path in split_paths(names):
        errors.extend(check_file(path, git(root, "show", f":{path}"), allowed, secrets))
    return errors


def check_tracked(root: Path, secrets: Secrets) -> list[str]:
    """Every tracked file as it is in the working tree."""
    allowed = load_allowlist(root)
    errors: list[str] = []
    for path in split_paths(git(root, "ls-files", "-z")):
        file = root / path
        if file.is_file():
            errors.extend(check_file(path, file.read_bytes(), allowed, secrets))
    return errors


def check_history(root: Path, secrets: Secrets) -> list[str]:
    """Every path, change and message in every commit reachable from any ref, and tag messages."""
    if git(root, "rev-parse", "--is-shallow-repository").strip() == b"true":
        return ["the git history is cut short (shallow clone): run git fetch --unshallow"]
    paths = set(split_paths(log(root, "--format=", "--name-only", "-z")))
    errors = [
        f"{path}: media file extension in the git history"
        for path in sorted(paths)
        if is_media_path(path)
    ]
    numstat = log(root, "--format=", "--numstat", "-z")
    allowed = load_allowlist(root)
    binary = {
        record.split("\t", 2)[2] for record in split_paths(numstat) if record.startswith("-\t-\t")
    }
    errors.extend(
        f"{path}: binary file in the git history (not in tools/quality/binary_allowlist.txt)"
        for path in sorted(binary - allowed)
        if not is_media_path(path)
    )
    changes = log(root, "-p", "--text", "--format=")
    messages = git(root, "log", "--all", "--no-patch", "--format=%B")
    tags = git(
        root, "for-each-ref", "--format=%(if:equals=tag)%(objecttype)%(then)%(contents)%(end)"
    )
    text = b"\n".join((changes, messages, tags)).decode("utf-8", "replace")
    errors.extend(
        f"secret {name!r} is in the git history: rewrite it out before pushing"
        for name in secrets.found_in(text)
    )
    if shaped := key_shaped(text):
        errors.append(f"{shaped} string(s) shaped like a product key in the git history")
    return errors


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    """Print every problem; exit 1 if there is any."""
    staged = "--staged" in (sys.argv[1:] if argv is None else argv)
    secrets = load_secrets(root / "local.toml")
    try:
        if staged:
            errors = check_staged(root, secrets)
        else:
            errors = check_tracked(root, secrets) + check_history(root, secrets)
    except subprocess.CalledProcessError as failure:
        reason = failure.stderr.decode("utf-8", "replace").strip()
        print(f"the leak check could not run: {' '.join(failure.cmd[:4])} failed: {reason}")
        return 1
    for error in errors:
        print("LEAK", error)
    if errors:
        print(f"{len(errors)} problem(s). Media and keys never go into git (CLAUDE.md, Rules).")
        return 1
    where = "staged files" if staged else "tracked files and history"
    note = f"{len(secrets.values)} secret(s) from local.toml" if secrets.values else "no local.toml"
    print(f"leaks ok ({where}; {note})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
