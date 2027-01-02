"""The mouse in a real Windows 98: it hits a pixel, a text, and says when it cannot.

It needs the owner's Windows, so it runs only where there is a ready point ``desktop`` and
``wintage fonts win98se`` has been run.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from startmenu import open_start
from windows import start_windows

from wintage.acting import Step
from wintage.answers import DONE
from wintage.clicking import Click, Drop
from wintage.farvm import FarVm
from wintage.pointer import KNOWN, NotClickedError
from wintage.screentext import ScreenText
from wintage.waiting import WaitSpec

if TYPE_CHECKING:
    from wintage.image import Region
    from wintage.pytest_plugin import StartRun
    from wintage.vm import Vm

pytest_plugins = ["wintage.pytest_plugin"]
pytestmark = pytest.mark.integration


@pytest.fixture
def vm(wintage_run: StartRun) -> Vm:
    return start_windows(wintage_run, "desktop")


def test_the_mouse_hits_what_it_is_aimed_at(vm: Vm) -> None:
    vm.wait(WaitSpec(stable=2))
    (vm.paths.folder / KNOWN).unlink(missing_ok=True)  # look for the place, as on a cold machine
    for x, y in ((431, 257), (333, 142)):
        # The menu of the desktop opens with its corner exactly at the pointer.
        at = Click(at=(x, y), button="right")
        opened = vm.perform(Step(click=at, wait=WaitSpec(change=True, stable=1)))
        assert opened.ok, opened.message
        assert opened.changed is not None
        assert (opened.changed.x, opened.changed.y) == (x, y)
        vm.press("esc")
        vm.wait(WaitSpec(stable=1))
    if not isinstance(vm, FarVm):
        assert (vm.paths.folder / KNOWN).is_file()  # so the second click was quick
    with pytest.raises(NotClickedError, match="is not on the screen"):
        vm.click("нет такого текста")
    vm.click("Пуск")
    vm.wait_for_text("Завершение работы")
    vm.click("Программы")
    vm.wait_for_text("Стандартные")


def test_a_text_is_clicked_with_the_pointer_left_on_it(vm: Vm) -> None:
    for covered in (False, True):  # the first click leaves the pointer there
        open_start(vm)
        vm.wait(WaitSpec(stable=1))
        assert vm.read_screen().contains("Выполнить") is not covered
        vm.click("Выполнить")
        vm.wait(WaitSpec(window="^Запуск программы$", stable=1))
        vm.press("esc")
        vm.wait(WaitSpec(stable=1))


def test_the_pointer_alone_opens_a_menu_and_a_key_held_repeats(vm: Vm) -> None:
    vm.press("ctrl-esc")
    vm.wait_for_text("Завершение работы")
    pointed = Step(click=Click("Программы", button="none"), wait=WaitSpec(text="Стандартные"))
    assert vm.perform(pointed).ok
    for _ in range(2):
        vm.press("esc")
    vm.press("meta_l-r")
    vm.wait(WaitSpec(window="^Запуск программы$", stable=1))
    vm.type_text("notepad\n")
    vm.wait(WaitSpec(window="Блокнот$", stable=1))
    held = vm.perform(Step(keys=("x",), hold_seconds=2, wait=WaitSpec(text="^x{8,}$")))
    assert held.ok, held.message


def _window(vm: Vm) -> Region:
    active = vm.front().active
    assert active is not None
    assert active.region is not None
    return active.region


@pytest.mark.parametrize("machine", ["win98se", "win95"])
def test_the_pointer_comes_with_another_window_in_front(
    wintage_run: StartRun, machine: str
) -> None:
    """Most places in the memory that held the pointer's place stand still then."""
    vm = start_windows(wintage_run, "desktop", machine)
    vm.press("meta_l-r")
    vm.wait(WaitSpec(window="^Запуск программы$", stable=1))
    sheet = WaitSpec(window="^Свойства: Экран$", stable=1)
    assert vm.perform(Step("control desk.cpl\n", wait=sheet)).ok
    places = [(x, y) for y in (80, 300, 82, 420) for x in (70, 390, 150, 300)]
    vm.move_to((400, 300))  # from here on it is known where in the memory the place is
    for place in places:
        # With a button down it is never looked for in the whole memory: it comes, or is refused.
        # Windows makes nothing of the middle one.
        vm.drag_to(place, "middle")
        assert vm.pointer_place() == place
    for tab, shows in (("Фон", "Рисунок"), ("Оформление", "^Элемент:$"), ("Фон", "Рисунок")):
        shown = vm.perform(Step(click=Click(f"^{tab}$"), wait=WaitSpec(text=shows, stable=1)))
        assert shown.ok, shown.message


