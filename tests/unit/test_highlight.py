"""The highlighted line in text modes and on Windows' graphics screen."""

from __future__ import annotations

from letters import PAPER, WHITE, Canvas, make_font

from wintage.highlight import Highlight, highlighted, in_text, in_windows, is_highlighted
from wintage.image import Region
from wintage.png import RgbImage
from wintage.reading import Reader
from wintage.screentext import ScreenText, TextLine
from wintage.textscreen import TextScreen, VideoState
from wintage.win9x import Front, Layer

FONT = make_font()
WIDTH = 20
NAVY, NAVY16, TITLE = (0, 0, 128), (0, 0, 120), (16, 132, 208)


def text(*rows: tuple[str, str]) -> TextScreen:
    """Return a screen of rows: their characters, and a letter for the colours of each."""
    colours = {".": 0x07, "g": 0x70, "h": 0x7F, "b": 0x17, "s": 0x08, "k": 0x0F, "c": 0x30}
    lines = tuple(line.ljust(WIDTH) for line, _ in rows)
    attributes = tuple(bytes(colours[c] for c in marks.ljust(WIDTH, ".")) for _, marks in rows)
    return TextScreen(VideoState(3, WIDTH, len(rows), 0, 0, 0), lines, attributes)


def found(*rows: tuple[str, str]) -> list[str]:
    return [line.text for line in in_text(text(*rows))]


def test_the_chosen_item_of_a_boot_menu() -> None:
    rows = ("  1. Setup", "."), ("  2. CD-ROM", ".hhhhhhhhhhhh"), ("  3. No CD", ".")
    assert found(*rows) == ["2. CD-ROM"]


# Value: protects=the chosen item of a program like EDIT is told, and nothing else on its screen
# Value: fails_when=hot keys, the shadow, bars or a title are taken for highlighted
# Value: why_new=the boot menu has none of these; seam=none; no_claim=programs with other habits
def test_the_open_menu_of_a_full_screen_program() -> None:
    assert found(
        (" File  Edit  Help", "g......" + "g" * 13),
        ("+--------+ NAME", "g" * 10 + "bggggggbb"),
        ("| New    |text", "gghggggggg" + "ssbbbbbbbb"),
        ("| Open   |text", "g.k......g" + "ssbbbbbbbb"),
        ("| Save   |text", "gghggggggg" + "ssbbbbbbbb"),
        ("+--------+text", "g" * 10 + "ssbbbbbbbb"),
        ("bbb shadowed bbb", "bbssssssssssbbbbbbbb"),
        ("text", "b" * 20),
        ("F1=Help", "g" * 20),
    ) == ["File", "Open"]


def test_each_highlighted_line_is_searched_on_its_own() -> None:
    menu = text(("File", "hhhh"), ("Edit", "."), ("Open", "hhhh"))
    frame = RgbImage(1, 1, bytes(3))  # a text mode is not looked at in pixels
    assert [line.text for line in highlighted(menu, None, frame)] == ["File", "Open"]
    assert is_highlighted("^Open$", menu, None, frame)
    assert not is_highlighted("Edit|File\\sOpen", menu, None, frame)


def test_the_names_of_the_function_keys_are_a_bar() -> None:
    assert found(("C:>", "."), ("1Help 2Menu 3View 4E", ".cccc.cccccc.cccc.cc")) == []


def test_only_what_is_inside_the_active_window_counts() -> None:
    canvas = Canvas(200, 100)
    for x, y, words, paper in (
        (10, 5, "DOCKA", NAVY),  # the title
        (10, 25, "PYO", PAPER),
        (10, 45, "KOPA", NAVY16),
        (60, 45, "HYDPA", TITLE),
        (110, 45, "KAPA", NAVY),  # of another window
        (10, 62, "PYKA", NAVY),
    ):
        canvas.box((x - 2, y - 1, 48, 13), paper)
        canvas.write((x, y), words, FONT, WHITE)
    frame = canvas.image()
    whole = Region(0, 0, frame.width, frame.height)
    active = Layer(Region(0, 0, 108, 80), Region(2, 20, 104, 58), active=True)
    front = Front(None, None, (active, Layer(whole, whole, active=False)))
    screen = Reader([FONT]).read(frame)
    line, lower = in_windows(screen, front, frame)
    assert highlighted(screen, front, frame) == [line, lower]
    assert highlighted(screen, None, frame) == []
    assert is_highlighted("^PYKA$", screen, front, frame)  # each line on its own
    for alphabet in ("KOPA", "КОРА"):  # the same pictures
        assert is_highlighted(f"^{alphabet}$", screen, front, frame)
    assert not is_highlighted("PYO|KAPA|DOCKA", screen, front, frame)
    assert not is_highlighted("KOPA", screen, None, frame)  # it may be in any window
    assert line.text in ("KOPA", "КОРА")
    assert line.region is not None
    assert (line.region.x, line.region.y) == (10, 45)


def test_a_highlighted_line_that_goes_on_in_another_window_is_cut() -> None:
    line = TextLine("Да OK", Region(0, 0, 5, 2), (0, 1, 2, 3, 4))
    left = Region(0, 0, 2, 2)
    front = Front(None, None, (Layer(left, left, active=True),))
    frame = RgbImage(5, 2, bytes(NAVY) * 10)
    assert [part.text for part in in_windows(ScreenText((line,)), front, frame)] == ["Да"]


def test_a_highlight_in_words() -> None:
    assert Highlight("Open", Region(1, 2, 3, 4)).describe() == "highlighted: 'Open' 1,2,3,4"
    assert Highlight("Open").describe() == "highlighted: 'Open'"
    assert Highlight("Open").row() == "-\ttext\tOpen"
