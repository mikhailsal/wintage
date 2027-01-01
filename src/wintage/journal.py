"""The journal of a throwaway run: what was clicked, typed, pressed and waited for, and the screens.

``wintage draft`` makes a recipe of it. It lies in the run's folder and is deleted with the run.
It holds everything typed, passwords too, so the folder is closed to other users. A base
machine has no journal, and what a Python program does with a Vm is not written down.

One line of ``steps.jsonl`` is one step, its fields named as in a recipe. A screen is kept as its
text in a text mode, else as a picture: reading one takes a second, so that is left to the draft.
The text of a web page, the title of the active window and the places of the windows are kept beside
its picture, and the highlighted lines beside a text: nobody could tell them later.
"""

from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from wintage.carried import absolute
from wintage.front import Front, Layer
from wintage.highlight import in_text
from wintage.image import Region
from wintage.pagelink import look_at_page
from wintage.png import RgbImage, decode_png, encode_png
from wintage.pointer import NOT_CLICKED, NotClickedError
from wintage.qmp import QmpError
from wintage.screentext import ScreenText
from wintage.textscreen import TextScreen
from wintage.typist import NOT_TYPED, NotTypedError
from wintage.waiting import FailureSeenError, UnwatchedError, WaitSpec, WaitTimeoutError

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from wintage.acting import Outcome, Step
    from wintage.clicking import Click
    from wintage.qemu import MachinePaths
    from wintage.vm import Vm
    from wintage.waiting import AnyScreen

    Fields = dict[str, object]
    PageLines = tuple[tuple[str, str], ...]
    Layers = tuple[tuple[str, str | None, bool], ...]

FOLDER = "journal"
STEPS = "steps.jsonl"
_LOG = logging.getLogger(__name__)
DEFAULT_TIMEOUT = WaitSpec(change=True).timeout


@dataclass(frozen=True)
class Shown:
    """A screen: its text in a text mode, else the name of its picture."""

    text: str | None = None
    picture: str | None = None
    page: PageLines = ()  # the lines of a web page on the picture: the place, the text
    window: str | None = None  # the title of the active one, "" if there is none; None: not known
    layers: Layers = ()  # the windows, the topmost first: the place, its inside, is it active
    highlighted: tuple[str, ...] = ()  # the chosen lines of a text mode

    def front(self) -> Front | None:
        """Return where the windows on the picture were, if that was known."""
        layers = (
            Layer(Region.parse(place), Region.parse(inside) if inside else None, active)
            for place, inside, active in self.layers
        )
        return Front(None, None, tuple(layers)) if self.layers else None


@dataclass(frozen=True)
class Entry:
    """One step as it went."""

    did: Mapping[str, object]  # the fields of a recipe's step; or "play" and "params"
    ok: bool
    message: str
    before: Shown | None
    after: Shown | None


@dataclass(frozen=True)
class _Seen:
    """A screen on its way into the journal."""

    screen: str | RgbImage
    page: PageLines = ()
    front: Front | None = None
    highlighted: tuple[str, ...] = ()


@dataclass
class Result:
    """How the step that is being recorded ended; whoever does it fills this in."""

    ok: bool = False
    message: str = "interrupted"
    frame: RgbImage | None = None  # the last screen, if it was taken anyway
    screen: AnyScreen | None = None  # and its text, if it was read

    def take(self, outcome: Outcome, message: str = "") -> None:
        """Take over how a step ended, or a recipe with its own last words."""
        self.ok, self.message = outcome.ok, message or outcome.message
        self.frame, self.screen = outcome.frame, outcome.screen