def test_the_mouse_drags(vm: Vm) -> None:
    vm.press("ctrl-esc")
    vm.wait_for_text("Выполнить")
    vm.wait(WaitSpec(stable=1))
    asked = Step(click=Click("Выполнить"), wait=WaitSpec(window="^Запуск", stable=1))
    assert vm.perform(asked).ok
    before = _window(vm)
    title = Click(at=(before.x + 60, before.y + 10), drop=Drop(by=(150, -200)))
    moved = vm.perform(Step(click=title, wait=WaitSpec(change=True, stable=1)))
    assert moved.ok, moved.message
    assert _window(vm) == replace(before, x=before.x + 150, y=before.y - 200)  # to the very pixel
    vm.press("esc")
    vm.wait(WaitSpec(stable=1))
    thrown = Click("^Outlook Express$", drop=Drop("^Корзина$"))
    asks = WaitSpec(window="^Подтверждение удаления", stable=1)
    dropped = vm.perform(Step(click=thrown, wait=asks))
    assert dropped.ok, dropped.message


def _run(vm: Vm, command: str, wait: WaitSpec) -> None:
    vm.press("ctrl-esc")
    vm.wait_for_text("Выполнить")
    vm.wait(WaitSpec(stable=1))
    asked = Step(click=Click("Выполнить"), wait=WaitSpec(window="^Запуск", stable=1))
    assert vm.perform(asked).ok
    done = vm.perform(Step(f"{command}\n", wait=wait))
    assert done.ok, done.message


def test_the_mouse_clicks_in_a_dos_program(vm: Vm) -> None:
    _run(vm, "command.com", WaitSpec(window="MS-DOS", stable=2))
    vm.press("alt-ret")  # the full screen: a text mode
    vm.wait_for_text(">$")
    vm.wait(WaitSpec(stable=1))
    assert vm.perform(Step("edit\n", wait=WaitSpec(text="F1=Справка", stable=1))).ok
    opened = vm.perform(Step(click=Click("Файл"), wait=WaitSpec(text="Открыть", stable=1)))
    assert opened.ok, opened.message
    chosen = vm.perform(Step(click=Click("Открыть"), wait=WaitSpec(text="Папки:", stable=1)))
    assert chosen.ok, chosen.message
    inside = Step(click=Click(r"\.\. ", double=True), wait=WaitSpec(text=r"C:\\WINDOWS +█"))
    entered = vm.perform(inside)  # up from the folder of the desktop
    left = vm.text_screen()  # a second click is missed now and then: see TODOS.md
    assert entered.ok, "\n".join((entered.message, *(left.lines if left else ())))
    with pytest.raises(NotClickedError, match="nothing can be dragged"):
        vm.click(Click("Файлы:", drop=Drop("Папки:")))


def test_a_drag_with_ctrl_copies_and_the_wheel_scrolls(vm: Vm) -> None:
    file = "c:\\windows\\Рабочий стол\\list.txt"
    _run(vm, f'command /c dir c:\\windows>"{file}"', WaitSpec(text="^list$", stable=1))
    copied = Click("^list$", drop=Drop(at=(500, 300)), hold=("ctrl",))
    done = vm.perform(Step(click=copied, wait=WaitSpec(text="Копия list", stable=1)))
    assert done.ok, done.message
    vm.click("^list$")  # still there: it was not moved
    _run(vm, f'notepad "{file}"', WaitSpec(window="^list", stable=1))
    window = _window(vm)
    vm.move_to((window.x + window.width + 20, 590))  # not over it: the focus counts

    def shown() -> list[str]:  # without the clock
        screen = vm.read_screen()
        assert isinstance(screen, ScreenText)
        return [line.text for line in screen.lines if window.contains(line.region)]

    top = shown()
    assert len(top) > 10
    for notches in (3, -3):
        turned = vm.perform(Step(wheel=notches))
        assert turned.message.startswith("the screen changed"), turned.message
        assert (shown() == top) is (notches < 0)


def test_a_click_on_the_label_of_a_button_says_where_the_button_is(vm: Vm) -> None:
    _run(vm, "control desk.cpl", WaitSpec(window="^Свойства: Экран$", stable=1))
    shown = vm.perform(
        Step(click=Click("^Оформление$"), wait=WaitSpec(text="^Элемент:$", stable=1))
    )
    assert shown.ok, shown.message
    for other in ("^Элемент:$", "^Схема:$"):  # the label of a list
        assert "no part of a button" not in vm.perform(Step(click=Click(other))).message
    screen = vm.read_screen()
    assert isinstance(screen, ScreenText)
    label = next(line for line in screen.lines if line.text == "Цвет:")  # the letters have one too
    told = vm.perform(Step(click=Click(at=label.region.center))).message
    place = re.search(r"no part of a button; a button stands at (\d+),(\d+) below it$", told)
    assert place is not None, told
    button = Click(at=(int(place[1]), int(place[2])))
    opened = vm.perform(Step(click=button, wait=WaitSpec(text="^Другой", stable=1)))
    assert opened.ok, opened.message  # the colours to choose from


def test_a_small_change_is_not_told_as_the_answer(vm: Vm) -> None:
    """An icon that is chosen looks like a button drawn pressed: nobody can tell them apart."""
    vm.click("^Internet Explorer$")  # it is drawn anew too, far above the other
    vm.wait(WaitSpec(stable=2))
    chosen = vm.perform(Step(click=Click("^Корзина$")))
    assert "and only a little" in chosen.message
    assert DONE in chosen.message
    menu = vm.perform(Step(click=Click(at=(431, 257), button="right")))
    assert menu.message.startswith("the screen changed and came to rest; it differs in ")
    assert DONE not in menu.message
