"""Opening the Start menu of a real Windows 98."""

from __future__ import annotations

from typing import TYPE_CHECKING

from wintage.waiting import WaitTimeoutError

if TYPE_CHECKING:
    from wintage.vm import Vm
    from wintage.waiting import AnyScreen

LAST = "Завершение работы"  # Windows draws a menu from the top down, a look may come half-way


def open_start(vm: Vm) -> AnyScreen:
    """Press Ctrl+Esc, once more if it was lost, and return the screen with the whole menu.

    A busy computer loses it at times (TODOS.md, "Combinations that Windows loses").
    """
    vm.press("ctrl-esc")
    try:
        return vm.wait_for_text(LAST, timeout=15)
    except WaitTimeoutError:
        vm.press("ctrl-esc")
        return vm.wait_for_text(LAST, timeout=60)