def step_fields(step: Step) -> Fields:
    """Return a step as a recipe has it, without the fields that say nothing new."""
    fields: Fields = {}
    if step.click:
        fields = _click_fields(step.click)
    if step.wheel:
        fields["wheel"] = step.wheel
    if step.text:
        fields["type"] = step.text
    if step.keys:
        fields["keys"] = list(step.keys)
    if step.turn is not None:
        fields["turn"] = list(step.turn.moves)
        fields |= {"go_on": True} if step.turn.go_on else {}
    if step.hold_seconds:
        fields["hold_seconds"] = step.hold_seconds
    spec = step.wait
    if spec is None:
        return fields
    said: Fields = {
        "until_text": spec.text,
        "until_window": spec.window,
        "until_highlighted": spec.highlighted,
        "until_image": absolute(spec.image_file) if spec.image_file else None,
        "until_change": spec.change or None,
        "stable": spec.stable or None,
        "region": str(spec.region) if spec.region else None,
        "fail_text": spec.fail_text,
        "timeout": spec.timeout if spec.timeout != DEFAULT_TIMEOUT else None,
    }
    return {**fields, **{name: value for name, value in said.items() if value is not None}}


def _click_fields(click: Click) -> Fields:
    fields: Fields = {"click": click.text}
    if click.at is not None:
        fields = {"click_at": f"{click.at[0]},{click.at[1]}"}
    if click.drop is not None and click.drop.text is not None:
        fields["drop"] = click.drop.text
    elif click.drop is not None:
        fields["drop_at"] = click.drop.written
    if click.button != "left":
        fields["button"] = click.button
    if click.hold:
        fields["hold"] = "-".join(click.hold)
    return {**fields, "double": True} if click.double else fields


@contextmanager
def recording(vm: Vm, did: Fields) -> Iterator[Result]:
    """Write down what is done inside, also when it fails or is given up half-way."""
    result = Result()
    if vm.paths.base is None:  # not a throwaway run
        yield result
        return
    try:  # open, so that no other folder can take its place unnoticed
        run = os.open(vm.paths.folder, os.O_RDONLY | os.O_DIRECTORY)
    except FileNotFoundError:
        run = None
    before = _look(vm)
    lost = vm.qmp.silent  # then nothing can be done here: a draft must not repeat it
    alive = True
    try:
        yield result
        alive = result.ok or result.frame is not None
    except (WaitTimeoutError, FailureSeenError, UnwatchedError) as error:
        result.message, result.frame = error.reason, error.frame
        if isinstance(error, FailureSeenError):
            result.screen = error.screen
        raise
    except (NotClickedError, NotTypedError) as error:
        begins = NOT_CLICKED if isinstance(error, NotClickedError) else NOT_TYPED
        result.message = f"{begins}: {error}"
        raise
    except BaseException as error:
        alive = False  # or its answer to another question may be on its way
        if isinstance(error, Exception):
            result.message = str(error).partition("\n")[0] or result.message
        raise
    finally:
        after = _look(vm, result.frame, result.screen) if alive else None
        if run is not None:
            try:
                if not lost and _still_there(vm.paths, run):
                    _write(vm.paths, did, result, (before, after))
            finally:
                os.close(run)


def note(paths: MachinePaths, did: Fields) -> None:
    """Write down what was done with a run while there was no screen to look at."""
    _write(paths, did, Result(ok=True, message="done"), (None, None))


def _still_there(paths: MachinePaths, run: int) -> bool:
    """Tell whether it is the same run: it may be deleted, and another one have its name."""
    try:
        return os.path.samestat(paths.folder.stat(), os.fstat(run))
    except FileNotFoundError:
        return False


def _look(vm: Vm, frame: RgbImage | None = None, screen: AnyScreen | None = None) -> _Seen | None:
    """Return the text of a text mode, else the picture; None if there is none to have."""
    try:
        frame = frame or vm.frame()
        screen = screen or vm.text_screen()
    except (QmpError, OSError, ValueError):  # the last: a picture cut off by a full disk
        return None if frame is None else _Seen(frame)
    if isinstance(screen, TextScreen) and screen.state.draws(frame.width, frame.height):
        return _Seen(screen.text(), highlighted=tuple(line.text for line in in_text(screen)))
    if not isinstance(screen, ScreenText):  # else it was read with the page in it
        screen = ScreenText(())
        with suppress(QmpError, OSError, ValueError):
            screen = look_at_page(vm, frame).on(screen)
    lines = (line for line in screen.lines if line.on_page)
    page = ((str(line.region), line.text) for line in lines if line.region.width > 0)
    return _Seen(frame, tuple(page), _front(vm, frame))


