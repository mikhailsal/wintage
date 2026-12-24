#!/usr/bin/env python3
"""Keep installation media and product keys out of git: the repository is public.

Looks at every file git holds: the index, and every version of every file in the history of any
ref (merges, removed files, links and submodule paths included). Unstaged changes are looked at
once they are staged. Fails when
- a path has a disk image, CD image, archive, executable, driver or font extension;
- a file is binary (a NUL byte, or not UTF-8) or bigger than 1 MB. Binary files that belong in
  git go into tools/quality/binary_allowlist.txt, with the owner's agreement; the list counts as
  it is in the index;
- a value from the [secrets] table of local.toml appears in a file, a path, a ref name, a commit
  message, a tag message or the name of an author or tagger. Values are compared as letters and
  digits in upper case, so "ABCDE-FGHIJ" also catches "abcde fghij". A secret is never printed,
  only its name, and a path that contains one is hidden;
- anything shaped like a Windows product key appears there: five dash-joined groups of five
  letters or digits (Windows 98 and later), or the OEM form NNNNN-OEM-NNNNNNN-NNNNN, in any
  case. A placeholder made of one repeated character (XXXXX-XXXXX-...) is allowed. This check
  needs no local.toml, so CI runs it too;
- it could not look: git fails, the clone is shallow, a ref names a file or a folder instead of
  a commit, or a value in [secrets] cannot be searched for (not text, or shorter than 8 letters
  and digits).

Without local.toml (CI) the [secrets] check is skipped; the other checks run everywhere.

    uv run python tools/quality/check_leaks.py           # index and history (make check, CI)
    uv run python tools/quality/check_leaks.py --push    # also what git tells pre-push on stdin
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
OID = "[0-9a-f]{40}|[0-9a-f]{64}"
# From the right: a ref name can hold any space but this one, and the first field is what the
# user typed.
PUSH_LINE = re.compile(f"(.+) ({OID}) ([^ ]+) ({OID})\n?")
OBJECT_HEADER = re.compile(f"({OID}) (commit|tag) ([0-9]+)\n".encode())
IN_HISTORY = " in the git history"
# Whatever stands around a key: in a binary file or an old encoding that can look like a letter.
KEY_SHAPES = (
    re.compile(r"[0-9A-Z]{5}(?:-[0-9A-Z]{5}){4}"),
    re.compile(r"[0-9]{5}-OEM-[0-9]{7}-[0-9]{5}"),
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
    """A version of a file in git: where it is and which object holds its content.

    A submodule has a path here, but its content is in another repository: its oid is empty.
    """

    path: str
    oid: str


@dataclass(frozen=True)
class Push:
    """What a git push sends: the objects, and the ref names on both sides."""

    oids: tuple[str, ...] = ()
    names: tuple[str, ...] = ()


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
    count = 0
    for shape in KEY_SHAPES:
        match = shape.search(upper)
        while match:
            real = len(set(normalize(match.group().replace("-OEM-", "")))) > 1
            count += real
            # A key can begin inside a placeholder.
            match = shape.search(upper, match.end() if real else match.start() + 1)
    return count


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


# A push sends the real objects, whatever refs/replace shows in their place.
GIT = ("git", "--no-replace-objects")


def git(root: Path, *args: str, stdin: bytes = b"") -> bytes:
    """Run git in the repository and return its output; a failure is an error, not "no leaks"."""
    done = subprocess.run([*GIT, *args], cwd=root, input=stdin, capture_output=True, check=False)
    if done.returncode != 0:
        reason = done.stderr.decode("utf-8", "replace").strip()
        message = f"git {args[0]} failed: {reason}"
        raise CannotCheckError(message)
    return done.stdout


def entry_of(path: bytes, mode: bytes, oid: bytes) -> Entry:
    """Make an entry from what git prints about a file."""
    return Entry(path.decode("utf-8", "replace"), "" if mode == SUBMODULE else oid.decode())


def changed_entries(output: bytes) -> set[Entry]:
    """Files in the output of a git diff or log with --raw -z: a header, then a path."""
    entries: set[Entry] = set()
    fields = iter(output.split(b"\0"))
    for header in fields:
        if header.strip():
            _, mode, _, oid, _ = header.split()
            entries.add(entry_of(next(fields), mode, oid))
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
            entries.add(entry_of(path, mode, oid))
    return entries


def history_entries(root: Path, push: Push) -> set[Entry]:
    """Every version of every file in the history of any ref, whatever commit brought it in."""
    show = ("--root", "--diff-merges=separate", "--no-show-signature", "--format=")
    return changed_entries(git(root, "log", *show, *RAW, "--all", *push.oids, "--"))


def contents(root: Path, entries: Iterable[Entry]) -> Iterator[tuple[Entry, int, bytes]]:
    """Each file with its size and content; the content of a file over the limit is not read."""
    ordered = sorted(entries)
    files = [entry for entry in ordered if entry.oid]
    yield from ((entry, 0, b"") for entry in ordered if not entry.oid)
    asked = "".join(f"{entry.oid}\n" for entry in files).encode()
    answer = git(root, "cat-file", "--batch-check", stdin=asked).splitlines(keepends=True)
    sizes: list[int] = []
    for entry, header in zip(files, answer, strict=True):
        _, kind, count = [*header.split(), b""][:3]
        if kind != b"blob":
            message = f"git has no content for object {entry.oid}"
            raise CannotCheckError(message)
        sizes.append(int(count))
    command = [*GIT, "cat-file", "--batch"]
    with subprocess.Popen(
        command, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as process:
        for entry, size, header in zip(files, sizes, answer, strict=True):
            data = b""
            if size <= SIZE_LIMIT and process.stdin and process.stdout:
                process.stdin.write(f"{entry.oid}\n".encode())
                process.stdin.flush()
                # The same header as before, or git has no such object now and sends no content.
                same = process.stdout.readline() == header
                data = process.stdout.read(size + 1) if same else b""
                if len(data) != size + 1:
                    message = f"git could not read object {entry.oid}"
                    raise CannotCheckError(message)
            yield entry, size, data[:size]
        process.communicate()
    if process.returncode != 0:
        message = f"git cat-file failed with exit code {process.returncode}"
        raise CannotCheckError(message)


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
    # Without the NUL bytes, UTF-16 and UTF-32 text reads as plain letters.
    errors.extend(leaks_in(data.replace(b"\0", b"").decode("utf-8", "replace"), secrets))
    return errors


def check_entries(root: Path, entries: set[Entry], secrets: Secrets, where: str = "") -> list[str]:
    """Problems with the files, each line starting with the path unless the path is a leak."""
    allowed = load_allowlist(root)
    errors: list[str] = []
    for entry, size, data in contents(root, entries):
        hidden = leaks_in(entry.path, secrets)
        name = (
            f"(path hidden, object {entry.oid[:12] or 'of a submodule'})" if hidden else entry.path
        )
        problems = check_file(entry.path, data, allowed, secrets, size)
        errors.extend(f"{name}{where}: {problem}" for problem in problems)
    return errors


def commits_and_tags(root: Path, push: Push) -> Iterator[tuple[str, str]]:
    """Every commit and tag object as git stores it: names, message, the tags a merge took in."""
    no_files = ("--objects", "--no-object-names", "--filter=tree:0")
    asked = git(root, "rev-list", *no_files, "--all", *push.oids, "--")
    answer = git(root, "cat-file", "--batch", stdin=asked)
    start = 0
    for oid in asked.split():
        header = OBJECT_HEADER.match(answer, start)
        end = header.end() + int(header[3]) if header else 0
        if not header or header[1] != oid or answer[end : end + 1] != b"\n":
            message = f"git could not read object {oid.decode()}"
            raise CannotCheckError(message)
        text = answer[header.end() : end].decode("utf-8", "replace")
        yield f"{header[2].decode()} {oid.decode()[:12]}", text
        start = end + 1
    if start != len(answer):  # the last object is longer than its header says
        message = "git printed more than it was asked for, so not all of it was looked at"
        raise CannotCheckError(message)


def check_history(root: Path, tracked: set[Entry], secrets: Secrets, push: Push) -> list[str]:
    """Every file version that is not tracked now, every ref name, commit and tag."""
    if git(root, "rev-parse", "--is-shallow-repository").strip() == b"true":
        message = "the git history is cut short (shallow clone): run git fetch --unshallow"
        raise CannotCheckError(message)
    refs = git(root, "for-each-ref", "--format=%(objectname)").decode().split()
    tips = [f"{oid}^{{}}\n" for oid in {*refs, *push.oids}]
    asked = "".join(tips).encode()
    kinds = git(root, "cat-file", "--batch-check=%(objecttype)", stdin=asked).split()
    if kinds != [b"commit"] * len(tips):
        message = "a ref names something that is not a commit, so its content was not looked at"
        raise CannotCheckError(message)
    errors = check_entries(root, history_entries(root, push) - tracked, secrets, IN_HISTORY)
    for name, text in commits_and_tags(root, push):
        errors.extend(f"{name}{IN_HISTORY}: {leak}" for leak in leaks_in(text, secrets))
    names = git(root, "for-each-ref", "--format=%(refname)").decode("utf-8", "replace")
    leaks = leaks_in(names + "\n".join(push.names), secrets)
    errors.extend(f"ref names: {leak}" for leak in leaks)
    return errors


def read_push(lines: Iterable[str]) -> Push:
    """Read what git tells a pre-push hook: "local-ref oid remote-ref oid" for each ref."""
    push = Push()
    for line in lines:
        fields = PUSH_LINE.fullmatch(line)
        source, oid, target, _ = fields.groups() if fields else ("", "", "", "")
        deletion = source == "(delete)"
        if not fields or deletion == bool(oid.strip("0")):
            message = "git described the push in an unknown way"
            raise CannotCheckError(message)
        if not deletion:  # that sends nothing
            push = Push((*push.oids, oid), (*push.names, source, target))
    return push


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    """Print every problem; exit 1 if there is any."""
    options = sys.argv[1:] if argv is None else argv
    staged = "--staged" in options
    secrets = Secrets({})
    try:
        secrets = load_secrets(root / "local.toml")
        if staged:
            errors = check_entries(root, staged_entries(root), secrets)
        else:
            push = read_push(sys.stdin) if "--push" in options else Push()
            tracked = index_entries(root)
            errors = check_entries(root, tracked, secrets)
            errors += check_history(root, tracked, secrets, push)
    except CannotCheckError as failure:
        reason = str(failure)
        shown = "the reason contains a key and is hidden" if leaks_in(reason, secrets) else reason
        print(f"the leak check could not run: {shown}")
        return 1
    for error in errors:
        print("LEAK", error)
    if errors:
        print(f"{len(errors)} problem(s). Media and keys never go into git (CLAUDE.md, Rules).")
        if not staged:
            print("Removing a committed file leaves it in the history: rewrite before pushing.")
        return 1
    where = "staged files" if staged else "index and history"
    note = f"{len(secrets.values)} secret(s) from local.toml" if secrets.values else "no secrets"
    print(f"leaks ok ({where}; {note})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
