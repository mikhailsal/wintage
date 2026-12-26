"""The tools of ``wintage mcp``: refusals before a machine is touched, and what is returned."""

from __future__ import annotations

import base64
import os
import re
import resource
import signal
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, cast

import pytest

from wintage import mcp_tools
from wintage.acting import Outcome
from wintage.fontfiles import FontsMissingError
from wintage.front import Front, Layer, Window
from wintage.health import Probe, Registers
from wintage.image import Region
from wintage.mcp_server import Cancel, JsonObject
from wintage.mcp_tools import Toolbox
from wintage.mcp_view import View, wait_spec
from wintage.png import RgbImage, decode_png, encode_png
from wintage.qemu import LaunchError
from wintage.qmp import QmpClosedError
from wintage.screentext import ScreenText, TextLine
from wintage.targets import UsageError
from wintage.textscreen import TextScreen, VideoState
from wintage.waiting import WaitSpec
from wintage.win9x import WindowsUnreadError
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from wintage.targets import StartOptions
    from wintage.vm import Vm
    from wintage.waiting import AnyScreen

FRAME = RgbImage(4, 2, bytes(range(24)))
CHANGED = Region(1, 0, 2, 1)
OUTCOME = Outcome(ok=True, message="done", frame=FRAME, changed=CHANGED)


class Screen:
    """A Vm that only reads its screen."""

    def __init__(
        self, words: str | Exception | ScreenText, windows: Front | Exception | None = None
    ) -> None:
        self.words = words
        self.windows = windows

    def front(self, _frame: RgbImage) -> Front:
        if self.windows is None:
            raise WindowsUnreadError("this is not Windows 95 or 98")
        if isinstance(self.windows, Exception):
            raise self.windows
        return self.windows

    def read_screen(self, _frame: RgbImage) -> ScreenText:
        if isinstance(self.words, Exception):
            raise self.words
        if isinstance(self.words, ScreenText):
            return self.words
        words = self.words

        class Listing(ScreenText):
            def listing(self) -> str:
                return words

        return Listing(())


def render(words: str | Exception, outcome: Outcome = OUTCOME, **arguments: object) -> list[Any]:
    return View.of(arguments).render(cast("Vm", Screen(words)), outcome)


def pictures(content: list[Any]) -> list[RgbImage]:
    return [decode_png(base64.b64decode(item["data"])) for item in content[1:]]


def test_text_is_returned_unless_there_is_none() -> None:
    (only,) = render("0,0,9,9\tПуск")
    assert only["text"].splitlines()[0] == "done"
    assert "changed since the call began: 1,0,2,1" in only["text"]
    assert only["text"].endswith("\n0,0,9,9\tПуск")
    blank = render("")
    assert "no text on the screen" in blank[0]["text"]
    assert pictures(blank) == [FRAME]
    no_fonts = render(FontsMissingError("run `wintage fonts m`"))
    assert "run `wintage fonts m`" in no_fonts[0]["text"]
    assert pictures(no_fonts) == [FRAME]


def test_the_active_window_stands_above_the_text() -> None:
    (told,) = render("0,0,9,9\tПуск")
    assert "active window unknown: this is not Windows" in told["text"]
    line = TextLine("Да", Region(0, 0, 2, 2), (0, 1))
    shown = ScreenText((line, TextLine("OK", Region(2, 0, 2, 2), (2, 3))))
    left = Region(0, 0, 2, 2)
    front = Front(
        Window("dialog", "Блокнот", left),
        Window("Button", "Да", left),
        (Layer(left, left, active=True),),
    )

    def said(frame: RgbImage, now: ScreenText | Exception, **arguments: object) -> list[str]:
        old = arguments.pop("old", None)
        outcome = Outcome(
            ok=True, message="done", frame=frame, screen=cast("AnyScreen | None", old)
        )
        vm = cast("Vm", Screen(now, front))
        return str(View.of(arguments).render(vm, outcome)[0]["text"]).splitlines()[2:]

    navy = RgbImage(4, 2, bytes((0, 0, 128)) * 8)
    windows = [
        "active window: 'Блокнот' 0,0,2,2 (dialog)",
        "focus: 'Да' 0,0,2,2 (Button)",
        "highlighted: 'Да' 0,0,2,2",
    ]
    text = "text on the screen, each line after its x,y,w,h:"
    assert said(navy, shown) == [*windows, text, "0,0,2,2\tДа", "2,0,2,2\tOK"]
    text = "text in the active window, each line after its x,y,w,h:"
    assert said(navy, shown, active=True) == [*windows, text, "0,0,2,2\tДа"]
    dos = TextScreen(
        VideoState(3, 9, 2, 0, 0, 0), ("Exit     ", "Help"), (b"ppppp\7\7\7\7", b"\7" * 9)
    )
    read = AssertionError("read already")
    text = "text on the screen, each line after its x,y,w,h:"  # what was seen may be gone by now
    assert said(navy, read, old=shown, active=True)[3:] == [text, "0,0,2,2\tДа", "2,0,2,2\tOK"]
    no_fonts = FontsMissingError("run `wintage fonts m`")
    assert said(navy, no_fonts) == [*windows[:2], "no text: run `wintage fonts m`"]
    assert said(FRAME, read, old=dos) == ["highlighted: 'Exit'", "text mode:", "Exit", "Help"]


