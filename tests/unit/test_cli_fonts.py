"""The command ``wintage fonts``: faces that are added, asked for by name, or found by a look."""

from __future__ import annotations

import dataclasses
import fcntl
import shutil
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from letters import BLACK, GREY, Canvas
from tinyscreen import LATIN, TINY, WORDS, painted

from wintage import cli, cli_fonts
from wintage.fontfiles import Fetched
from wintage.sfnt import TrueTypeFile
from wintage.truetype import draw

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.png import RgbImage

ROOT = Path(__file__).resolve().parents[2]


class Screen:
    """A running machine that shows one picture."""

    def __init__(self, picture: RgbImage) -> None:
        self.picture = picture
        self.drawn = False  # a text mode

    def frame(self) -> RgbImage:
        return self.picture

    def text_screen(self) -> object:
        state = SimpleNamespace(draws=lambda *_size: self.drawn)
        return SimpleNamespace(state=state)


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "machines").mkdir()
    text = (ROOT / "machines" / "bios-only.toml").read_text("utf-8")
    (tmp_path / "machines" / "bios-only.toml").write_text(text, "utf-8")
    (tmp_path / "Game.TTF").write_bytes(TINY.file())
    return tmp_path


def fonts_of(root: Path, *words: str, machine: str = "bios-only") -> int:
    return cli.main(["--root", str(root), "fonts", machine, *words])


