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
import json
import os
import re
import tempfile
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from wintage.fonts import MAX_SIZE, Font, Glyph
from wintage.sfnt import FontError, TrueTypeFile
from wintage.truetype import draw

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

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
FORMAT = 1
MAX_FILE = 32 * 1024 * 1024  # bytes; the largest font of Windows 98 has less than one
SIZES = range(8, 97)  # pixels
FEW = 4  # faces: for these more processes are not worth their start
# The code page of DOS -> that of Windows in the same language.
WINDOWS_PAGES = {
    "cp437": "cp1252",
    "cp737": "cp1253",
    "cp775": "cp1257",
    "cp850": "cp1252",
    "cp852": "cp1250",
    "cp855": "cp1251",
    "cp857": "cp1254",
    "cp858": "cp1252",
    "cp862": "cp1255",
    "cp864": "cp1256",
    "cp866": "cp1251",
    "cp869": "cp1253",
}
_NAME = re.compile(r"(.+)-(\d{1,3})")


class OtherFontError(ValueError):
    """Another font has a file of this name already."""


class Face(NamedTuple):
    """A font file and a size in pixels."""

    file: Path
    size: int

    @property
    def letters(self) -> Path:
        """Where its letters are kept."""
        return self.file.with_name(f"{self.file.stem}-{self.size}{SUFFIX}")


def letters_for(codepage: str) -> str:
    """Return the characters that Windows writes with in the language of a DOS code page."""
    codec = WINDOWS_PAGES.get(codepage.lower().replace("-", ""), "cp1252")
    chars = (bytes([code]).decode(codec, errors="ignore") for code in range(0x20, 0x100))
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


def fonts_in(folder: Path) -> tuple[dict[str, Path], list[str]]:
    """Return the fonts of a folder by their names, and what is wrong with the other ones."""
    fonts: dict[str, Path] = {}
    wrong = []
    for file in sorted(folder.glob(f"*{FONT_SUFFIX}")):
        try:
            fonts.setdefault(read_font(file).name, file)
        except (FontError, OSError) as error:
            wrong.append(f"{file.name}: {error}")
    return fonts, wrong


def font_named(fonts: dict[str, Path], name: str) -> Path | None:
    """Find a font by its name, or by that of its file, in letters of any case."""
    wanted = name.casefold()
    for known, file in fonts.items():
        if wanted in (known.casefold(), file.stem.casefold(), file.name.casefold()):
            return file
    return None


def add_font(folder: Path, source: Path, name: str) -> Path:
    """Copy a font file into the folder under a name; the letters drawn of an older one go.

    Two fonts may have files of one name: a game's own and one of Windows. The first one stays.
    """
    target = folder / name.lower()
    data = _data_of(source)
    title = TrueTypeFile(data).name
    there = _data_of(target) if target.exists() else None
    if there == data:
        return target
    if there is not None:
        with contextlib.suppress(FontError):  # a broken one may be replaced by any
            old = TrueTypeFile(there).name
            if old != title:
                raise OtherFontError(f"{target.name} is there already and is another font, {old}")
    folder.mkdir(parents=True, exist_ok=True)
    for face in kept_in(folder):
        if face.file == target:
            face.letters.unlink()
    _write(target, data)
    return target


def kept_in(folder: Path) -> list[Face]:
    """Return the faces whose letters are in a folder."""
    names = (_NAME.fullmatch(file.stem) for file in sorted(folder.glob(f"*{SUFFIX}")))
    return [Face(folder / f"{name[1]}{FONT_SUFFIX}", int(name[2])) for name in names if name]


def usual_in(fonts: dict[str, Path]) -> list[Face]:
    """Return the faces that are kept without being asked for."""
    return [Face(fonts[name], size) for name, size in USUAL if name in fonts]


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
    glyphs = [[glyph.chars, glyph.before, glyph.columns, glyph.after] for glyph in font.glyphs]
    kept = {"format": FORMAT, "name": font.name, "height": font.height, "ascent": font.ascent}
    text = json.dumps({**kept, "glyphs": glyphs}, separators=(",", ":"))
    _write(face.letters, text.encode("ascii"))


def _write(file: Path, data: bytes) -> None:
    """Write a file whole or not at all: another program may read a screen meanwhile."""
    handle, name = tempfile.mkstemp(dir=file.parent, prefix=f".{file.stem}-")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        Path(name).replace(file)
    except BaseException:
        Path(name).unlink()
        raise


def load_faces(folder: Path) -> list[Font]:
    """Read the letters of all faces that are kept in a folder."""
    fonts: dict[tuple[Glyph, ...], Font] = {}
    for file in sorted(folder.glob(f"*{SUFFIX}")):
        try:
            font = _parse(json.loads(file.read_text(encoding="utf-8")))
        except (ValueError, TypeError, KeyError, RecursionError) as error:
            raise ValueError(
                f"{file}: no letters that this version can read ({error}): delete it, "
                "or run `wintage fonts` again"
            ) from error
        fonts.setdefault(font.glyphs, font)
    return list(fonts.values())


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