def test_a_step_is_told_though_the_machine_was_lost_after_it() -> None:
    vm = cast("Vm", Screen("0,0,9,9\tПуск", QmpClosedError("gone")))
    (told,) = View.of({}).render(vm, OUTCOME)
    assert str(told["text"]).startswith("done\n")
    assert "active window unknown: the machine stopped" in str(told["text"])


def test_only_what_was_asked_for_is_returned(tmp_path: Path) -> None:
    unread = AssertionError("the text was not asked for")
    assert pictures(render(unread, show=[])) == []
    shot = tmp_path / "s.png"
    whole = render(unread, show=["image"], crop="0,0,2,2", save_to=str(shot))
    assert [(p.width, p.height) for p in pictures(whole)] == [(2, 2)]
    assert decode_png(shot.read_bytes()) == pictures(whole)[0]
    part = render("x", show=["text", "changes"])
    assert part[0]["text"].endswith("x")
    assert [(p.width, p.height) for p in pictures(part)] == [(2, 1)]


def test_a_picture_is_saved_only_to_a_new_file(tmp_path: Path) -> None:
    mine = tmp_path / "mine.png"
    mine.write_text("precious")
    link = tmp_path / "link.png"
    link.symlink_to(tmp_path / "elsewhere")
    for path in (mine, link):
        with pytest.raises(UsageError, match="exists already"):
            View.of({"save_to": str(path)})
        late = View((), None, path).render(cast("Vm", Screen("x")), OUTCOME)  # it came meanwhile
        assert "NOT saved" in str(late[0]["text"])
        assert str(late[0]["text"]).startswith("done")
    assert mine.read_text() == "precious"
    assert not (tmp_path / "elsewhere").exists()
    with pytest.raises(UsageError, match="no folder"):
        View.of({"save_to": str(tmp_path / "none" / "s.png")})


def test_what_a_step_did_is_told_though_its_picture_cannot_be_made(tmp_path: Path) -> None:
    shot = tmp_path / "s.png"
    (told,) = render("x", crop="600,400,9,9", show=["image"], save_to=str(shot))
    assert told["text"].startswith("done")
    assert "NO PICTURE of crop" in told["text"]
    assert "NOT saved" in told["text"]
    assert not shot.exists()
    both = render("x", crop="600,400,9,9", show=["image", "changes"])
    assert "NO PICTURE of crop" in both[0]["text"]
    assert [(p.width, p.height) for p in pictures(both)] == [(2, 1)]  # what changed has its own


