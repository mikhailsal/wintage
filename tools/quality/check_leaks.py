#!/usr/bin/env python3
"""Keep installation media and product keys out of git: the repository is public.

Looks at every file git holds: the index, and every version of every file in the history of any
ref (merges, removed files and links included). Unstaged changes are looked at once they are
staged. Fails when
- a path has a disk image, CD image, archive, executable, driver or font extension;
- a file is binary (a NUL byte, or not UTF-8) or bigger than 1 MB. Binary files that belong in
  git go into tools/quality/binary_allowlist.txt, with the owner's agreement; the list counts as
  it is in the index;
- a value from the [secrets] table of local.toml appears in a file, a path, a ref name, a commit
  message or a tag message. Values are compared as letters and digits in upper case, so
  "ABCDE-FGHIJ" also catches "abcde fghij". A secret is never printed, only its name, and a path
  that contains one is hidden;
- anything shaped like a Windows product key appears there: five dash-joined groups of five
  letters or digits (Windows 98 and later), or the OEM form NNNNN-OEM-NNNNNNN-NNNNN, in any
  case. A placeholder made of one repeated character (XXXXX-XXXXX-...) is allowed. This check
  needs no local.toml, so CI runs it too;
- it could not look: git fails, the clone is shallow, or a value in [secrets] cannot be searched
  for (not text, or shorter than 8 letters and digits).

Without local.toml (CI) the [secrets] check is skipped; the other checks run everywhere.

    uv run python tools/quality/check_leaks.py           # index and history (pre-push, CI)
    uv run python tools/quality/check_leaks.py --staged  # staged changes only (pre-commit)
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

ROOT = Path(__file__).resolve().parents[2]
SIZE_LIMIT = 1_000_000
MIN_SECRET_LENGTH = 8
ALLOWLIST = "tools/quality/binary_allowlist.txt"
SUBMODULE = b"160000"
IN_HISTORY = " in the git history"
KEY_SHAPES = (
    re.compile(r"(?<![0-9A-Z])[0-9A-Z]{5}(?:-[0-9A-Z]{5}){4}(?![0-9A-Z])"),
    re.compile(r"(?<![0-9A-Z])[0-9]{5}-OEM-[0-9]{7}-[0-9]{5}(?![0-9A-Z])"),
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


class CannotCheckError(Exception):
    """The check could not look, so it must not pass."""


@dataclass(frozen=True, order=True)
class Entry:
    """A version of a file in git: where it is and which object holds its content."""

    path: str
    oid: str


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
    """Read the [secrets] table of local.toml, skipping empty values and placeholders."""
    if not path.exists():
        return Secrets({})
    try:
        table = tomllib.loads(path.read_text(encoding="utf-8")).get("secrets", {})
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as failure:
        message = f"{path.name} cannot be read: {type(failure).__name__}"
        raise CannotCheckError(message) from None
    if not isinstance(table, dict):
        message = f"{path.name}: secrets is not a table"
        raise CannotCheckError(message)
    values: dict[str, str] = {}
    for name, raw in table.items():
        value = normalize(raw) if isinstance(raw, str) else ""
        if raw == "" or (value and len(set(value)) == 1):
            continue
        if len(value) < MIN_SECRET_LENGTH:
            message = (
                f"{path.name}: secret {name!r} cannot be searched for: it must be a string with "
                f"at least {MIN_SECRET_LENGTH} letters and digits. Keep it outside [secrets]"
            )
            raise CannotCheckError(message)
        values[str(name)] = value
    return Secrets(values)


def is_media_path(path: str) -> bool:
    """Tell whether the path's extension marks installation media or a part of one."""
    return PurePosixPath(path.lower()).suffix in MEDIA_SUFFIXES


def is_binary(data: bytes) -> bool:
    """Tell whether the data is anything but UTF-8 text."""
    try:
        return "\0" in data.decode("utf-8")
    except UnicodeDecodeError:
        return True


def git(root: Path, *args: str, stdin: bytes = b"") -> bytes:
    """Run git in the repository and return its output; a failure is an error, not "no leaks"."""
    done = subprocess.run(["git", *args], cwd=root, input=stdin, capture_output=True, check=False)
    if done.returncode != 0:
        reason = done.stderr.decode("utf-8", "replace").strip()
        message = f"git {args[0]} failed: {reason}"
        raise CannotCheckError(message)
    return done.stdout


def changed_entries(output: bytes) -> set[Entry]:
    """Files in the output of a git diff or log with --raw -z: a header, then a path."""
    entries: set[Entry] = set()
    fields = iter(output.split(b"\0"))
    for header in fields:
        if header.strip():
            _, mode, _, oid, _ = header.split()
            path = next(fields)
            if mode != SUBMODULE:
                entries.add(Entry(path.decode("utf-8", "replace"), oid.decode()))
    return entries


RAW = ("--raw", "-z", "--no-abbrev", "--no-renames", "--diff-filter=d")


def staged_entries(root: Path) -> set[Entry]:
    """Every added or changed file in the index."""
    return changed_entries(git(root, "diff", "--cached", *RAW))


def index_entries(root: Path, *paths: str) -> set[Entry]:
    """Every file in the index."""
    entries: set[Entry] = set()
    for record in git(root, "ls-files", "--stage", "-z", "--", *paths).split(b"\0"):
        if record:
            meta, path = record.split(b"\t", 1)
            mode, oid, _ = meta.split()
            if mode != SUBMODULE:
                entries.add(Entry(path.decode("utf-8", "replace"), oid.decode()))
    return entries


