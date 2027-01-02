"""The face of a text on the screen is found by its letters, and a wrong one is never kept."""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

import pytest
from letters import BLACK, GREY, Canvas
from tinyfont import BOX, DOT, FOOT, HOLE, STEM, Shape, TinyFont
from tinyscreen import LATIN, TINY, WORDS, painted

from wintage.facelook import Looked, is_read_already, look, read_with, reads_all, winner
from wintage.faces import letters_for
from wintage.image import Region
from wintage.sfnt import TrueTypeFile
from wintage.textplace import LONGEST, place_of
from wintage.truetype import draw

if TYPE_CHECKING:
    from pathlib import Path

    from wintage.png import RgbImage

CAP = ((0, 700), (0, 800), (600, 800), (600, 700))
# Like the tiny font, but for some letters.
ALIKE = dataclasses.replace(
    TINY.having(
        E=Shape((STEM, FOOT, CAP)), S=Shape((CAP, BOX)), D=Shape((CAP, STEM)), N=Shape((CAP, DOT))
    ),
    name="Alike",
)


@pytest.fixture
def files(tmp_path: Path) -> dict[str, Path]:
    found = {}
    for name, tiny in (("tiny", TINY), ("alike", ALIKE)):
        found[name] = tmp_path / f"{name}.ttf"
        found[name].write_bytes(tiny.file())
    return found


def whole(image: RgbImage) -> Region:
    return Region(0, 0, image.width, image.height)


def look_at(
    image: RgbImage, fonts: list[Path], chars: str = LATIN, place: Region | None = None
) -> tuple[list[Looked], Looked | None]:
    text = place_of(image, place or whole(image))
    found, _tried = look(text, fonts, chars)
    return found, winner(found, text)


@pytest.mark.parametrize("size", [11, 13, 20, 31])
def test_a_look_finds_the_size_of_a_text(files: dict[str, Path], size: int) -> None:
    image = painted(size)
    text = place_of(image, whole(image))
    found, tried = look(text, [files["tiny"]], LATIN)
    best = winner(found, text)
    assert best is not None
    assert (best.face.size, best.read.text) == (size, WORDS)
    assert tried > len(found)


def test_a_look_finds_a_text_of_the_letters_that_are_alike_in_russian(
    files: dict[str, Path],
) -> None:
    _found, best = look_at(painted(13, "OEEO EOEO"), [files["tiny"]])
    assert best is not None
    assert (best.face.size, best.read.text) == (13, "OEEO EOEO")


def test_a_look_at_no_text_tries_nothing(files: dict[str, Path]) -> None:
    blank = Canvas().image()
    assert look(place_of(blank, whole(blank)), [files["tiny"]], LATIN) == ([], 0)


# Value: protects=the worst that this command can do: keep a face that reads wrong letters
# Value: fails_when=letters are counted, and not what is left of the text
def test_a_lone_face_that_reads_only_a_part_is_not_kept(files: dict[str, Path]) -> None:
    image = painted(13, "LOUT TOLD NODES LOUT", ALIKE)
    found, best = look_at(image, [files["tiny"]])
    assert sum(found[0].read.letters.values()) > 8
    assert best is None
    _found, best = look_at(image, [files["tiny"], files["alike"]])
    assert best is not None
    assert best.name == "Alike 13 (alike.ttf)"


def test_two_faces_that_read_it_alike_are_both_told(files: dict[str, Path]) -> None:
    found, best = look_at(painted(13, "LOUT TOOL OUTLOOT"), list(files.values()))
    assert best is None
    assert {one.name for one in found[:2]} == {"Tiny 13 (tiny.ttf)", "Alike 13 (alike.ttf)"}


def test_the_same_font_in_two_files_is_no_doubt(files: dict[str, Path], tmp_path: Path) -> None:
    copy = tmp_path / "copy.ttf"
    copy.write_bytes(TINY.file())
    _found, best = look_at(painted(13), [files["tiny"], copy])
    assert best is not None


def test_four_letters_are_too_few(files: dict[str, Path]) -> None:
    found, best = look_at(painted(13, "LOUD"), [files["tiny"]])
    assert found[0].read.text == "LOUD"
    assert best is None


