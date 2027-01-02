"""Faces of TrueType fonts: kept beside the machine, found by a look at the screen, read with."""

from __future__ import annotations

import dataclasses
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from letters import Canvas, fnt, fon, make_font
from tinyfont import BAR, BOX, DOT, FOOT, HOLE, STEM, Shape, TinyFont

from wintage import cli, faces
from wintage.cli_fonts import take_fonts
from wintage.facelook import Looked, look, winner
from wintage.faces import (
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
    read_font,
)
from wintage.fontfiles import Fetched, FontsMissingError
from wintage.fonts import Font
from wintage.machine import load_machine
from wintage.qemu import MachinePaths, machine_paths
from wintage.sfnt import FontError, TrueTypeFile
from wintage.truetype import draw
from wintage.vm import reader_of

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.png import RgbImage

ROOT = Path(__file__).resolve().parents[2]
MACHINE = load_machine(ROOT / "machines", "bios-only")
LATIN = letters_for("cp1252")
TINY = TinyFont().having(
    N=Shape((BAR, STEM, ((400, 0), (400, 600), (500, 600), (500, 0)))),
    S=Shape((BAR, ((0, 300), (0, 400), (500, 400), (500, 300)), FOOT)),
    D=Shape((BOX, HOLE, ((600, 200), (600, 500), (700, 500), (700, 200))), width=800),
    U=Shape((STEM, FOOT, ((500, 0), (500, 700), (600, 700), (600, 0))), width=700),
    E=Shape((STEM, FOOT, BAR, DOT)),
)
WORDS = "LOUD NODES UNTOLD"


@pytest.fixture
def paths(tmp_path: Path) -> MachinePaths:
    found = machine_paths(tmp_path, MACHINE.name)
    found.fonts.mkdir(parents=True)
    (found.fonts / "test.fon").write_bytes(fon(fnt()))
    found.faces.mkdir()
    return found


def painted(size: int, text: str = WORDS) -> RgbImage:
    canvas = Canvas(400, 60)
    canvas.write((8, 9), text, draw(read_font_of(TINY), size, LATIN))
    return canvas.image()


def read_font_of(tiny: TinyFont) -> TrueTypeFile:
    return TrueTypeFile(tiny.file())


# Value: protects=a screen is read with the letters of a kept face, beside the bitmap fonts
# Value: fails_when=the folder is not read, its changes are not seen by a long-lived server, or a
#   letter is not the same after it has been written and read
def test_a_screen_is_read_with_the_faces_that_are_kept(paths: MachinePaths) -> None:
    assert reader_of(MACHINE, paths).read(painted(13)).text() == ""
    file = add_font(paths.faces, source(paths, TINY), "Tiny.TTF")
    face = Face(file, 13)
    (font,) = draw_faces([face], LATIN)
    assert isinstance(font, Font)
    keep(face, font)
    assert load_faces(paths.faces) == [font]
    assert kept_in(paths.faces) == [face]
    reader = reader_of(MACHINE, paths)
    assert reader.read(painted(13)).text() == WORDS
    canvas = Canvas()
    canvas.write((5, 3), "ДОСКА", make_font())
    assert reader.read(canvas.image()).text() == "ДОСКА"


def source(paths: MachinePaths, tiny: TinyFont) -> Path:
    file = paths.folder / "source.ttf"
    file.write_bytes(tiny.file())
    return file


@pytest.mark.parametrize(
    "change",
    [
        {"format": 2},
        {"height": 300},
        {"glyphs": [["A", [], [1 << 40], []]]},
        {"glyphs": [["A", [], [-1], []]]},
        {"glyphs": [["A", [], [1.5], []]]},
        {"glyphs": [["", [], [1], []]]},
        {"glyphs": [["A", [1]]]},
        {"name": None},
    ],
)
def test_letters_that_are_damaged_are_told_by_their_file(
    paths: MachinePaths, change: dict[str, object]
) -> None:
    face = Face(paths.faces / "tiny.ttf", 13)
    keep(face, draw(read_font_of(TINY), 13, "L"))
    kept = json.loads(face.letters.read_text())
    face.letters.write_text(json.dumps({**kept, **change}))
    with pytest.raises(ValueError, match=r"tiny-13\.letters: no letters that"):
        reader_of(MACHINE, paths)


def test_without_any_fonts_the_command_is_named(tmp_path: Path) -> None:
    with pytest.raises(FontsMissingError, match="wintage fonts"):
        reader_of(MACHINE, machine_paths(tmp_path, "m"))


