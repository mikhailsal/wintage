"""Faces of TrueType fonts: kept beside the machine, and a screen is read with them."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from letters import Canvas, fnt, fon, make_font
from tinyfont import STEM, Shape, TinyFont
from tinyscreen import LATIN, TINY, WORDS, painted

from wintage import faces
from wintage.cli_fonts import take_fonts
from wintage.faces import (
    Face,
    FontFileError,
    add_font,
    draw_faces,
    fonts_in,
    fonts_named,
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
from wintage.sfnt import FontError
from wintage.truetype import draw
from wintage.vm import Vm, reader_of

if TYPE_CHECKING:
    from wintage.png import RgbImage
    from wintage.textscreen import TextScreen

ROOT = Path(__file__).resolve().parents[2]
MACHINE = load_machine(ROOT / "machines", "bios-only")


@pytest.fixture
def paths(tmp_path: Path) -> MachinePaths:
    found = machine_paths(tmp_path, MACHINE.name)
    found.fonts.mkdir(parents=True)
    (found.fonts / "test.fon").write_bytes(fon(fnt()))
    found.faces.mkdir()
    return found


# Value: protects=a screen is read with the letters of a kept face, beside the bitmap fonts
# Value: fails_when=the folder is not read, its changes are not seen by a long-lived server, or a
#   letter is not the same after it has been written and read
def test_a_screen_is_read_with_the_faces_that_are_kept(paths: MachinePaths) -> None:
    assert reader_of(MACHINE, paths).read(painted(13)).text() == ""
    file, _none = add_font(paths.faces, source(paths, TINY), "Tiny.TTF", LATIN)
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
    keep(face, draw(read_font(source(paths, TINY)), 13, "L"))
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
    assert taken.truetype == 3
    assert taken.wrong[0] == "x: y"
    assert taken.wrong[1].startswith("broken.ttf: ")
    # Nothing can draw these anew, and no screen could be read while they are there.
    assert taken.wrong[2].startswith("gone-20.letters: deleted")
    assert len(load_faces(paths.faces)) == 4


def test_letters_stay_good_without_their_font(
    paths: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("wintage.cli_fonts.fetch_fonts", lambda *_: Fetched(["a.fon"], []))
    file, _before = with_sizes(paths)
    file.unlink()
    taken = take_fonts(MACHINE, paths)
    assert taken == (["a.fon"], ["Tiny 13", "Tiny 20"], [], 0)
    assert len(load_faces(paths.faces)) == 2


def test_a_font_that_has_changed_on_the_disk_keeps_its_sizes(
    paths: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    face = Face(add_font(paths.faces, source(paths, TINY), "tiny.ttf", LATIN)[0], 20)
    keep(face, draw(read_font(face.file), 20, "L"))
    newer = source(paths, TINY.having(L=Shape((STEM,))))

    def fetch(*_: object) -> Fetched:
        add_font(paths.faces, newer, "tiny.ttf", LATIN)
        return Fetched([], [])

    monkeypatch.setattr("wintage.cli_fonts.fetch_fonts", fetch)
    assert take_fonts(MACHINE, paths).faces == ["Tiny 20"]
    assert load_faces(paths.faces) == [draw(read_font(newer), 20, LATIN)]


def test_many_faces_are_drawn_by_several_processes_as_by_one(paths: MachinePaths) -> None:
    file, _none = add_font(paths.faces, source(paths, TINY), "tiny.ttf", LATIN)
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
    file, told = add_font(paths.faces, source(paths, TINY), "TINY.ttf", LATIN)
    assert told == []
    face = Face(file, 13)
    keep(face, draw(read_font(file), 13, "L"))
    add_font(paths.faces, source(paths, TINY), "tiny.ttf", LATIN)
    assert load_faces(paths.faces) == [draw(read_font(file), 13, "L")]  # nothing is new
    newer = dataclasses.replace(TINY, above=900)
    assert add_font(paths.faces, source(paths, newer), "tiny.ttf", LATIN)[1] == ["Tiny 13"]
    assert file.read_bytes() == newer.file()
    with pytest.raises(FontFileError, match="another font, Tiny"):
        add_font(
            paths.faces, source(paths, dataclasses.replace(TINY, name="Else")), "tiny.ttf", LATIN
        )
    with pytest.raises(FontError):
        add_font(paths.faces, source_of_bytes(paths), "new.ttf", LATIN)
    monkeypatch.setattr(faces, "MAX_FILE", 100)
    with pytest.raises(FontError, match="larger than"):
        add_font(paths.faces, source(paths, TINY), "new.ttf", LATIN)
    assert sorted(path.name for path in paths.faces.iterdir()) == ["tiny-13.letters", "tiny.ttf"]


def with_sizes(paths: MachinePaths) -> tuple[Path, dict[Path, bytes]]:
    """Keep two sizes of a font; return its file, and all that is in the folder."""
    file, _none = add_font(paths.faces, source(paths, TINY), "tiny.ttf", LATIN)
    for size in (13, 20):
        keep(Face(file, size), draw(read_font(file), size, LATIN))
    return file, contents(paths)


def contents(paths: MachinePaths) -> dict[Path, bytes]:
    return {file: file.read_bytes() for file in paths.faces.iterdir()}


# Value: protects=sizes that somebody chose: only the files of letters tell of them
# Value: fails_when=the old letters go before the new ones are drawn and written
def test_a_font_that_cannot_be_drawn_replaces_nothing(paths: MachinePaths) -> None:
    _file, before = with_sizes(paths)
    newer = source(paths, dataclasses.replace(TINY, encoding=0))  # signs, no letters
    with pytest.raises(FontError, match="at 13 pixels, which are kept of an older one"):
        add_font(paths.faces, newer, "tiny.ttf", LATIN)
    assert contents(paths) == before


def test_a_disk_that_is_full_costs_no_letters(
    paths: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    _file, before = with_sizes(paths)
    newer = source(paths, dataclasses.replace(TINY, above=900))
    write, written = Path.write_bytes, []

    def full(path: Path, data: bytes) -> int:
        written.append(path)
        if len(written) > 1:
            raise OSError("No space left on device")
        return write(path, data)

    monkeypatch.setattr(Path, "write_bytes", full)
    with pytest.raises(OSError, match="No space"):
        add_font(paths.faces, newer, "tiny.ttf", LATIN)
    assert contents(paths) == before


@pytest.mark.parametrize("done", [0, 1, 2])
def test_a_change_that_was_killed_is_made_by_the_next_one(
    paths: MachinePaths, monkeypatch: pytest.MonkeyPatch, done: int
) -> None:
    file, _before = with_sizes(paths)
    newer = source(paths, dataclasses.replace(TINY, above=900))
    put = Path.replace
    moved: list[Path] = []

    def killed(path: Path, target: Path) -> Path:
        if len(moved) == done:
            raise KeyboardInterrupt
        moved.append(target)
        return put(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", killed)
        with pytest.raises(KeyboardInterrupt):
            add_font(paths.faces, newer, "tiny.ttf", LATIN)
    assert len(load_faces(paths.faces)) == 2
    assert add_font(paths.faces, newer, "tiny.ttf", LATIN)[1] == ["Tiny 13", "Tiny 20"]
    font = read_font(newer)
    assert load_faces(paths.faces) == [draw(font, size, LATIN) for size in (13, 20)]
    assert file.read_bytes() == newer.read_bytes()


def test_kept_files_may_be_read_by_those_who_may_read_others(paths: MachinePaths) -> None:
    with_sizes(paths)
    usual = source(paths, TINY).stat().st_mode
    assert {file.stat().st_mode for file in paths.faces.iterdir()} == {usual}


@pytest.mark.parametrize("name", ["a\nb.ttf", "\x1b[2J.ttf", "\udcff.ttf", ".ttf", ".hidden.ttf"])
def test_a_file_name_with_odd_characters_is_refused(paths: MachinePaths, name: str) -> None:
    with pytest.raises(FontFileError, match="no name for a font here") as error:
        add_font(paths.faces, source(paths, TINY), name, LATIN)
    assert str(error.value).isprintable()
    assert contents(paths) == {}


def test_fonts_have_the_name_in_them_and_that_of_their_file(paths: MachinePaths) -> None:
    file, _none = add_font(paths.faces, source(paths, TINY), "ti_n.ttf", LATIN)
    fonts, wrong = fonts_in(paths.faces)
    assert (fonts, wrong) == ({file: "Tiny"}, [])
    assert [fonts_named(fonts, name) for name in ("TINY", "ti_n", "TI_N.TTF", "t")] == [
        *([file], [file], [file]),
        [],
    ]


# Value: protects=a game's own "Arial" beside that of Windows
# Value: fails_when=fonts are known by the name in them alone
def test_two_files_may_have_one_name_in_them(paths: MachinePaths) -> None:
    other = dataclasses.replace(TINY, above=900)
    one, _none = add_font(paths.faces, source(paths, TINY), "game.ttf", LATIN)
    two, _none = add_font(paths.faces, source(paths, other), "tiny.ttf", LATIN)
    fonts, _wrong = fonts_in(paths.faces)
    assert fonts_named(fonts, "Tiny") == [one, two]
    assert fonts_named(fonts, "game") == [one]
    assert fonts_named(fonts, "tiny.ttf") == [two]


class SeenVm(Vm):
    """A machine whose screen is one picture."""

    picture: RgbImage

    def text_screen(self) -> TextScreen | None:
        return None

    def frame(self) -> RgbImage:
        return self.picture


# Value: protects=a long wait, a test or an MCP server that goes on while a face is added
# Value: fails_when=the reader, or what was read of the same picture, is kept for good
def test_a_machine_that_is_looked_at_already_reads_with_a_new_face(paths: MachinePaths) -> None:
    vm = SeenVm(MACHINE, paths, None)  # type: ignore[arg-type]
    vm.picture = painted(13)
    assert vm.read_screen().text() == ""
    file, _none = add_font(paths.faces, source(paths, TINY), "tiny.ttf", LATIN)
    keep(Face(file, 13), draw(read_font(file), 13, LATIN))
    assert vm.read_screen().text() == WORDS
    reading = vm.read_screen()
    assert vm.read_screen() == reading


@pytest.mark.parametrize("size", [64, 96])
def test_letters_of_every_size_that_is_taken_are_read(paths: MachinePaths, size: int) -> None:
    wide = TINY.having(O=Shape((STEM, ((800, 0), (800, 700), (900, 700), (900, 0))), width=1000))
    file, _none = add_font(paths.faces, source(paths, wide), "wide.ttf", LATIN)
    keep(Face(file, size), draw(read_font(file), size, LATIN))
    text = "LOLOLO TOOL"
    assert reader_of(MACHINE, paths).read(painted(size, text, wide)).text() == text


def test_letters_are_those_of_windows_in_the_language_of_the_machine() -> None:
    russian = letters_for("cp1251")
    assert set(" Aя«ЁЩ№—") <= set(russian)
    assert set("é€") <= set(letters_for("cp1252"))
    assert all(char.isprintable() for char in russian)
