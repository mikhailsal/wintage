"""Faces of TrueType fonts that a machine's screen is read with: ``var/<machine>/faces/``.

A TrueType font holds outlines. Their letters are drawn once (:mod:`wintage.truetype`) for each
size that is looked for, and kept beside the font:

- ``arialbd.ttf``: the font, from the machine's own disk or given by hand;
- ``arialbd-13.letters``: its letters at 13 pixels. Reading a screen needs only files like this.

Each face takes time whenever a screen is read, so only :data:`USUAL` ones and those that somebody
asked for are kept. The fonts are Microsoft's or a game's: like the folder ``fonts`` beside this
one, they stay on this computer.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from typing import TYPE_CHECKING, NamedTuple

from wintage.fonts import MAX_SIZE, Font, Glyph
from wintage.sfnt import FontError, TrueTypeFile
from wintage.truetype import draw

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

# Chosen by what was seen on screens and by the time they take: all of them together 0.1 s more on
# a desktop, 0.5 s on one full of windows. Verdana has come with Internet Explorer, not before.
USUAL = (
    ("Arial", 13),  # web pages and dialogs of games: 10 and 12 points
    ("Arial", 16),
    ("Arial Bold", 13),
    ("Arial Bold", 16),
    ("Times New Roman", 16),  # what a web page is written in if it does not say
    ("Times New Roman Bold", 16),
    ("Courier New", 13),
    ("Lucida Console", 10),  # a DOS window
    ("Tahoma", 11),
    ("Verdana", 11),
)
SUFFIX = ".letters"
FONT_SUFFIX = ".ttf"
LOCK = "faces.lock"  # beside the folder
FORMAT = 1
MAX_FILE = 32 * 1024 * 1024  # bytes; the largest font of Windows 98 has less than one
SIZES = range(8, 97)  # pixels
FEW = 4  # faces: for these more processes are not worth their start
_NAME = re.compile(r"(.+)-(\d{1,3})")


class FontFileError(ValueError):
    """A file cannot be taken as a font: by its name or size, or another font has its name."""


class Face(NamedTuple):
    """A font file and a size in pixels."""

    file: Path
    size: int

    @property
    def letters(self) -> Path:
        """Where its letters are kept."""
        return self.file.with_name(f"{self.file.stem}-{self.size}{SUFFIX}")


def letters_for(codepage: str) -> str:
    """Return the characters that Windows writes with in a code page of its own."""
    chars = (bytes([code]).decode(codepage, errors="ignore") for code in range(0x20, 0x100))
    return "".join(char for char in chars if char.isprintable())


def read_font(file: Path) -> TrueTypeFile:
    """Read a font file; a FontError tells what is wrong with it."""
    return TrueTypeFile(_data_of(file))


def _data_of(file: Path) -> bytes:
    with file.open("rb") as stream:
        data = stream.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise FontError(f"larger than {MAX_FILE >> 20} MB")
    return data


def check_font_file(file: Path, name: str) -> None:
    """Refuse what no font to add can be, by its name and size: it may have a long way to go."""
    if not name.lower().endswith(FONT_SUFFIX):
        raise FontFileError(f"{name}: a TrueType font ends in {FONT_SUFFIX}")
    _check_name(name)
    if not file.is_file():
        raise FontFileError(f"{name} is not a file")
    if file.stat().st_size > MAX_FILE:
        raise FontFileError(f"{name} is larger than {MAX_FILE >> 20} MB")


def _check_name(name: str) -> None:
    """Refuse a name that is not to be seen whole: letters are called after their font."""
    if name.startswith(".") or not name.isprintable():
        raise FontFileError(f"{name!r}: no name for a font here, rename it")


def fonts_in(folder: Path) -> tuple[dict[Path, str], list[str]]:
    """Return the fonts of a folder with their names, and what is wrong with the other ones.

    Two files may have one name in them: a game has an "Arial" of its own.
    """
    fonts: dict[Path, str] = {}
    wrong = []
    for file in sorted(folder.glob(f"*{FONT_SUFFIX}")):
        try:
            fonts[file] = read_font(file).name
        except (FontError, OSError) as error:
            wrong.append(f"{file.name}: {error}")
    return fonts, wrong


def fonts_named(fonts: Mapping[Path, str], name: str) -> list[Path]:
    """Find the fonts of a name, in letters of any case; the whole name of a file means just it."""
    wanted = name.casefold()
    if files := [file for file in fonts if file.name.casefold() == wanted]:
        return files
    return [file for file in fonts if wanted in (fonts[file].casefold(), file.stem.casefold())]


@contextlib.contextmanager
def changing(folder: Path) -> Iterator[None]:
    """Let one command at a time change the fonts and letters of a machine, from look to write."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    with folder.with_name(LOCK).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def add_font(folder: Path, source: Path, name: str, chars: str) -> tuple[Path, list[str]]:
    """Copy a font file into the folder under a name; return that, and the faces drawn anew.

    Those are the faces of an older one that are kept. If the new one cannot be drawn so, the old
    one stays as it is: somebody chose those sizes, and only the letters tell of them. Two fonts
    may have files of one name: a game's own and one of Windows. The first one stays.
    """
    _check_name(name)
    target = folder / name.lower()
    data = _data_of(source)
    font = TrueTypeFile(data)
    there = _data_of(target) if target.exists() else None
    if there == data:
        return target, []
    if there is not None:
        with contextlib.suppress(FontError):  # a broken one may be replaced by any
            old = TrueTypeFile(there).name
            if old != font.name:
                raise FontFileError(f"{target.name} is there already and is another font, {old}")
    files, told = {}, []
    for face in kept_in(folder):
        if face.file == target:
            try:
                files[face.letters] = _letters(draw(font, face.size, chars))
            except FontError as error:
                message = f"at {face.size} pixels, which are kept of an older one: {error}"
                raise FontError(message) from error
            told.append(f"{font.name} {face.size}")
    folder.mkdir(parents=True, exist_ok=True)
    # The font comes last: if this ends half-way, the next time finds the old one and does it all.
    _write({**files, target: data})
    return target, told


