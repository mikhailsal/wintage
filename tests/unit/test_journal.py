"""The journal of a throwaway run: what is written, for whom, and what a failure does to it."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from wintage.acting import Outcome, Step, perform
from wintage.front import Front, Layer, Window
from wintage.image import Region
from wintage.journal import Entry, Shown, picture, read_journal, recording, step_fields
from wintage.png import RgbImage
from wintage.qemu import MachinePaths
from wintage.qmp import QmpClient, QmpClosedError
from wintage.screentext import ScreenText, TextLine
from wintage.textscreen import TextScreen, VideoState
from wintage.typist import NotTypedError
from wintage.vm import Vm
from wintage.waiting import FailureSeenError, MachineStateError, WaitSpec, WaitTimeoutError
from wintage.win9x import WindowsUnreadError

if TYPE_CHECKING:
    from wintage.machine import Machine

DOT, SPOT = RgbImage(1, 1, b"\1\2\3"), RgbImage(1, 1, b"\4\5\6")
TEXT_MODE = RgbImage(640, 400, bytes(640 * 400 * 3))


@dataclass
class Screens:
    """A Vm that only shows its screens, one after another."""

    paths: MachinePaths
    frames: list[RgbImage | Exception] = field(default_factory=lambda: [DOT, SPOT])
    words: str = ""
    titles: list[str | None] = field(default_factory=list)  # of the active window
    layers: tuple[Layer, ...] = ()
    menu: TextScreen | None = None
    qmp: QmpClient = field(default_factory=lambda: QmpClient(Path("none")))

    def frame(self) -> RgbImage:
        frame = self.frames.pop(0)
        if isinstance(frame, Exception):
            raise frame
        return frame

    def text_screen(self) -> TextScreen:
        if self.menu:
            return self.menu
        colours = b"\x07" * len(self.words)
        return TextScreen(VideoState(3, 80, 25, 0, 0, 0), (self.words,), (colours,))

    def front(self, _frame: RgbImage, *, search: bool) -> Front:
        assert not search  # it takes seconds
        if not self.titles:
            raise WindowsUnreadError("not where they were last seen")
        title = self.titles.pop(0)
        active = None if title is None else Window("Notepad", title, None)
        return Front(active, None, self.layers)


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
    assert step_fields(Step(wait=WaitSpec(window="a", highlighted="b"))) == {
        "until_window": "a",
        "until_highlighted": "b",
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
    entry = record(Screens(paths, [TEXT_MODE, TEXT_MODE], "Ы C:\\>", ["no window"]))
    assert entry.before == entry.after == Shown(text="Ы C:\\>")


def test_the_title_of_the_active_window_is_kept_beside_the_picture(paths: MachinePaths) -> None:
    entry = record(Screens(paths, titles=[None, "Блокнот"]))
    assert entry.before == Shown(picture="00000.png", window="")  # there was none
    assert entry.after == Shown(picture="00001.png", window="Блокнот")
    entry = record(Screens(paths))
    assert entry.after == Shown(picture="00003.png")  # nobody knows


def test_what_tells_the_highlighted_line_is_kept(paths: MachinePaths) -> None:
    layers = (
        Layer(Region(1, 2, 3, 4), None, active=True),
        Layer(Region(0, 0, 9, 9), Region(1, 1, 7, 7), active=False),
    )
    shown = record(Screens(paths, titles=["a", "b"], layers=layers)).after
    assert shown is not None
    front = shown.front()
    assert front is not None
    assert front.layers == layers
    assert Shown(picture="0.png").front() is None  # nobody knows
    colours = b"\x70" * 6 + b"\x07" * 2, b"\x07" * 8
    menu = TextScreen(VideoState(3, 80, 25, 0, 0, 0), (" Open  |", " Save  |"), colours)
    screens = Screens(paths, [TEXT_MODE, TEXT_MODE], menu=menu)
    assert record(screens).after == Shown(text=menu.text(), highlighted=("Open",))


def test_the_text_of_a_web_page_is_kept_beside_the_picture(
    paths: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def told(text: str) -> ScreenText:
        return ScreenText((TextLine(text, Region(1, 2, 3, 4), (1,) * len(text), on_page=True),))

    class Page:
        def __init__(self, text: str) -> None:
            self.text = text

        def on(self, _screen: ScreenText) -> ScreenText:
            return told(self.text)

    answers: list[Page | Exception] = [Page("before"), Page("after"), QmpClosedError("gone")]

    def look(_vm: Vm, _frame: RgbImage) -> Page:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("wintage.journal.look_at_page", look)
    entry = record(Screens(paths))
    assert entry.before == Shown(picture="00000.png", page=(("1,2,3,4", "before"),))
    assert entry.after == Shown(picture="00001.png", page=(("1,2,3,4", "after"),))
    with recording(cast("Vm", Screens(paths)), {}) as result:  # the first look fails
        result.ok, result.frame, result.screen = True, SPOT, told("read already")
    entry = read_journal(paths)[-1]
    assert entry.before == Shown(picture="00002.png")
    assert entry.after == Shown(picture="00003.png", page=(("1,2,3,4", "read already"),))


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


def test_a_step_after_a_cut_off_line_is_kept(paths: MachinePaths) -> None:
    record(Screens(paths))
    file = paths.folder / "journal" / "steps.jsonl"
    with file.open("ab") as journal:
        journal.write('{"did": {"type": "Ы'.encode()[:-1])  # the disk was full half-way
    record(Screens(paths))
    assert [entry.ok for entry in read_journal(paths)] == [True, True]


def test_a_picture_is_never_written_over(paths: MachinePaths) -> None:
    (paths.folder / "journal").mkdir()
    (paths.folder / "journal" / "own.png").touch()  # somebody else's
    first = record(Screens(paths, [TEXT_MODE, SPOT]))  # from a text mode to a graphics one
    second = record(Screens(paths, [DOT, DOT]))
    names = [shown.picture for shown in (first.after, second.before, second.after) if shown]
    assert [picture(paths, name or "") for name in names] == [SPOT, DOT, DOT]


def test_a_number_is_not_used_again_when_its_picture_was_removed(paths: MachinePaths) -> None:
    record(Screens(paths, [DOT, SPOT]))
    (paths.folder / "journal" / "00001.png").unlink()
    for name in ("7", "8"):  # what a recipe was given is no picture of the journal
        did: dict[str, object] = {"play": "r", "params": {"picture": f"{name}.png"}}
        none = OSError("no picture"), OSError("no picture")
        with recording(cast("Vm", Screens(paths, [*none])), did) as result:
            result.ok = True
    with (paths.folder / "journal" / "steps.jsonl").open("a", encoding="utf-8") as file:
        step = {"did": {}, "ok": True, "message": "", "before": {"text": "Ready"}, "after": None}
        file.write(json.dumps(step) + "\n")
    entry = record(Screens(paths, [DOT, DOT]))
    assert entry.before is not None
    assert entry.before.picture == "00002.png"


@pytest.mark.parametrize("frames", [[ValueError("cut off"), SPOT], [DOT, ValueError("cut off")]])
def test_a_screen_that_cannot_be_decoded_does_not_fail_the_step(
    paths: MachinePaths, frames: list[RgbImage | Exception]
) -> None:
    entry = record(Screens(paths, frames))
    assert (entry.ok, entry.message) == (True, "done")
    assert None in (entry.before, entry.after)


def test_a_line_separator_in_a_pattern_does_not_end_the_line(paths: MachinePaths) -> None:
    did = step_fields(Step(wait=WaitSpec(text="a\u2028b")))
    with recording(cast("Vm", Screens(paths)), did) as result:
        result.ok = True
    assert [entry.did for entry in read_journal(paths)] == [did]


def test_a_text_that_is_not_valid_unicode_does_not_fail_the_step(paths: MachinePaths) -> None:
    broken = "\ud800|OK"  # half of a character, as a tool's JSON may bring it
    did = step_fields(Step(wait=WaitSpec(text=broken)))
    with recording(cast("Vm", Screens(paths)), did) as result:
        result.ok = True
    assert read_journal(paths)[-1].did == {"until_text": broken}


@pytest.mark.parametrize("deleted_at", [1, 2])
def test_a_run_deleted_meanwhile_does_not_come_back(paths: MachinePaths, deleted_at: int) -> None:
    class Quitting:
        """QEMU that is gone; at one of the questions its run is deleted too."""

        asked = 0
        silent = False

        def execute(self, *_command: object) -> None:
            self.asked += 1
            if self.asked == deleted_at:
                shutil.rmtree(paths.folder)
            raise QmpClosedError("gone")

    vm = Vm(cast("Machine", None), paths, cast("QmpClient", Quitting()))
    step = Step("secret")
    with recording(vm, step_fields(step)) as result:
        outcome = perform(vm, step, lambda _seconds: None)
        result.take(outcome)
    assert outcome.message.startswith("MACHINE STOPPED OR HUNG")
    assert not paths.folder.exists()


def test_the_text_on_which_a_failure_was_seen_is_kept(paths: MachinePaths) -> None:
    box = TextScreen(VideoState(3, 80, 25, 0, 0, 0), ("Error 5",), (b"\x07" * 7,))
    screens = Screens(paths, [TEXT_MODE], "all fine")  # it closes by itself
    with recording(cast("Vm", screens), {}) as result:
        result.take(Outcome(ok=False, message="FAILURE SEEN", frame=TEXT_MODE, screen=box))
    screens.frames = [TEXT_MODE]
    error = FailureSeenError("it failed", "", TEXT_MODE, box)
    with pytest.raises(FailureSeenError), recording(cast("Vm", screens), {}):
        raise error
    assert [entry.after for entry in read_journal(paths)] == [Shown(text="Error 5")] * 2


def test_a_text_that_could_not_be_typed_is_written_down_as_that(paths: MachinePaths) -> None:
    did = step_fields(Step("да"))
    error = NotTypedError("'д': no Russian layout")
    with pytest.raises(NotTypedError), recording(cast("Vm", Screens(paths)), did):
        raise error
    (entry,) = read_journal(paths)
    assert (entry.did, entry.ok) == ({"type": "да"}, False)
    assert entry.message == "NOT TYPED: 'д': no Russian layout"


def test_nothing_is_written_to_a_new_run_of_the_same_name(paths: MachinePaths) -> None:
    with recording(cast("Vm", Screens(paths)), step_fields(Step("secret"))):
        shutil.rmtree(paths.folder)
        paths.folder.mkdir()
    assert list(paths.folder.iterdir()) == []


def test_a_machine_that_ends_after_the_step_leaves_its_last_picture(paths: MachinePaths) -> None:
    class Ending(Screens):
        def text_screen(self) -> TextScreen:
            raise QmpClosedError("gone")

    entry = record(Ending(paths))
    assert entry.after is not None
    assert picture(paths, entry.after.picture or "") == SPOT


def test_a_run_deleted_during_a_screendump_is_a_machine_that_stopped(paths: MachinePaths) -> None:
    class Deleted:
        def execute(self, *_command: object) -> None:
            shutil.rmtree(paths.folder)

    vm = Vm(cast("Machine", None), paths, cast("QmpClient", Deleted()))
    with pytest.raises(QmpClosedError, match="is deleted"):
        vm.frame()


def test_an_input_that_could_not_be_sent_is_not_written_down(paths: MachinePaths) -> None:
    """QEMU went silent on the look before it. A draft with it would press the key twice."""
    record(Screens(paths))
    screens = Screens(paths)
    screens.qmp.silent = True
    record(screens, TimeoutError("this one was not sent"))
    assert len(read_journal(paths)) == 1
