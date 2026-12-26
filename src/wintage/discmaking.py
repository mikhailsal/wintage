"""Make a CD image of files and folders of this computer, for a guest to read.

Each file is on it under two names (ISO 9660 with Joliet): the real one, which Windows 95 and later
show, and a short one in Latin capitals for DOS. A file keeps its time. No other program is needed.
"""

from __future__ import annotations

import os
import re
import shutil
import struct
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, BinaryIO

from wintage.iso9660 import MAGIC, SECTOR

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

LONGEST_NAME = 64  # letters: of Joliet
LARGEST_FILE = (1 << 31) - 1  # bytes: Windows 98 counts no further
MOST_FOLDERS = 0xFFFF
LABEL = "WINTAGE"
_FIRST = 16  # sectors in front of the volume descriptors
_DESCRIPTORS = 3  # the volume for DOS, that of Joliet, the end
_FORBIDDEN = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_NOT_IN_DOS = re.compile(r"[^A-Z0-9_]")
_SELF, _PARENT = b"\0", b"\1"
_FOLDER = 0x02
_UCS_2 = b"%/E"  # which letters Joliet has


class DiscError(ValueError):
    """These files cannot be put on a CD."""


@dataclass
class _Node:
    """A file or a folder on its way to the CD."""

    name: str
    source: Path | None  # None: the root
    size: int = 0
    changed: float = 0.0
    is_folder: bool = False
    inside: list[_Node] = field(default_factory=list)
    short: str = ""  # its name for DOS
    sector: int = 0  # of a file

    def files(self) -> Iterator[_Node]:
        """Yield the files in this folder and below."""
        for each in self.inside:
            if each.is_folder:
                yield from each.files()
            else:
                yield each