def history_entries(root: Path) -> set[Entry]:
    """Every version of every file in the history of any ref, whatever commit brought it in."""
    show = ("--all", "--root", "--diff-merges=separate", "--format=")
    return changed_entries(git(root, "log", *show, *RAW))


def contents(root: Path, entries: Iterable[Entry]) -> Iterator[tuple[Entry, int, bytes]]:
    """Each file with its size and content; the content of a file over the limit is not read."""
    ordered = sorted(entries)
    asked = "".join(f"{entry.oid}\n" for entry in ordered).encode()
    answer = git(root, "cat-file", "--batch-check=%(objecttype) %(objectsize)", stdin=asked)
    sizes: list[int] = []
    for entry, line in zip(ordered, answer.decode().splitlines(), strict=True):
        kind, _, count = line.partition(" ")
        if kind != "blob":
            message = f"git has no content for object {entry.oid}"
            raise CannotCheckError(message)
        sizes.append(int(count))
    command = ["git", "cat-file", "--batch"]
    with subprocess.Popen(
        command, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as process:
        for entry, size in zip(ordered, sizes, strict=True):
            data = b""
            if size <= SIZE_LIMIT and process.stdin and process.stdout:
                process.stdin.write(f"{entry.oid}\n".encode())
                process.stdin.flush()
                process.stdout.readline()
                data = process.stdout.read(size + 1)[:-1]
                if len(data) != size:
                    message = f"git could not read object {entry.oid}"
                    raise CannotCheckError(message)
            yield entry, size, data


def load_allowlist(root: Path) -> set[str]:
    """Binary files allowed in git, as the list is in the index: what a commit would hold."""
    allowed: set[str] = set()
    for _, _, data in contents(root, index_entries(root, ALLOWLIST)):
        lines = (
            raw.split("#", 1)[0].strip() for raw in data.decode("utf-8", "replace").splitlines()
        )
        allowed.update(line for line in lines if line)
    return allowed


def leaks_in(text: str, secrets: Secrets) -> list[str]:
    """Secrets and product keys in the text, described without showing them."""
    errors = [f"contains secret {name!r}" for name in secrets.found_in(text)]
    if shaped := key_shaped(text):
        errors.append(f"{shaped} string(s) shaped like a product key")
    return errors


def check_file(
    path: str, data: bytes, allowed: set[str], secrets: Secrets, size: int | None = None
) -> list[str]:
    """Problems with one file; size is its real size when the content was too big to read."""
    size = len(data) if size is None else size
    errors = [f"the path {leak}" for leak in leaks_in(path, secrets)]
    if is_media_path(path):
        errors.append("media file extension")
    elif is_binary(data) and path not in allowed:
        errors.append(f"binary file (not in {ALLOWLIST})")
    if size > SIZE_LIMIT:
        errors.append(f"{size} bytes (limit {SIZE_LIMIT})")
    # Without the NUL bytes, UTF-16 text reads as plain letters.
    errors.extend(leaks_in(data.replace(b"\0", b"").decode("utf-8", "replace"), secrets))
    return errors


def check_entries(root: Path, entries: set[Entry], secrets: Secrets, where: str = "") -> list[str]:
    """Problems with the files, each line starting with the path unless the path is a leak."""
    allowed = load_allowlist(root)
    errors: list[str] = []
    for entry, size, data in contents(root, entries):
        hidden = leaks_in(entry.path, secrets)
        name = f"(path hidden, object {entry.oid[:12]})" if hidden else entry.path
        problems = check_file(entry.path, data, allowed, secrets, size)
        errors.extend(f"{name}{where}: {problem}" for problem in problems)
    return errors


def check_history(root: Path, secrets: Secrets) -> list[str]:
    """Every file version that is not in the index, every ref name, commit and tag message."""
    if git(root, "rev-parse", "--is-shallow-repository").strip() == b"true":
        message = "the git history is cut short (shallow clone): run git fetch --unshallow"
        raise CannotCheckError(message)
    errors = check_entries(root, history_entries(root) - index_entries(root), secrets, IN_HISTORY)
    commits = git(root, "log", "--all", "--no-patch", "--format=%B")
    tag = "%(if:equals=tag)%(objecttype)%(then)%(contents)%(end)"
    refs = git(root, "for-each-ref", f"--format=%(refname)%0a{tag}")
    for name, output in (("commit messages", commits), ("ref names and tag messages", refs)):
        leaks = leaks_in(output.decode("utf-8", "replace"), secrets)
        errors.extend(f"{name}{IN_HISTORY}: {leak}" for leak in leaks)
    return errors


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    """Print every problem; exit 1 if there is any."""
    staged = "--staged" in (sys.argv[1:] if argv is None else argv)
    secrets = Secrets({})
    try:
        secrets = load_secrets(root / "local.toml")
        if staged:
            errors = check_entries(root, staged_entries(root), secrets)
        else:
            errors = check_entries(root, index_entries(root), secrets)
            errors += check_history(root, secrets)
    except CannotCheckError as failure:
        reason = str(failure)
        shown = "the reason contains a key and is hidden" if leaks_in(reason, secrets) else reason
        print(f"the leak check could not run: {shown}")
        return 1
    for error in errors:
        print("LEAK", error)
    if errors:
        print(f"{len(errors)} problem(s). Media and keys never go into git (CLAUDE.md, Rules).")
        if any(IN_HISTORY in error for error in errors):
            print("Removing a file does not take it out of the history: rewrite before pushing.")
        return 1
    where = "staged files" if staged else "index and history"
    note = f"{len(secrets.values)} secret(s) from local.toml" if secrets.values else "no secrets"
    print(f"leaks ok ({where}; {note})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