def _front(vm: Vm, frame: RgbImage) -> Front | None:
    """Return the active window and the others; None if they cannot be told at once."""
    try:
        return vm.front(frame, search=False)
    except (QmpError, OSError, ValueError):  # the last: no Windows 95 or 98
        return None


def _pictured(name: str, seen: _Seen) -> Shown:
    """Return what is kept of a picture."""
    if seen.front is None:
        return Shown(picture=name, page=seen.page)
    active = seen.front.active
    layers = (
        (str(layer.region), str(layer.inside) if layer.inside else None, layer.active)
        for layer in seen.front.layers
    )
    title = active.caption if active else ""
    return Shown(picture=name, page=seen.page, window=title, layers=tuple(layers))


def _write(
    paths: MachinePaths,
    did: Fields,
    result: Result,
    screens: tuple[_Seen | None, _Seen | None],
) -> None:
    """Add an entry. A failure is only told: the step itself is done."""
    folder = paths.folder / FOLDER
    try:
        folder.mkdir(exist_ok=True)
        number = _next_number(folder)
        shown: list[Shown | None] = []
        for seen in screens:
            if seen is None:
                shown.append(None)
            elif isinstance(seen.screen, RgbImage):
                name = f"{number:05}.png"
                number += 1
                (folder / name).write_bytes(encode_png(seen.screen))
                shown.append(_pictured(name, seen))
            else:
                shown.append(Shown(text=seen.screen, highlighted=seen.highlighted))
        entry = Entry(did, result.ok, result.message, *shown)
        # half of a character cannot be written as UTF-8; backslashed, it is JSON all the same
        line = json.dumps(asdict(entry), ensure_ascii=False).encode("utf-8", "backslashreplace")
        with (folder / STEPS).open("a+b") as file:
            if file.tell():
                file.seek(-1, os.SEEK_END)
                if file.read(1) != b"\n":  # the line before was cut off: leave it alone
                    line = b"\n" + line
            file.write(line + b"\n")
    except OSError as error:
        _LOG.warning("this step is not in the run's journal: %s", error)


def _next_number(folder: Path) -> int:
    """Return a number for a picture that no other had, not even one that was removed since."""
    taken = [int(file.stem) for file in folder.glob("*.png") if file.stem.isdecimal()]
    with suppress(FileNotFoundError):
        taken += _last_told((folder / STEPS).read_bytes().splitlines())
    return 1 + max(taken, default=-1)


def _last_told(lines: list[bytes]) -> list[int]:
    """Return the numbers of the pictures in the last step that has any: they only grow."""
    for line in reversed(lines):
        with suppress(ValueError):  # a step cut off when the disk was full
            data = json.loads(line.decode("utf-8"))
            names = [data[side].get("picture") for side in _SIDES if data[side]]
            if told := [int(name.partition(".")[0]) for name in names if name]:
                return told
    return []


def read_journal(paths: MachinePaths) -> list[Entry]:
    """Return the steps of a run, the first one first."""
    file = paths.folder / FOLDER / STEPS
    if not file.is_file():
        return []
    entries = []
    for line in file.read_bytes().splitlines():  # of bytes: a text has more kinds of line ends
        try:
            data = json.loads(line.decode("utf-8"))
        except ValueError:  # cut off when the disk was full
            _LOG.warning("a damaged step in %s is left out", file)
            continue
        before, after = (_shown(data[side]) for side in _SIDES)
        entries.append(Entry(data["did"], data["ok"], data["message"], before, after))
    return entries


_SIDES = ("before", "after")


def _shown(data: dict[str, Any] | None) -> Shown | None:
    if not data:
        return None
    page = tuple((place, text) for place, text in data.get("page", ()))
    layers = tuple((place, inside, active) for place, inside, active in data.get("layers", ()))
    chosen = tuple(data.get("highlighted", ()))
    return Shown(data.get("text"), data.get("picture"), page, data.get("window"), layers, chosen)


def picture(paths: MachinePaths, name: str) -> RgbImage:
    """Return a picture of the journal."""
    return decode_png((paths.folder / FOLDER / name).read_bytes())
