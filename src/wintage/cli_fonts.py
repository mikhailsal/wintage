"""``wintage fonts``: what a machine's graphics screens are read with, from its disk or by hand."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from wintage.carried import here
from wintage.cells import text_mode
from wintage.cli_wait import region
from wintage.facelook import is_read_already, look, read_with, winner
from wintage.faces import (
    SIZES,
    Face,
    FontFileError,
    add_font,
    changing,
    check_font_file,
    draw_faces,
    drop_unreadable,
    fonts_in,
    fonts_named,
    keep,
    kept_in,
    letters_for,
    load_faces,
    usual_in,
)
from wintage.fontfiles import fetch_fonts
from wintage.fonts import load_fonts
from wintage.qemu import LaunchError
from wintage.sfnt import FontError
from wintage.targets import UsageError, resolve, running
from wintage.textplace import place_of

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from wintage.facelook import Looked
    from wintage.machine import Machine
    from wintage.qemu import MachinePaths
    from wintage.textplace import TextPlace
    from wintage.workspace import Workspace

ADVICE = """\
Give a place with text in one font and one size, a dozen letters or more, not underlined, and
nothing over it.
If you know which of two faces it is: --face NAME --size PIXELS.
Letters with smoothed edges fit no font, nor do pictures of letters that a program draws itself. For
a font that the program brings: --add FILE.ttf, then --look again."""


class Taken(NamedTuple):
    """What a machine's screens are read with now, and what was left out."""

    fonts: list[str]
    faces: list[str]
    wrong: list[str]
    truetype: int  # fonts that are there, whether any face of them is kept or not


def take_fonts(machine: Machine, paths: MachinePaths) -> Taken:
    """Copy the fonts from a machine's disk, and draw the letters of the faces that are kept."""
    with changing(paths.faces):
        fetched = fetch_fonts(machine, paths)
        fonts, wrong = fonts_in(paths.faces)
        there = [face for face in kept_in(paths.faces) if face.file.exists()]
        faces = list(dict.fromkeys([*usual_in(fonts), *there]))
        _told, bad = _draw_and_keep(faces, machine)
        names, dropped = drop_unreadable(paths.faces)
    told = [names[face] for face in dict.fromkeys([*faces, *names]) if face in names]
    return Taken(fetched.fonts, told, fetched.wrong + wrong + bad + dropped, len(fonts))


def say_left_out(wrong: Iterable[str]) -> None:
    """Tell of fonts that are not read with, and why."""
    for line in wrong:
        print(f"wintage: left out: {line}", file=sys.stderr)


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
        machine, paths, _run = resolve(workspace, args.machine)
        with changing(paths.faces):
            return _look(workspace, args, machine, paths)
    name, is_run, _run = args.machine.partition("@")
    if is_run:
        raise UsageError(f"a run reads with its machine's fonts: wintage fonts {name}")
    machine, paths, _none = resolve(workspace, name)
    if args.add is not None or args.face is not None:
        with changing(paths.faces):
            return (_face if args.add is None else _add)(machine, paths, args)
    taken = take_fonts(machine, paths)
    print(f"{paths.fonts}: {', '.join(taken.fonts)}")
    none = "no TrueType fonts"
    if taken.truetype:
        none = f"of {taken.truetype} TrueType fonts no usual one; --look or --face adds others"
    print(f"{paths.faces}: {', '.join(taken.faces) or none}")
    say_left_out(taken.wrong)
    return 0


def _add(machine: Machine, paths: MachinePaths, args: argparse.Namespace) -> int:
    source = here(args.add)
    try:
        check_font_file(source, args.add.name)
    except FontFileError as error:
        raise UsageError(str(error)) from error
    chars = letters_for(machine.windows_codepage)
    try:
        file, told = add_font(paths.faces, source, args.add.name, chars)
    except (FontError, FontFileError) as error:
        raise LaunchError(f"{args.add}: {error}") from error
    print(f"{file}: added")
    if told:
        print(f"{', '.join(told)}: {_kept(paths)}")
    if args.size:
        return _keep_sizes(machine, paths, file, args.size)
    if not told:
        print("its letters are drawn at the size that --look finds, or that --size says")
    return 0


def _face(machine: Machine, paths: MachinePaths, args: argparse.Namespace) -> int:
    fonts = _fonts(machine, paths)
    files = fonts_named(fonts, args.face)
    if not files:
        names = ", ".join(sorted(set(fonts.values())))
        raise LaunchError(f"no font {args.face!r}: there are {names}")
    if len(files) > 1:
        names = " or ".join(f"--face {file.name}" for file in files)
        raise LaunchError(f"{len(files)} fonts are called {args.face!r}: {names}?")
    return _keep_sizes(machine, paths, files[0], args.size)


def _fonts(machine: Machine, paths: MachinePaths) -> Mapping[Path, str]:
    fonts, wrong = fonts_in(paths.faces)
    say_left_out(wrong)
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


def _look(
    workspace: Workspace, args: argparse.Namespace, machine: Machine, paths: MachinePaths
) -> int:
    """Find the face that a text on the screen is written in, and keep it."""
    fonts = _fonts(machine, paths)
    with running(workspace, args.machine) as vm:
        frame = vm.frame()
        if text_mode(vm, frame):
            raise LaunchError("a text mode: that is read without fonts")
    place = place_of(frame, args.look)
    known = read_with([*load_fonts(paths.fonts, machine.codepage), *load_faces(paths.faces)], place)
    if is_read_already(known, place):
        print(f"no other face is needed, this is read there already:\n{known.text}")
        return 0
    found, tried = look(place, fonts, letters_for(machine.windows_codepage))
    best = winner(found, place)
    if best is None:
        print(f"wintage: {_refusal(found, place, tried)}\n{ADVICE}", file=sys.stderr)
        return 1
    keep(best.face, best.font)
    print(f"{best.name}: {_kept(paths)}. It reads there:\n{best.read.text}")
    return 0


def _refusal(found: Sequence[Looked], place: TextPlace, tried: int) -> str:
    if not found:
        return f"none of {tried} faces reads anything there; nothing is kept"
    near = "; ".join(
        f"{one.name} reads {' / '.join(one.read.text.splitlines())!r}, "
        f"{one.read.share(place):.0%} of what is written there"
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
