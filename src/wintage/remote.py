"""``wintage --host NAME``: run a command on another computer as if it ran here.

The files it reads go along, those it writes come back, and it prints and ends as it would here.
The other end is :mod:`wintage.serving`; one connection of SSH carries all of it.
"""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import tarfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, TYPE_CHECKING, Literal

from wintage.carried import full_name
from wintage.discmaking import check_sources, name_of
from wintage.faces import FontFileError, check_font_file
from wintage.hosts import Host, HostError, no_answer
from wintage.recipe import SUFFIX, load_recipe
from wintage.serving import PROTOCOL
from wintage.targets import UsageError

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterator


@dataclass
class Cargo:
    """The files that a command names: by their full names, those it reads and those it writes."""

    folder: str = field(default_factory=lambda: str(Path.cwd()))
    reads: dict[str, Path] = field(default_factory=dict)
    writes: dict[str, Path] = field(default_factory=dict)

    def read(self, path: Path) -> None:
        """Take a file along, or a folder with all that is in it."""
        self.reads[full_name(self.folder, path)] = path

    def read_recipe(self, path: Path) -> None:
        """Take a recipe along with its pictures."""
        self.read(path)
        for step in load_recipe(path).steps:
            if step.wait is not None and step.wait.image_file is not None:
                self.read(step.wait.image_file)

    def write(self, path: Path) -> None:
        """Bring a file back."""
        if not path.parent.is_dir():  # better told before the command does anything
            raise UsageError(f"no folder {path.parent}")
        if path.is_dir():
            raise UsageError(f"a folder, not a file: {path}")
        self.writes[full_name(self.folder, path)] = path

    def places(self) -> dict[str, str]:
        """Return where in the archive each file is that is read."""
        return {each: f"{n}/{name_of(path)}" for n, (each, path) in enumerate(self.reads.items())}

    def outputs(self) -> dict[str, str]:
        """Return a place for each file that is written, beside the archive."""
        return {each: f"out{n}/{path.name}" for n, (each, path) in enumerate(self.writes.items())}

    def pack(self, to: IO[bytes], mode: Literal["w|", "w:"] = "w|") -> None:
        """Write the archive with them."""
        places = self.places()
        with tarfile.open(fileobj=to, mode=mode, dereference=True) as archive:
            for each, path in self.reads.items():
                archive.add(path, places[each], filter=_nameless)


def cargo_of(args: argparse.Namespace) -> Cargo:
    """Find the files among the options of a command."""
    cargo, named = Cargo(), vars(args)
    if named.get("image") is not None:
        cargo.read(args.image)
    if str(named.get("recipe", "")).endswith(SUFFIX):  # else the name of one that is there
        cargo.read_recipe(Path(args.recipe))
    if named.get("add") is not None:
        try:
            check_font_file(args.add, args.add.name)
        except FontFileError as error:
            raise UsageError(str(error)) from error
        cargo.read(args.add)
    if named.get("files"):
        check_sources(args.files)
        for file in args.files:
            cargo.read(file)
    for out in (named.get("shot"), named.get("out")):
        if out is not None:
            cargo.write(Path(out))
    return cargo


def _nameless(member: tarfile.TarInfo) -> tarfile.TarInfo:
    """Leave out who owns the file here."""
    member.uid = member.gid = 0
    member.uname = member.gname = ""
    return member


def _send(cargo: Cargo, words: list[str], to: IO[bytes]) -> None:
    asked = {
        "protocol": PROTOCOL,
        "words": words,
        "folder": cargo.folder,
        "inputs": cargo.places(),
        "outputs": cargo.outputs(),
    }
    to.write(json.dumps(asked).encode("ascii") + b"\n")
    cargo.pack(to)
    to.flush()


def _parts(answer: IO[bytes]) -> Iterator[tuple[dict[str, int | str], bytes]]:
    """Read the parts of the answer until it ends, or is cut short."""
    while line := answer.readline():
        try:
            head = json.loads(line)
            size = int(head["size"])
        except (ValueError, TypeError, KeyError) as error:  # a greeting of the other computer
            raise HostError(f"no answer of wintage, but {line[:80]!r}") from error
        data = answer.read(size)
        if len(data) < size:
            return
        yield head, data


def _take(cargo: Cargo, answer: IO[bytes]) -> int | None:
    """Print what comes, save the files; return the exit code, or None if there was none."""
    files, saved = list(cargo.writes.values()), True
    for head, data in _parts(answer):
        if head["kind"] == "end":
            code = int(head["code"])
            return code if saved else code or 1
        if head["kind"] == "file":
            file = files[int(head["number"])]
            try:
                file.write_bytes(data)
            except OSError as error:  # the command has done its work all the same
                sys.stderr.write(f"wintage: {error}\n")
                saved = False
        else:
            stream = sys.stdout if head["kind"] == "out" else sys.stderr
            stream.write(data.decode("utf-8", "surrogateescape"))
            stream.flush()
    return None


def run_there(host: Host, args: argparse.Namespace, words: list[str]) -> int:
    """Run the words of a command on that computer; return its exit code."""
    cargo = cargo_of(args)
    command = host.wintage("serve", shared=True)
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        assert process.stdin is not None  # noqa: S101 - for the type checker: both are pipes
        assert process.stdout is not None  # noqa: S101
        try:
            with contextlib.suppress(BrokenPipeError):  # it has ended already: see what it said
                _send(cargo, words, process.stdin)
            code = _take(cargo, process.stdout)
        except BaseException:
            process.terminate()
            raise
        finally:
            with contextlib.suppress(BrokenPipeError):
                process.stdin.close()
    if code is not None:
        return code
    raise no_answer(host, process.returncode, "serve")
