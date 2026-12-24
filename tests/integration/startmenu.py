"""Opening the Start menu of a real Windows 98."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from wintage.vm import Vm
    from wintage.waiting import AnyScreen

LAST = "Завершение работы"  # Windows draws a menu from the top down, a look may come half-way


def open_start(vm: Vm) -> AnyScreen:
    """Press Ctrl+Esc and return the screen with the whole menu.

    Once only: the menu may be seconds late, and a second press would close it.
    """
    vm.press("ctrl-esc")
    return vm.wait_for_text(LAST, timeout=60)