def kept_in(folder: Path) -> list[Face]:
    """Return the faces whose letters are in a folder."""
    names = (_NAME.fullmatch(file.stem) for file in sorted(folder.glob(f"*{SUFFIX}")))
    return [Face(folder / f"{name[1]}{FONT_SUFFIX}", int(name[2])) for name in names if name]


def usual_in(fonts: Mapping[Path, str]) -> list[Face]:
    """Return the faces that are kept without being asked for."""
    return [Face(file, size) for name, size in USUAL for file in fonts if fonts[file] == name]


def draw_faces(faces: Sequence[Face], chars: str) -> list[Font | FontError]:
    """Draw these letters in each face, or say what is wrong with it."""
    jobs = [(face, chars) for face in faces]
    if len(jobs) <= FEW:
        return [_drawn(job) for job in jobs]
    # New processes and not copies of this one, which may have threads.
    workers = min(len(jobs), os.cpu_count() or 1)
    with ProcessPoolExecutor(workers, mp_context=get_context("spawn")) as pool:
        return list(pool.map(_drawn, jobs))


def _drawn(job: tuple[Face, str]) -> Font | FontError:
    face, chars = job
    try:
        return draw(read_font(face.file), face.size, chars)
    except FontError as error:
        return error
    except OSError as error:
        return FontError(str(error))


def keep(face: Face, font: Font) -> None:
    """Write the letters of a face to their file."""
    _write({face.letters: _letters(font)})


def _letters(font: Font) -> bytes:
    glyphs = [[glyph.chars, glyph.before, glyph.columns, glyph.after] for glyph in font.glyphs]
    kept = {"format": FORMAT, "name": font.name, "height": font.height, "ascent": font.ascent}
    return json.dumps({**kept, "glyphs": glyphs}, separators=(",", ":")).encode("ascii")


def _write(files: Mapping[Path, bytes]) -> None:
    """Write all of these files or none, each at once: another program may read a screen now."""
    new = {file: file.with_name(f".{file.name}.new") for file in files}
    try:
        for file, data in files.items():
            new[file].write_bytes(data)
        for file, written in new.items():
            written.replace(file)
    finally:
        for written in new.values():
            written.unlink(missing_ok=True)


def load_faces(folder: Path) -> list[Font]:
    """Read the letters of all faces that are kept in a folder."""
    fonts: dict[tuple[Glyph, ...], Font] = {}
    for face in kept_in(folder):
        font = _load(face)
        fonts.setdefault(font.glyphs, font)
    return list(fonts.values())


def drop_unreadable(folder: Path) -> tuple[dict[Face, str], list[str]]:
    """Delete letters that cannot be read: one such file stops every look at a screen.

    Return the names of the faces that are left, and what was deleted. To be called when all that
    can be drawn anew has been: letters of a font that is gone cannot.
    """
    names, dropped = {}, []
    for face in kept_in(folder):
        try:
            names[face] = f"{_load(face).name} {face.size}"
        except ValueError:
            face.letters.unlink()
            dropped.append(
                f"{face.letters.name}: deleted, this version cannot read it, nor draw it anew "
                f"from {face.file.name}"
            )
    return names, dropped


def _load(face: Face) -> Font:
    try:
        return _parse(json.loads(face.letters.read_text(encoding="utf-8")))
    except (ValueError, TypeError, KeyError, RecursionError) as error:
        raise ValueError(
            f"{face.letters}: no letters that this version can read ({error}): delete it, "
            "or run `wintage fonts` again"
        ) from error


def _parse(kept: dict[str, object]) -> Font:
    if kept["format"] != FORMAT:
        raise ValueError(f"format {kept['format']}, not {FORMAT}")
    name, height, ascent, rows = (kept[key] for key in ("name", "height", "ascent", "glyphs"))
    if not (isinstance(name, str) and isinstance(height, int) and isinstance(ascent, int)):
        raise TypeError("no name, height and ascent")
    if not (isinstance(rows, list) and 0 <= ascent <= height <= MAX_SIZE):
        raise ValueError(f"{height} pixels high, {ascent} of them above")
    glyphs = []
    for chars, *parts in rows:
        before, columns, after = (tuple(_columns(part, height)) for part in parts)
        if not (isinstance(chars, str) and chars and columns):
            raise ValueError("a letter with no character or no width")
        glyphs.append(Glyph(chars, columns, before, after))
    return Font(name, height, ascent, bold=False, glyphs=tuple(glyphs))


def _columns(part: Iterable[object], height: int) -> Iterable[int]:
    for column in part:
        if not isinstance(column, int) or not 0 <= column < 1 << height:
            raise ValueError(f"no column of {height} pixels: {column!r}")
        yield column