# Value: protects=a game's font without Russian letters, on a Russian machine
# Value: fails_when=the first round looks for Russian letters alone
def test_a_font_with_latin_letters_only_is_found_on_a_russian_machine(
    tmp_path: Path, files: dict[str, Path]
) -> None:
    shapes = TINY.shapes
    both = {"oо": shapes["O"], "eе": shapes["E"], "cс": shapes["S"], "pр": shapes["D"]}
    lower = TinyFont().having(
        **{chars[0]: shape for chars, shape in both.items()}, b=shapes["N"], g=shapes["U"]
    )
    alike = TinyFont().having(**{chars[1]: shape for chars, shape in both.items()})
    latin, russian = files["tiny"], tmp_path / "russian.ttf"
    latin.write_bytes(lower.file())
    russian.write_bytes(dataclasses.replace(alike, name="Russian").file())
    image = painted(13, "gecco poco eco bee", lower)
    _found, best = look_at(image, [russian, latin], letters_for("cp1251"))
    assert best is not None
    assert best.name == "Tiny 13 (tiny.ttf)"


# Value: fails_when=the small "o" of a larger size, which fits each "O", ends the first round
def test_a_text_of_capitals_is_found_beside_small_letters_of_another_size(tmp_path: Path) -> None:
    small = tuple(tuple((x * 5 // 7, y * 5 // 7) for x, y in part) for part in (BOX, HOLE))
    font = TINY.having(o=Shape(small))
    file = tmp_path / "tiny.ttf"
    file.write_bytes(font.file())
    found, best = look_at(painted(10, "LOUD NODES UNSEEN", font), [file])
    assert [one.face.size for one in found] == [10]
    assert best is not None


def drawn_in(image: RgbImage) -> Region:
    """Return the smallest place with all that is drawn."""
    paper = image.pixels[:3]
    dots = [
        divmod(at, image.width)
        for at in range(image.width * image.height)
        if image.pixels[3 * at : 3 * at + 3] != paper
    ]
    rows, columns = zip(*dots, strict=True)
    left, top = min(columns), min(rows)
    return Region(left, top, max(columns) - left + 1, max(rows) - top + 1)


def test_a_place_may_be_as_tight_as_the_letters_are(files: dict[str, Path]) -> None:
    image = painted(13)
    _found, best = look_at(image, [files["tiny"]], place=drawn_in(image))
    assert best is not None
    assert best.read.text == WORDS


def test_what_only_reaches_into_the_place_does_not_count(files: dict[str, Path]) -> None:
    font = draw(TrueTypeFile(TINY.file()), 13, LATIN)
    canvas = Canvas(200, 60)
    for top in (4, 17, 30):
        canvas.write((8, top), WORDS, font)
    line = drawn_in(painted(13))
    place = Region(line.x, 17 + line.y - 9 - 5, line.width, line.height + 10)  # half of the others
    _found, best = look_at(canvas.image(), [files["tiny"]], place=place)
    assert best is not None
    assert best.read.text == WORDS


def test_a_frame_around_the_text_does_not_count(files: dict[str, Path]) -> None:
    canvas = Canvas(400, 60)
    canvas.write((8, 9), WORDS, draw(TrueTypeFile(TINY.file()), 13, LATIN))
    for top in (3, 30):
        canvas.box((2, top, LONGEST + 1, 1), BLACK)
    _found, best = look_at(canvas.image(), [files["tiny"]])
    assert best is not None


# Value: protects=the text that somebody asks for, beside a few words that are read already
# Value: fails_when=one colour speaks for the whole place, or the holes of letters count as a text
@pytest.mark.parametrize(
    ("grey", "black", "is_read"),
    [
        ("LOL", "", False),  # too few letters to tell
        ("LOUT LOOT", "", True),
        ("LOUT LOOT", "SEEN", True),  # not read, but less than what is
        ("LOUT LOOT", "SENDS DENSE SEEDS", False),
        ("OOOOO", "", True),  # with holes that are larger than the letters
    ],
)
def test_a_text_in_one_colour_does_not_speak_for_a_larger_one(
    grey: str, black: str, *, is_read: bool
) -> None:
    thin = Shape((BOX, ((150, 50), (450, 50), (450, 650), (150, 650))))
    known, other = (
        draw(TrueTypeFile(font.file()), 20, LATIN) for font in (TINY.having(O=thin), ALIKE)
    )
    canvas = Canvas(400, 80)
    canvas.write((8, 9), grey, known, GREY)
    canvas.write((8, 40), black, other)
    place = place_of(canvas.image(), Region(0, 0, 400, 80))
    assert is_read_already(read_with([known], place), place) == is_read


def test_one_letter_that_is_read_is_not_the_text(files: dict[str, Path]) -> None:
    alike = draw(TrueTypeFile(files["alike"].read_bytes()), 13, LATIN)
    for text, is_read in (("LOUT", True), ("LOUT SENDS DENSE", False)):
        image = painted(13, text)
        place = place_of(image, whole(image))
        read = read_with([alike], place)
        assert "LOUT" in read.text
        assert reads_all(read, place) == is_read