@dataclass
class _Tree:
    """The folders with one of the two kinds of names, and their places on the CD."""

    is_joliet: bool
    root: _Node
    folders: list[_Node] = field(init=False)  # those nearer to the root first
    places: dict[int, tuple[int, int]] = field(default_factory=dict)  # id -> sector, size
    table_size: int = 0
    tables: tuple[int, int] = (0, 0)  # the sectors of the path table, in both orders of bytes

    def __post_init__(self) -> None:
        """Put the folders in the order of the path table."""
        self.folders = row = [self.root]
        while row:
            row = [each for folder in row for each in self.sorted(folder) if each.is_folder]
            self.folders = self.folders + row

    def name(self, node: _Node) -> bytes:
        """Return a name as it stands on the CD."""
        name = node.name if self.is_joliet else node.short
        if not node.is_folder:
            name += ";1"
        return name.encode("utf-16-be" if self.is_joliet else "ascii")

    def sorted(self, folder: _Node) -> list[_Node]:
        """Return what is in a folder in the order the standard wants: "A.TXT" before "A1.TXT"."""
        return sorted(
            folder.inside,
            key=lambda each: [
                part.encode("utf-16-be")
                for part in (each.name if self.is_joliet else each.short.rstrip(".")).split(".")
            ],
        )

    def lay(self, first: int) -> int:
        """Give each folder its place; return the sector after the last one."""
        self.table_size = sum(len(entry) for entry in self._table("<"))
        sectors = _sectors(self.table_size)
        self.tables = first, first + sectors
        first += 2 * sectors
        for folder in self.folders:
            size = len(self.records(folder, None))
            self.places[id(folder)] = first, size
            first += _sectors(size)
        return first

    def records(self, folder: _Node, parent: _Node | None) -> bytes:
        """Return a folder as it is written: a record for each thing in it."""
        above = self.places.get(id(parent or folder), (0, 0))
        records = [
            _record(_SELF, self.places.get(id(folder), (0, 0)), folder),
            _record(_PARENT, above, parent or folder),
        ]
        for node in self.sorted(folder):
            place = (
                self.places.get(id(node), (0, 0)) if node.is_folder else (node.sector, node.size)
            )
            records.append(_record(self.name(node), place, node))
        data = bytearray()
        for record in records:  # none may cross a sector
            if len(data) % SECTOR + len(record) > SECTOR:
                data += bytes(-len(data) % SECTOR)
            data += record
        return bytes(data + bytes(-len(data) % SECTOR))

    def _table(self, order: str) -> Iterator[bytes]:
        numbers = {id(folder): number for number, folder in enumerate(self.folders, 1)}
        parents = {id(each): folder for folder in self.folders for each in folder.inside}
        for folder in self.folders:
            parent = parents.get(id(folder), folder)
            name = _SELF if folder.source is None else self.name(folder)
            sector = self.places.get(id(folder), (0, 0))[0]
            entry = struct.pack(f"{order}BBIH", len(name), 0, sector, numbers[id(parent)])
            yield entry + name + bytes(len(name) % 2)

    def written(self) -> Iterator[tuple[int, bytes]]:
        """Yield the path tables and the folders, each with its sector."""
        for sector, order in zip(self.tables, "<>", strict=True):
            yield sector, b"".join(self._table(order))
        parents = {id(each): folder for folder in self.folders for each in folder.inside}
        for folder in self.folders:
            yield self.places[id(folder)][0], self.records(folder, parents.get(id(folder)))

    def volume(self, sectors: int) -> bytes:
        """Return the descriptor of the volume that has these names."""
        blank = " ".encode("utf-16-be") if self.is_joliet else b" "
        label = LABEL.encode("utf-16-be") if self.is_joliet else LABEL.encode()

        def words(size: int, text: bytes = b"") -> bytes:
            return (text + blank * size)[:size]

        at = time.localtime()
        now = time.strftime("%Y%m%d%H%M%S00", at).encode() + struct.pack("b", at.tm_gmtoff // 900)
        never = b"0" * 16 + b"\0"
        data = bytes([2 if self.is_joliet else 1]) + MAGIC + b"\1\0" + words(32) + words(32, label)
        data += bytes(8) + _both(sectors) + (_UCS_2 if self.is_joliet else b"").ljust(32, b"\0")
        data += _both_short(1) + _both_short(1) + _both_short(SECTOR) + _both(self.table_size)
        data += struct.pack("<II", self.tables[0], 0) + struct.pack(">II", self.tables[1], 0)
        data += _record(_SELF, self.places[id(self.root)], self.root)
        data += words(4 * 128) + words(37) * 3 + now + now + never + never + b"\1"
        return data.ljust(SECTOR, b"\0")


def _sectors(size: int) -> int:
    return -(-size // SECTOR)


def _both(number: int) -> bytes:
    return struct.pack("<I", number) + struct.pack(">I", number)


def _both_short(number: int) -> bytes:
    return struct.pack("<H", number) + struct.pack(">H", number)


def _record(name: bytes, place: tuple[int, int], node: _Node) -> bytes:
    at = time.localtime(node.changed)
    quarters = at.tm_gmtoff // 900
    year = min(max(at.tm_year - 1900, 0), 255)
    when = struct.pack("6Bb", year, *at[1:5], min(at.tm_sec, 59), quarters)
    body = b"\0" + _both(place[0]) + _both(place[1]) + when
    body += bytes([_FOLDER if node.is_folder else 0, 0, 0]) + _both_short(1)
    body += bytes([len(name)]) + name + bytes(1 - len(name) % 2)
    return bytes([len(body) + 1]) + body


def _node(path: Path, name: str) -> _Node:
    """Look at a file, or at a folder with all that is in it."""
    try:
        letters = len(name.encode("utf-16-be")) // 2
    except UnicodeEncodeError as error:
        raise DiscError(f"a name that is no text in UTF-8: {str(path)!r}") from error
    if _FORBIDDEN.search(name) or name.endswith((".", " ")) or letters > LONGEST_NAME:
        raise DiscError(
            f"Windows takes no such name (or it is over {LONGEST_NAME} letters): {path}"
        )
    is_folder = path.is_dir()
    if not is_folder and not path.is_file():
        there = path.is_symlink() or path.exists()
        what = (
            "neither a file nor a folder, or a broken link" if there else "no such file or folder"
        )
        raise DiscError(f"{what}: {path}")
    state = path.stat()
    if is_folder:
        inside = []
        for each in sorted(path.iterdir()):
            if each.is_symlink() and each.is_dir():
                raise DiscError(f"a link to a folder: {each}")  # it might lead back up here
            inside.append(_node(each, each.name))
        return _named(_Node(name, path, 0, state.st_mtime, is_folder=True, inside=inside))
    if state.st_size > LARGEST_FILE:
        raise DiscError(f"over 2 GB: {path}")
    return _Node(name, path, state.st_size, state.st_mtime)


def _named(folder: _Node) -> _Node:
    """Give each thing in a folder a name for DOS that no other one has."""
    seen: set[str] = set()
    for node in folder.inside:
        if node.name.casefold() in seen:
            raise DiscError(f"two things of the name {node.name} in one folder")
        seen.add(node.name.casefold())
    taken: set[str] = set()  # with no dot at the end: a file and a folder are alike for DOS
    numbers: dict[str, int] = {}
    # Those that are short already keep their names.
    for node in sorted(
        folder.inside, key=lambda each: _short(each).rstrip(".") != each.name.upper()
    ):
        first = node.short = _short(node)
        while node.short.rstrip(".") in taken:
            numbers[first] = numbers.get(first, 0) + 1
            node.short = _short(node, f"_{numbers[first]}")
        taken.add(node.short.rstrip("."))
    return folder


def _short(node: _Node, tail: str = "") -> str:
    name, dot, kind = node.name.upper().rpartition(".")
    if not dot or node.is_folder:
        name, kind = node.name.upper(), ""
    name, kind = _NOT_IN_DOS.sub("_", name), _NOT_IN_DOS.sub("_", kind)[:3]
    name = (name or "_")[: 8 - len(tail)] + tail
    return name if node.is_folder else f"{name}.{kind}"


def name_of(source: Path) -> str:
    """Return the name a file or a folder gets on the CD; ``.`` and ``..`` have one too."""
    return source.name if source.name not in ("", "..") else source.resolve().name


def _root_of(sources: Sequence[Path]) -> _Node:
    root = _Node("", None, 0, time.time(), is_folder=True)
    root.inside = [_node(path, name_of(path)) for path in sources]
    return _named(root)


def check_sources(sources: Sequence[Path]) -> None:
    """Refuse what no CD can be made of; as ``make_disc`` does, but without making one."""
    _root_of(sources)


def make_disc(sources: Sequence[Path], out: Path) -> int:
    """Write a CD image with these files and folders in its root; return its size in bytes."""
    root = _root_of(sources)
    trees = [_Tree(is_joliet, root) for is_joliet in (False, True)]
    if len(trees[0].folders) > MOST_FOLDERS:
        raise DiscError(f"over {MOST_FOLDERS} folders")
    end = _FIRST + _DESCRIPTORS
    for tree in trees:
        end = tree.lay(end)
    files = [node for node in root.files() if node.size]  # an empty one has no place
    for node in files:
        node.sector = end
        end += _sectors(node.size)
    with out.open("wb") as file:
        file.seek(_FIRST * SECTOR)
        file.writelines(tree.volume(end) for tree in trees)
        file.write((b"\xff" + MAGIC + b"\1").ljust(SECTOR, b"\0"))
        for tree in trees:
            for sector, data in tree.written():
                file.seek(sector * SECTOR)
                file.write(data)
        for node in files:
            _copy(node, file)
        file.truncate(end * SECTOR)
    return end * SECTOR


def _copy(node: _Node, disc: BinaryIO) -> None:
    disc.seek(node.sector * SECTOR)
    if node.source is None:
        return
    with node.source.open("rb") as file:
        shutil.copyfileobj(file, disc, 1 << 20)
        changed = os.fstat(file.fileno()).st_size != node.size
    if changed or disc.tell() != node.sector * SECTOR + node.size:
        raise DiscError(f"it changes while it is copied: {node.source}")