# Value: protects=one broken font on the disk does not cost the others
# Value: fails_when=an error of one font ends the command, or hides which font it was
def test_the_usual_faces_and_those_asked_for_are_drawn(
    paths: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("wintage.cli_fonts.fetch_fonts", lambda *_: Fetched(["a.fon"], ["x: y"]))
    for name in ("Arial", "Tahoma", "Other"):
        named = dataclasses.replace(TINY, name=name).file()
        (paths.faces / f"{name.lower()}.ttf").write_bytes(named)
    (paths.faces / "broken.ttf").write_bytes(b"no font")
    (paths.faces / "gone-20.letters").write_text("{}")
    other = Face(paths.faces / "other.ttf", 20)
    other.letters.write_text("of an older version")
    taken = take_fonts(MACHINE, paths)
    assert taken.faces == ["Arial 13", "Arial 16", "Tahoma 11", "Other 20"]
    assert taken.wrong[0] == "x: y"
    assert taken.wrong[1].startswith("broken.ttf: ")
    (paths.faces / "gone-20.letters").unlink()
    assert len(load_faces(paths.faces)) == 4


def test_a_font_that_has_changed_on_the_disk_keeps_its_sizes(
    paths: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    face = Face(add_font(paths.faces, source(paths, TINY), "tiny.ttf"), 20)
    keep(face, draw(read_font(face.file), 20, "L"))
    newer = source(paths, TINY.having(L=Shape((STEM,))))

    def fetch(*_: object) -> Fetched:
        add_font(paths.faces, newer, "tiny.ttf")
        return Fetched([], [])

    monkeypatch.setattr("wintage.cli_fonts.fetch_fonts", fetch)
    assert take_fonts(MACHINE, paths).faces == ["Tiny 20"]
    assert load_faces(paths.faces) == [draw(read_font(newer), 20, LATIN)]


def test_many_faces_are_drawn_by_several_processes_as_by_one(paths: MachinePaths) -> None:
    file = add_font(paths.faces, source(paths, TINY), "tiny.ttf")
    many = [Face(file, size) for size in range(10, 10 + faces.FEW + 1)]
    assert draw_faces(many, "LO") == [font for face in many for font in draw_faces([face], "LO")]
    (broken, missing) = draw_faces([Face(source_of_bytes(paths), 9), Face(Path("no"), 9)], "L")
    assert isinstance(broken, FontError)
    assert isinstance(missing, FontError)


def source_of_bytes(paths: MachinePaths) -> Path:
    file = paths.folder / "broken.ttf"
    file.write_bytes(b"no font")
    return file


def test_a_font_replaces_an_older_one_but_no_other(
    paths: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = add_font(paths.faces, source(paths, TINY), "TINY.ttf")
    face = Face(file, 13)
    keep(face, draw(read_font(file), 13, "L"))
    add_font(paths.faces, source(paths, TINY), "tiny.ttf")
    assert face.letters.exists()  # nothing is new
    add_font(paths.faces, source(paths, dataclasses.replace(TINY, above=900)), "tiny.ttf")
    assert not face.letters.exists()
    with pytest.raises(OtherFontError, match="another font, Tiny"):
        add_font(paths.faces, source(paths, dataclasses.replace(TINY, name="Else")), "tiny.ttf")
    with pytest.raises(FontError):
        add_font(paths.faces, source_of_bytes(paths), "new.ttf")
    monkeypatch.setattr(faces, "MAX_FILE", 100)
    with pytest.raises(FontError, match="larger than"):
        add_font(paths.faces, source(paths, TINY), "new.ttf")
    assert [path.name for path in paths.faces.iterdir()] == ["tiny.ttf"]


def test_fonts_have_the_name_in_them_and_that_of_their_file(paths: MachinePaths) -> None:
    file = add_font(paths.faces, source(paths, TINY), "ti_n.ttf")
    fonts, wrong = fonts_in(paths.faces)
    assert (fonts, wrong) == ({"Tiny": file}, [])
    assert [font_named(fonts, name) for name in ("TINY", "ti_n", "TI_N.TTF", "t")] == [
        *(file, file, file),
        None,
    ]


def test_letters_are_those_of_windows_in_the_language_of_the_machine() -> None:
    russian = letters_for("cp1251")
    assert set(" Aя«ЁЩ№—") <= set(russian)
    assert set("é€") <= set(letters_for("cp1252"))
    assert all(char.isprintable() for char in russian)


@pytest.mark.parametrize("size", [11, 13, 20, 31])
def test_a_look_finds_the_size_of_a_text(paths: MachinePaths, size: int) -> None:
    fonts = {"Tiny": add_font(paths.faces, source(paths, TINY), "tiny.ttf")}
    found, tried = look(painted(size), fonts, LATIN)
    best = winner(found)
    assert best is not None
    assert (best.face.size, best.text) == (size, WORDS)
    assert tried > len(found)


def test_a_look_finds_a_text_of_the_letters_that_are_alike_in_russian(paths: MachinePaths) -> None:
    file = source(paths, TINY)
    found, _tried = look(painted(13, "OEEO EOEO"), {"Tiny": file}, LATIN)
    assert [(one.face.size, one.text) for one in found[:1]] == [(13, "OEEO EOEO")]


def test_a_look_at_no_text_tries_nothing(paths: MachinePaths) -> None:
    fonts = {"Tiny": add_font(paths.faces, source(paths, TINY), "tiny.ttf")}
    assert look(Canvas().image(), fonts, LATIN) == ([], 0)


def test_a_face_wins_only_beyond_doubt() -> None:
    def read(text: str) -> Looked:
        letters = len(text)
        return Looked(Face(Path("a.ttf"), 9), make_font(), text, letters)

    assert winner([]) is None
    assert winner([read("four")]) is None
    clear = read("enough letters")
    assert winner([clear, read("few")]) is clear
    assert winner([clear, read("enough letter")]) is None
    assert winner([clear, clear]) is clear  # both read the same: either will do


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
    assert "Tiny 13: kept, one of 1 faces" in out
    assert WORDS in out
    assert fonts_of(root, *place) == 0
    assert "read there already" in capsys.readouterr().out
    screen.picture = painted(20, "LO")
    assert fonts_of(root, *place) == 1
    assert "nothing is kept: Tiny 20 reads 'LO'" in capsys.readouterr().err
    screen.picture = Canvas(400, 60).image()
    assert fonts_of(root, *place) == 1
    assert "none of 0 faces" in capsys.readouterr().err
    screen.drawn = True
    assert fonts_of(root, *place) == 1
    assert "a text mode" in capsys.readouterr().err
    kept = [path.name for path in (root / "var/bios-only/faces").iterdir()]
    assert sorted(kept) == ["game-13.letters", "game.ttf"]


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