# Value: protects=the way to read a program that brings its own font: add it, then look
# Value: fails_when=the command keeps a face in doubt, or does not say what it did and read
def test_a_font_is_added_and_found_on_the_screen(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    screen = Screen(painted(13))

    @contextmanager
    def running(*_: object) -> Iterator[Screen]:
        yield screen

    monkeypatch.setattr("wintage.cli_fonts.running", running)
    place = ("--look", "0,0,400,60")
    assert fonts_of(root, *place) == 1
    assert "no TrueType fonts yet" in capsys.readouterr().err
    assert fonts_of(root, "--add", "Game.TTF") == 0
    assert "game.ttf: added" in capsys.readouterr().out
    assert fonts_of(root, *place, machine="bios-only@try") == 0  # of a run, for the machine
    out = capsys.readouterr().out
    assert "Tiny 13 (game.ttf): kept, one of 1 faces" in out
    assert WORDS in out
    assert fonts_of(root, *place) == 0
    assert "read there already" in capsys.readouterr().out
    screen.picture = painted(20, "LO")
    assert fonts_of(root, *place) == 1
    assert "nothing is kept: Tiny 20 (game.ttf) reads 'LO', 100% of" in capsys.readouterr().err
    screen.picture = Canvas(400, 60).image()
    assert fonts_of(root, *place) == 1
    assert "none of 0 faces" in capsys.readouterr().err
    screen.drawn = True
    assert fonts_of(root, *place) == 1
    assert "a text mode" in capsys.readouterr().err
    kept = [path.name for path in (root / "var/bios-only/faces").iterdir()]
    assert sorted(kept) == ["game-13.letters", "game.ttf"]


# Value: protects=the text that --look is asked about, where a face that is kept reads another one
# Value: fails_when="no other face is needed" is said for a few letters in another colour
def test_a_short_text_that_is_read_already_does_not_hide_another(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    font = TrueTypeFile(TINY.file())
    canvas = Canvas(400, 60)
    canvas.write((8, 4), "LOL", draw(font, 13, LATIN), GREY)
    canvas.write((8, 30), WORDS, draw(font, 15, LATIN), BLACK)

    @contextmanager
    def running(*_: object) -> Iterator[Screen]:
        yield Screen(canvas.image())

    monkeypatch.setattr("wintage.cli_fonts.running", running)
    assert fonts_of(root, "--add", "Game.TTF", "--size", "13") == 0
    assert fonts_of(root, "--look", "0,0,400,60") == 0
    out = capsys.readouterr().out
    assert "no other face is needed" not in out
    assert "Tiny 15 (game.ttf): kept" in out


def test_a_face_is_kept_by_its_name(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert fonts_of(root, "--add", "Game.TTF", "--size", "12", "--size", "14") == 0
    assert "Tiny 12, Tiny 14: kept, one of 2 faces" in capsys.readouterr().out
    (root / "Game.TTF").write_bytes(dataclasses.replace(TINY, above=900).file())
    assert fonts_of(root, "--add", "Game.TTF") == 0  # a newer one: the same sizes of it
    assert "Tiny 12, Tiny 14: kept, one of 2 faces" in capsys.readouterr().out
    assert fonts_of(root, "--face", "tiny", "--size", "20") == 0
    assert fonts_of(root, "--face", "Arial", "--size", "20") == 1
    assert "no font 'Arial': there are Tiny" in capsys.readouterr().err
    (root / "Game.TTF").write_bytes(b"no font")
    assert fonts_of(root, "--add", "Game.TTF") == 1
    assert "Game.TTF: " in capsys.readouterr().err


def test_a_font_with_no_letters_is_told(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    signs = dataclasses.replace(TINY, encoding=0).file()
    (root / "signs.ttf").write_bytes(signs)
    assert fonts_of(root, "--add", "signs.ttf", "--size", "12") == 1
    assert "signs.ttf" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("words", "message"),
    [
        (["--face", "Arial"], "--size 13"),
        (["--size", "13"], "belongs to"),
        (["--look", "0,0,9,9", "--size", "13"], "finds the size"),
        (["--add", "a.fon"], "ends in .ttf"),
    ],
)
def test_options_that_do_not_go_together(
    root: Path, words: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert fonts_of(root, *words) == 2
    assert message in capsys.readouterr().err


def test_a_size_out_of_range_and_a_run_are_refused(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        fonts_of(root, "--face", "Arial", "--size", "500")
    assert "8 to 96 pixels" in capsys.readouterr().err
    assert fonts_of(root, "--face", "Arial", "--size", "9", machine="bios-only@try") == 2
    assert fonts_of(root, "--look", "0,0,9,9") == 1


def test_a_name_of_two_fonts_lists_them(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    other = dataclasses.replace(TINY, above=900).file()
    (root / "other.ttf").write_bytes(other)
    assert fonts_of(root, "--add", "Game.TTF") == fonts_of(root, "--add", "other.ttf") == 0
    assert fonts_of(root, "--face", "Tiny", "--size", "20") == 1
    said = capsys.readouterr().err
    assert "2 fonts are called 'Tiny': --face game.ttf or --face other.ttf?" in said
    assert fonts_of(root, "--face", "other.ttf", "--size", "20") == 0
    assert (root / "var/bios-only/faces/other-20.letters").exists()


def test_what_is_no_font_file_is_refused(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (root / "folder.ttf").mkdir()
    shutil.copy(root / "Game.TTF", root / "a\nb.ttf")
    for name in ("folder.ttf", "a\nb.ttf", "none.ttf"):
        assert fonts_of(root, "--add", name) == 2
        assert len(capsys.readouterr().err.splitlines()) == 1


# Value: protects=letters that one command writes while another has just drawn older ones
# Value: fails_when=a command looks at the folder, or writes to it, without the lock
@pytest.mark.parametrize("words", [["--add", "Game.TTF"], ["--face", "Tiny", "--size", "9"], []])
def test_one_command_at_a_time_changes_the_faces(
    root: Path, monkeypatch: pytest.MonkeyPatch, words: list[str]
) -> None:
    assert fonts_of(root, "--add", "Game.TTF", "--size", "13") == 0
    held = []

    def is_held() -> bool:
        with (root / "var/bios-only/faces.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False

    for name in ("add_font", "fonts_in", "keep", "fetch_fonts"):
        real = getattr(cli_fonts, name)

        def watched(*given: object, real: object = real, name: str = name) -> object:
            held.append(is_held())
            if name == "fetch_fonts":
                return Fetched(["a.fon"], [])
            return real(*given)  # type: ignore[operator]

        monkeypatch.setattr(cli_fonts, name, watched)
    assert fonts_of(root, *words) == 0
    assert held
    assert all(held)
    assert not is_held()


def test_fonts_that_are_there_are_not_denied(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli_fonts, "fetch_fonts", lambda *_: Fetched(["a.fon"], ["b.ttf: bad"]))
    assert fonts_of(root) == 0
    said = capsys.readouterr()
    assert "faces: no TrueType fonts\n" in said.out
    assert said.err == "wintage: left out: b.ttf: bad\n"
    assert fonts_of(root, "--add", "Game.TTF") == 0
    assert fonts_of(root) == 0
    assert "faces: of 1 TrueType fonts no usual one" in capsys.readouterr().out
