"""The journal of a throwaway run: what is written, for whom, and what a failure does to it."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

import pytest

from wintage.acting import Step
from wintage.image import Region
from wintage.journal import Entry, Shown, picture, read_journal, recording, step_fields
from wintage.png import RgbImage
from wintage.qemu import MachinePaths
from wintage.qmp import QmpClosedError
from wintage.textscreen import TextScreen, VideoState
from wintage.waiting import MachineStateError, WaitSpec, WaitTimeoutError

if TYPE_CHECKING:
    from pathlib import Path

    from wintage.vm import Vm

DOT, SPOT = RgbImage(1, 1, b"\1\2\3"), RgbImage(1, 1, b"\4\5\6")
TEXT_MODE = RgbImage(640, 400, bytes(640 * 400 * 3))


@dataclass
class Screens:
    """A Vm that only shows its screens, one after another."""

    paths: MachinePaths
    frames: list[RgbImage | Exception] = field(default_factory=lambda: [DOT, SPOT])
    words: str = ""

    def frame(self) -> RgbImage:
        frame = self.frames.pop(0)
        if isinstance(frame, Exception):
            raise frame
        return frame

    def text_screen(self) -> TextScreen:
        return TextScreen(VideoState(3, 80, 25, 0, 0, 0), (self.words,), ())


@pytest.fixture
def paths(tmp_path: Path) -> MachinePaths:
    folder = tmp_path / "run"
    folder.mkdir()
    return MachinePaths(folder, tmp_path)


def _raise(error: BaseException | None) -> None:
    if error is not None:
        raise error


def record(screens: Screens, error: BaseException | None = None) -> Entry:
    """Record one step that ends well or with this error; return what was written."""
    did = step_fields(Step(keys=("ret",)))
    try:
        with recording(cast("Vm", screens), did) as result:
            _raise(error)
            last = screens.frames[-1]
            result.ok, result.message = True, "done"
            result.frame = last if isinstance(last, RgbImage) else None
    except BaseException as raised:
        if raised is not error:
            raise
    return read_journal(screens.paths)[-1]


def test_a_step_is_written_as_a_recipe_has_it(tmp_path: Path) -> None:
    template = tmp_path / "ok.png"
    spec = WaitSpec(
        image=DOT, image_file=template, stable=2, region=Region(1, 2, 3, 4), fail_text="no"
    )
    assert step_fields(Step("a", ("ret",), spec)) == {
        "type": "a",
        "keys": ["ret"],
        "until_image": str(template),
        "stable": 2,
        "region": "1,2,3,4",
        "fail_text": "no",
    }
    assert step_fields(Step(wait=WaitSpec(text="x", timeout=5))) == {
        "until_text": "x",
        "timeout": 5,
    }
    assert step_fields(Step()) == {}


def test_a_graphics_screen_is_kept_as_a_picture_and_a_text_screen_as_text(
    paths: MachinePaths,
) -> None:
    for _ in range(2):
        entry = record(Screens(paths))
    assert (entry.did, entry.ok, entry.message) == ({"keys": ["ret"]}, True, "done")
    assert entry.before is not None
    assert entry.after is not None
    pictures = [picture(paths, name) for name in ("00002.png", "00003.png")]
    assert (entry.before.picture, entry.after.picture) == ("00002.png", "00003.png")
    assert pictures == [DOT, SPOT]
    entry = record(Screens(paths, [TEXT_MODE, TEXT_MODE], "Ы C:\\>"))
    assert entry.before == entry.after == Shown(text="Ы C:\\>")


def test_a_base_machine_has_no_journal(tmp_path: Path) -> None:
    paths = MachinePaths(tmp_path)
    with recording(cast("Vm", Screens(paths, [])), {}):  # not even a look at the screen
        pass
    assert list(tmp_path.iterdir()) == []


def test_a_failed_step_is_kept_with_what_it_left(paths: MachinePaths) -> None:
    entry = record(Screens(paths), WaitTimeoutError("not seen", "screen: x", None))
    assert (entry.ok, entry.message) == (False, "not seen")
    assert entry.after == Shown(picture="00001.png")


@pytest.mark.parametrize(
    ("error", "message"),
    [(MachineStateError("it hung"), "it hung"), (KeyboardInterrupt(), "interrupted")],
)
def test_a_machine_that_may_not_answer_is_not_asked(
    paths: MachinePaths, error: BaseException, message: str
) -> None:
    entry = record(Screens(paths, [DOT]), error)  # a second look would find no frame
    assert (entry.ok, entry.message, entry.after) == (False, message, None)


def test_the_step_is_done_though_the_journal_cannot_be_written(
    paths: MachinePaths, caplog: pytest.LogCaptureFixture
) -> None:
    (paths.folder / "journal").write_text("in the way")
    with recording(cast("Vm", Screens(paths)), {}) as result:
        result.ok, result.frame = True, SPOT
    assert "not in the run's journal" in caplog.text


def test_a_machine_that_is_gone_shows_nothing(paths: MachinePaths) -> None:
    entry = record(Screens(paths, [QmpClosedError("gone"), SPOT]))
    assert entry.before is None


def test_a_line_cut_off_by_a_full_disk_does_not_spoil_the_rest(paths: MachinePaths) -> None:
    record(Screens(paths))
    file = paths.folder / "journal" / "steps.jsonl"
    file.write_text('{"did": {\n' + file.read_text())
    assert len(read_journal(paths)) == 1


def test_a_text_that_is_not_valid_unicode_does_not_fail_the_step(paths: MachinePaths) -> None:
    broken = "\ud800|OK"  # half of a character, as a tool's JSON may bring it
    did = step_fields(Step(wait=WaitSpec(text=broken)))
    with recording(cast("Vm", Screens(paths)), did) as result:
        result.ok = True
    assert read_journal(paths)[-1].did == {"until_text": broken}
