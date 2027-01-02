"""``wintage fonts``: what a machine's graphics screens are read with, from its disk or by hand."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from wintage.carried import here
from wintage.cells import text_mode
from wintage.cli_wait import region
from wintage.facelook import look, read_with, winner
from wintage.faces import (
    FONT_SUFFIX,
    SIZES,
    Face,
    OtherFontError,
    add_font,
    draw_faces,
    font_named,
    fonts_in,
    keep,
    kept_in,
    letters_for,
    load_faces,
    usual_in,
)
from wintage.fontfiles import fetch_fonts
from wintage.fonts import load_fonts
from wintage.image import crop
from wintage.qemu import LaunchError
from wintage.sfnt import FontError
from wintage.targets import UsageError, resolve, running

if TYPE_CHECKING:
    from collections.abc import Sequence

    from wintage.facelook import Looked
    from wintage.image import Region
    from wintage.machine import Machine
    from wintage.qemu import MachinePaths
    from wintage.workspace import Workspace

ADVICE = """\
Give a place with plain text in one font and one size, a dozen letters or more, and nothing over it.
Letters with smoothed edges fit no font, nor do pictures of letters that a program draws itself. For
a font that the program brings: --add FILE.ttf, then --look again."""


class Taken(NamedTuple):
    """What a machine's screens are read with now, and what was left out."""

    fonts: list[str]
    faces: list[str]
    wrong: list[str]


def take_fonts(machine: Machine, paths: MachinePaths) -> Taken:
    """Copy the fonts from a machine's disk, and draw the letters of the faces that are kept."""
    asked = kept_in(paths.faces)  # before the letters of a font that has changed are dropped
    fetched = fetch_fonts(machine, paths)
    fonts, wrong = fonts_in(paths.faces)
    there = [face for face in asked if face.file.exists()]
    faces = list(dict.fromkeys([*usual_in(fonts), *there]))
    told, bad = _draw_and_keep(faces, machine)
    return Taken(fetched.fonts, told, fetched.wrong + wrong + bad)


def _draw_and_keep(faces: Sequence[Face], machine: Machine) -> tuple[list[str], list[str]]:
    """Return the names of the faces that are kept, and what is wrong with the others."""
    told, wrong = [], []
    drawn = draw_faces(faces, letters_for(machine.windows_codepage))
    for face, font in zip(faces, drawn, strict=True):
        if isinstance(font, FontError):
            wrong.append(f"{face.file.name} at {face.size} pixels: {font}")
        else:
            keep(face, font)
            told.append(f"{font.name} {face.size}")
    return told, wrong


def cmd_fonts(workspace: Workspace, args: argparse.Namespace) -> int:
    """Copy the screen fonts from a machine's disk, or add one face to them."""
    if args.size and args.look is not None:
        raise UsageError("--look finds the size itself")
    if args.face is not None and not args.size:
        raise UsageError("--face wants a size in pixels too: --size 13")
    if args.size and args.face is None and args.add is None:
        raise UsageError("--size belongs to --face or --add")
    if args.look is not None:
        return _look(workspace, args.machine, args.look)
    name, is_run, _run = args.machine.partition("@")
    if is_run:
        raise UsageError(f"a run reads with its machine's fonts: wintage fonts {name}")
    machine, paths, _none = resolve(workspace, name)
    if args.add is not None:
        return _add(machine, paths, args)
    if args.face is not None:
        return _face(machine, paths, args.face, args.size)
    taken = take_fonts(machine, paths)
    print(f"{paths.fonts}: {', '.join(taken.fonts)}")
    print(f"{paths.faces}: {', '.join(taken.faces) or 'no TrueType fonts'}")
    for line in taken.wrong:
        print(f"wintage: left out: {line}", file=sys.stderr)
    return 0


def _add(machine: Machine, paths: MachinePaths, args: argparse.Namespace) -> int:
    if args.add.suffix.lower() != FONT_SUFFIX:
        raise UsageError(f"{args.add}: a TrueType font ends in {FONT_SUFFIX}")
    asked = kept_in(paths.faces)
    try:
        file = add_font(paths.faces, here(args.add), args.add.name)
    except (FontError, OtherFontError) as error:
        raise LaunchError(f"{args.add}: {error}") from error
    print(f"{file}: added")
    sizes = [face.size for face in asked if face.file == file and not face.letters.exists()]
    if sizes or args.size:
        return _keep_sizes(machine, paths, file, [*sizes, *(args.size or ())])
    print("its letters are drawn at the size that --look finds, or that --size says")
    return 0