@contextmanager
def full_disk() -> Iterator[None]:
    """Let no file grow: only around the call, for pytest writes its report to files too."""
    before = resource.getrlimit(resource.RLIMIT_FSIZE)
    old = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)  # an error of the write instead
    resource.setrlimit(resource.RLIMIT_FSIZE, (10, before[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, before)
        signal.signal(signal.SIGXFSZ, old)


def test_a_picture_that_does_not_fit_on_the_disk_leaves_nothing(tmp_path: Path) -> None:
    with full_disk():
        (told,) = render("x", save_to=str(tmp_path / "s.png"))
    assert "NOT saved" in told["text"]
    assert list(tmp_path.iterdir()) == []


def test_a_file_that_took_the_place_of_a_failed_picture_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shot, theirs = tmp_path / "s.png", tmp_path / "theirs"
    theirs.write_text("precious")
    look = os.fstat

    def meanwhile(number: int) -> os.stat_result:
        if theirs.exists():
            theirs.replace(shot)
        return look(number)

    monkeypatch.setattr("wintage.mcp_view.os.fstat", meanwhile)
    with full_disk():
        (told,) = render("x", save_to=str(shot))
    assert "NOT saved" in told["text"]
    assert shot.read_text() == "precious"


def test_only_act_writes_files(toolbox: Toolbox) -> None:
    writers = [tool.name for tool in toolbox.tools() if "save_to" in tool.properties]
    assert writers == ["act", "turn"]


def test_the_outcome_survives_a_machine_that_dies_before_its_text_is_read() -> None:
    (told, _picture) = render(QmpClosedError("gone"))
    assert told["text"].startswith("done")
    assert "no text: the machine stopped" in told["text"]


def test_a_dead_machine_has_only_a_message() -> None:
    gone = Outcome(ok=False, message="MACHINE STOPPED", frame=None)
    assert render("x", gone, show=["image"]) == [{"type": "text", "text": "MACHINE STOPPED"}]


def test_a_wait_is_built_from_the_arguments(tmp_path: Path) -> None:
    template = tmp_path / "ok.png"
    template.write_bytes(encode_png(FRAME))
    assert wait_spec({"machine": "m"}) is None
    spec = wait_spec({"until_image": str(template), "stable": 2, "region": "0,0,4,2", "timeout": 5})
    assert spec is not None
    assert (spec.image, spec.stable, spec.region, spec.timeout) == (FRAME, 2, Region(0, 0, 4, 2), 5)
    spec = wait_spec({"until_window": "a", "until_highlighted": "b"})
    assert spec == WaitSpec(window="a", highlighted="b")
    assert wait_spec({"until_text": "a"}) == WaitSpec(text="a")


@pytest.mark.parametrize("name", ["act", "look"])
def test_the_tools_take_a_window_and_a_line(tmp_path: Path, name: str) -> None:
    (tool,) = [tool for tool in Toolbox(Workspace(tmp_path)).tools() if tool.name == name]
    tool.check({"machine": "m", "until_window": "a", "until_highlighted": "b"})


@pytest.mark.parametrize(
    ("arguments", "words"),
    [
        ({"timeout": 5}, "need until_text"),
        ({"region": "0,0,1,1"}, "need until_text"),
        ({"until_text": "("}, "bad regular expression"),
        ({"until_window": "("}, "bad regular expression"),
        ({"until_highlighted": "a", "until_change": True}, "not several"),
        ({"until_image": "ok.png"}, "absolute path"),
        ({"save_to": "/x/s.jpg"}, "absolute path of a .png"),
        ({"save_to": "/x/\0.png"}, "absolute path of a .png"),
        ({"crop": "1,2"}, "1,2"),
        ({"keys": ["nokey"]}, "no key 'nokey'"),
    ],
)
def test_act_refuses_before_it_looks_for_the_machine(
    tmp_path: Path, arguments: JsonObject, words: str
) -> None:
    toolbox = Toolbox(Workspace(tmp_path))  # no machine definitions: a lookup fails differently
    with pytest.raises(ValueError, match=re.escape(words)):
        toolbox.act({"machine": "m", **arguments}, Cancel())


@pytest.fixture
def toolbox(tmp_path: Path) -> Toolbox:
    (tmp_path / "machines").symlink_to(Workspace(default_root()).machines_dir)
    return Toolbox(Workspace(tmp_path))


def test_a_base_machine_is_started_only_on_purpose(
    monkeypatch: pytest.MonkeyPatch, toolbox: Toolbox
) -> None:
    started: list[tuple[str, StartOptions]] = []

    def bring_up(_workspace: Workspace, target: str, options: StartOptions) -> str:
        started.append((target, options))
        return "runs"

    monkeypatch.setattr(mcp_tools, "bring_up", bring_up)
    with pytest.raises(UsageError, match="write_base=true"):
        toolbox.up({"machine": "win98se"}, Cancel())
    assert started == []
    toolbox.up({"machine": "win98se", "write_base": True}, Cancel())
    toolbox.up({"machine": "win98se@a", "ready": "desktop", "vnc": 7}, Cancel())
    toolbox.up({"machine": "bios-only"}, Cancel())  # no disk, nothing to spoil
    assert [target for target, _options in started] == ["win98se", "win98se@a", "bios-only"]
    assert (started[1][1].ready, started[1][1].vnc) == ("desktop", 7)


def test_a_machine_that_does_not_run_is_said_so(toolbox: Toolbox) -> None:
    for tool in (toolbox.act, toolbox.health):
        with pytest.raises(LaunchError, match="win98se@a is not running"):
            tool({"machine": "win98se@a"}, Cancel())


class Pauses(Cancel):
    """Keeps the pauses instead of making them."""

    def __init__(self) -> None:
        super().__init__()
        self.made: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.made.append(seconds)


# Value: protects=health, save, load, ready and down pass their arguments on and say what happened
# Value: fails_when=a tool acts on another machine or tag, drops replace, or health compares a
#   probe with itself
# Value: why_new=only the not-running refusal was tested; seam=none; no_claim=real QEMU
def test_health_compares_two_probes_two_seconds_apart(
    monkeypatch: pytest.MonkeyPatch, toolbox: Toolbox
) -> None:
    bios = Registers(real_mode=True, v86=False, halted=False, cs=0xF000, eip=0x10)

    def health(*ticks: int) -> str:
        probes = iter([Probe(2.0 * i, "running", tick, bios) for i, tick in enumerate(ticks)])

        class Alive:
            def probe(self) -> Probe:
                return next(probes)

        @contextmanager
        def running(_workspace: Workspace, _target: str) -> Iterator[Alive]:
            yield Alive()

        monkeypatch.setattr(mcp_tools, "running", running)
        pauses = Pauses()
        (only,) = toolbox.health({"machine": "win98se@a"}, pauses)
        assert pauses.made == [2.0]
        return str(only["text"])

    assert health(5, 41) == "ok\ncpu: real mode at f000:00000010"
    assert health(5, 5).startswith("hung: the BIOS timer stood still for 2.0 s")


def test_the_managing_tools_pass_their_arguments_on(
    monkeypatch: pytest.MonkeyPatch, toolbox: Toolbox
) -> None:
    done: list[tuple[object, ...]] = []

    class States:
        def save_state(self, tag: str) -> None:
            done.append(("save", tag))

        def load_state(self, tag: str) -> None:
            done.append(("load", tag))

    @contextmanager
    def running(_workspace: Workspace, target: str) -> Iterator[States]:
        done.append(("on", target))
        yield States()

    def freeze(_workspace: Workspace, target: str, tag: str, *, replace: bool) -> str:
        done.append(("ready", target, tag, replace))
        return "frozen"

    def take_down(_workspace: Workspace, target: str) -> str:
        done.append(("down", target))
        return "gone"

    monkeypatch.setattr(mcp_tools, "running", running)
    monkeypatch.setattr(mcp_tools, "freeze", freeze)
    monkeypatch.setattr(mcp_tools, "take_down", take_down)
    call: JsonObject = {"machine": "bios-only@a", "tag": "t"}
    said = [
        tool(arguments, Cancel())[0]["text"]
        for tool, arguments in (
            (toolbox.save, call),
            (toolbox.load, call),
            (toolbox.ready, call),
            (toolbox.ready, {**call, "replace": True}),
            (toolbox.down, call),
        )
    ]
    assert said == ["saved t", "back at t", "frozen", "frozen", "gone"]
    assert done == [
        ("on", "bios-only@a"),
        ("save", "t"),
        ("on", "bios-only@a"),
        ("load", "t"),
        ("ready", "bios-only@a", "t", False),
        ("ready", "bios-only@a", "t", True),
        ("down", "bios-only@a"),
    ]
    for tool in (toolbox.save, toolbox.load):
        with pytest.raises(UsageError, match="write_base=true"):
            tool({"machine": "win98se", "tag": "t"}, Cancel())
        assert tool({"machine": "win98se", "tag": "t", "write_base": True}, Cancel())


def test_every_tool_describes_its_parameters(toolbox: Toolbox) -> None:
    tools = toolbox.tools()
    assert len({tool.name for tool in tools}) == len(tools)
    for tool in tools:
        tool.check(dict.fromkeys(tool.required, "x"))
        if "show" in tool.properties:
            tool.check({**dict.fromkeys(tool.required, "x"), "active": True})
        assert all(schema.get("description") for schema in tool.properties.values()), tool.name
