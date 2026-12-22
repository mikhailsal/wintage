"""The journal of a throwaway run: what was typed, pressed and waited for, and the screens.

``wintage draft`` makes a recipe of it. It lies in the run's folder and is deleted with the run.
It holds everything typed, passwords too, so the folder is closed to other users. A base
machine and the machines of tests have no journal.

One line of ``steps.jsonl`` is one step, its fields named as in a recipe. A screen is kept as its
text in a text mode, else as a picture: reading one takes a second, so that is left to the draft.
"""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from wintage.png import RgbImage, decode_png, encode_png
from wintage.qmp import QmpError
from wintage.waiting import FailureSeenError, WaitSpec, WaitTimeoutError

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from wintage.acting import Step
    from wintage.qemu import MachinePaths
    from wintage.vm import Vm

    Fields = dict[str, object]

FOLDER = "journal"
STEPS = "steps.jsonl"
_LOG = logging.getLogger(__name__)
_DEFAULT_TIMEOUT = WaitSpec(change=True).timeout


@dataclass(frozen=True)
class Shown:
    """A screen: its text in a text mode, else the name of its picture."""

    text: str | None = None
    picture: str | None = None


@dataclass(frozen=True)
class Entry:
    """One step as it went."""

    did: Mapping[str, object]  # the fields of a recipe's step; or "play" and "params"
    ok: bool
    message: str
    before: Shown | None
    after: Shown | None


@dataclass
class Result:
    """How the step that is being recorded ended; whoever does it fills this in."""

    ok: bool = False
    message: str = "interrupted"
    frame: RgbImage | None = None  # the last screen, if it was taken anyway


def step_fields(step: Step) -> Fields:
    """Return a step as a recipe has it, without the fields that say nothing new."""
    fields: Fields = {}
    if step.text:
        fields["type"] = step.text
    if step.keys:
        fields["keys"] = list(step.keys)
    spec = step.wait
    if spec is None:
        return fields
    said: Fields = {
        "until_text": spec.text,
        "until_image": str(spec.image_file.absolute()) if spec.image_file else None,
        "until_change": spec.change or None,
        "stable": spec.stable or None,
        "region": str(spec.region) if spec.region else None,
        "fail_text": spec.fail_text,
        "timeout": spec.timeout if spec.timeout != _DEFAULT_TIMEOUT else None,
    }
    return {**fields, **{name: value for name, value in said.items() if value is not None}}


@contextmanager
def recording(vm: Vm, did: Fields) -> Iterator[Result]:
    """Write down what is done inside, also when it fails or is given up half-way."""
    result = Result()
    if vm.paths.base is None:  # not a throwaway run
        yield result
        return
    before = _look(vm)
    alive = True
    try:
        yield result
        alive = result.ok or result.frame is not None
    except (WaitTimeoutError, FailureSeenError) as error:
        result.message, result.frame = error.reason, error.frame
        raise
    except BaseException as error:
        alive = False  # or its answer to another question may be on its way
        if isinstance(error, Exception):
            result.message = str(error).partition("\n")[0] or result.message
        raise
    finally:
        after = _look(vm, result.frame) if alive else None
        _write(vm.paths, did, result, (before, after))


def _look(vm: Vm, frame: RgbImage | None = None) -> str | RgbImage | None:
    """Return the text of a text mode, else the picture; None when the machine is gone."""
    try:
        frame = frame or vm.frame()
        screen = vm.text_screen()
    except (QmpError, OSError):
        return None
    if screen is not None and screen.state.draws(frame.width, frame.height):
        return screen.text()
    return frame


def _write(
    paths: MachinePaths,
    did: Fields,
    result: Result,
    screens: tuple[str | RgbImage | None, str | RgbImage | None],
) -> None:
    """Add an entry. A failure is only told: the step itself is done."""
    folder = paths.folder / FOLDER
    try:
        folder.mkdir(exist_ok=True)
        number = sum(1 for _ in folder.glob("*.png"))
        shown: list[Shown | None] = []
        for at, screen in enumerate(screens, number):
            if isinstance(screen, RgbImage):
                name = f"{at:05}.png"
                (folder / name).write_bytes(encode_png(screen))
                shown.append(Shown(picture=name))
            else:
                shown.append(None if screen is None else Shown(text=screen))
        entry = Entry(did, result.ok, result.message, *shown)
        # half of a character cannot be written as UTF-8; backslashed, it is JSON all the same
        with (folder / STEPS).open("a", encoding="utf-8", errors="backslashreplace") as file:
            file.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")
    except OSError as error:
        _LOG.warning("this step is not in the run's journal: %s", error)


def read_journal(paths: MachinePaths) -> list[Entry]:
    """Return the steps of a run, the first one first."""
    file = paths.folder / FOLDER / STEPS
    if not file.is_file():
        return []
    entries = []
    for line in file.read_text(encoding="utf-8").splitlines():
        try:
            data = json.loads(line)
        except ValueError:  # cut off when the disk was full
            _LOG.warning("a damaged step in %s is left out", file)
            continue
        before, after = (Shown(**data[side]) if data[side] else None for side in _SIDES)
        entries.append(Entry(data["did"], data["ok"], data["message"], before, after))
    return entries


_SIDES = ("before", "after")


def picture(paths: MachinePaths, name: str) -> RgbImage:
    """Return a picture of the journal."""
    return decode_png((paths.folder / FOLDER / name).read_bytes())