def _face(machine: Machine, paths: MachinePaths, name: str, sizes: Sequence[int]) -> int:
    fonts = _fonts(machine, paths)
    file = font_named(fonts, name)
    if file is None:
        raise LaunchError(f"no font {name!r}: there are {', '.join(sorted(fonts))}")
    return _keep_sizes(machine, paths, file, sizes)


def _fonts(machine: Machine, paths: MachinePaths) -> dict[str, Path]:
    fonts, wrong = fonts_in(paths.faces)
    for line in wrong:
        print(f"wintage: left out: {line}", file=sys.stderr)
    if not fonts:
        raise LaunchError(
            f"no TrueType fonts yet: `wintage fonts {machine.name}` takes them from the disk "
            "while the machine is off, --add takes one from a file"
        )
    return fonts


def _keep_sizes(machine: Machine, paths: MachinePaths, file: Path, sizes: Sequence[int]) -> int:
    faces = [Face(file, size) for size in dict.fromkeys(sizes)]
    told, wrong = _draw_and_keep(faces, machine)
    if told:
        print(f"{', '.join(told)}: {_kept(paths)}")
    for line in wrong:
        print(f"wintage: {line}", file=sys.stderr)
    return 1 if wrong else 0


def _kept(paths: MachinePaths) -> str:
    return f"kept, one of {len(kept_in(paths.faces))} faces that are looked for now"


def _look(workspace: Workspace, target: str, place: Region) -> int:
    """Find the face that a text on the screen is written in, and keep it."""
    machine, paths, _run = resolve(workspace, target)
    fonts = _fonts(machine, paths)
    with running(workspace, target) as vm:
        frame = vm.frame()
        if text_mode(vm, frame):
            raise LaunchError("a text mode: that is read without fonts")
    picture = crop(frame, place)
    known = [*load_fonts(paths.fonts, machine.codepage), *load_faces(paths.faces)]
    text, letters = read_with(known, picture)
    found, tried = look(picture, fonts, letters_for(machine.windows_codepage))
    if letters and letters >= max((one.letters for one in found), default=0):
        print(f"no other face is needed, this is read there already:\n{text}")
        return 0
    best = winner(found)
    if best is None:
        print(f"wintage: {_refusal(found, tried)}\n{ADVICE}", file=sys.stderr)
        return 1
    keep(best.face, best.font)
    print(f"{best.font.name} {best.face.size}: {_kept(paths)}. It reads there:\n{best.text}")
    return 0


def _refusal(found: Sequence[Looked], tried: int) -> str:
    if not found:
        return f"none of {tried} faces reads anything there; nothing is kept"
    near = "; ".join(
        f"{one.font.name} {one.face.size} reads {' / '.join(one.text.splitlines())!r}"
        for one in found[:2]
    )
    return f"no face is beyond doubt, and nothing is kept: {near}"


def _size(text: str) -> int:
    size = int(text)
    if size not in SIZES:
        raise argparse.ArgumentTypeError(f"{SIZES[0]} to {SIZES[-1]} pixels, not {text}")
    return size


def add_fonts_command(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add ``fonts``."""
    fonts = sub.add_parser("fonts", help="take the screen fonts from the disk, or add a face")
    fonts.add_argument("machine")
    one = fonts.add_mutually_exclusive_group()
    one.add_argument(
        "--look",
        type=region,
        metavar="X,Y,W,H",
        help="find the TrueType font of the text there on the screen, and read with it from now on",
    )
    one.add_argument("--face", metavar="NAME", help='read with this one too: "Arial Bold"')
    one.add_argument("--add", type=Path, metavar="FILE.ttf", help="a font that is not on the disk")
    fonts.add_argument(
        "--size", type=_size, action="append", help="pixels; may be given several times"
    )
    fonts.set_defaults(handler=cmd_fonts)
