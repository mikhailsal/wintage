"""The arguments of the tools of ``wintage mcp``, and how a screen is returned to an agent."""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.carried import here
from wintage.clicking import FIELDS, Click
from wintage.fontfiles import FontsMissingError
from wintage.highlight import in_text, in_windows
from wintage.image import Region, crop, sheet
from wintage.mcp_server import JsonObject, text
from wintage.png import encode_png, read_png
from wintage.screentext import ScreenText
from wintage.targets import UsageError
from wintage.waiting import MachineStateError, WaitSpec, telling_loss
from wintage.win9x import WindowsUnreadError

if TYPE_CHECKING:
    from wintage.acting import Outcome
    from wintage.front import Front
    from wintage.png import RgbImage
    from wintage.vm import Vm
    from wintage.waiting import AnyScreen


def string(arguments: JsonObject, name: str) -> str | None:
    """Return a string argument, or None."""
    value = arguments.get(name)
    return None if value is None else str(value)


def number(arguments: JsonObject, name: str, default: float) -> float:
    """Return a number, or the default."""
    value = arguments.get(name, default)
    return float(value) if isinstance(value, (int, float)) else default


def strings(arguments: JsonObject, name: str) -> tuple[str, ...]:
    """Return a list of strings; a missing one is empty."""
    value = arguments.get(name)
    return tuple(str(item) for item in value) if isinstance(value, list) else ()


def _region(arguments: JsonObject, name: str) -> Region | None:
    value = string(arguments, name)
    return None if value is None else Region.parse(value)


def png_path(arguments: JsonObject, name: str) -> Path | None:
    """Return the picture an argument names; a UsageError if it is no full name of one."""
    value = string(arguments, name)
    if value is None:
        return None
    path = Path(value)
    if not path.is_absolute() or path.suffix.lower() != ".png" or "\0" in value:
        raise UsageError(f"{name} must be the absolute path of a .png file, not {value!r}")
    return path


def click_of(arguments: JsonObject) -> Click | None:
    """Build the click the arguments ask for, or None."""
    said: JsonObject = {name: string(arguments, name) for name in FIELDS}
    return Click.of({**said, "double": arguments.get("double")})


def wait_spec(arguments: JsonObject) -> WaitSpec | None:
    """Build the wait the arguments ask for, or None when they ask for none."""
    template = png_path(arguments, "until_image")
    said = {name: string(arguments, f"until_{name}") for name in ("text", "window", "highlighted")}
    change = arguments.get("until_change") is True
    stable = number(arguments, "stable", 0.0)
    region = _region(arguments, "region")
    fail_text = string(arguments, "fail_text")
    if (
        not any(each is not None for each in (*said.values(), template))
        and not change
        and stable <= 0
    ):
        if region is not None or fail_text is not None or "timeout" in arguments:
            raise UsageError(
                "region, timeout and fail_text need until_text, until_window, until_highlighted, "
                "until_image, until_change or stable"
            )
        return None
    return WaitSpec(
        text=said["text"],
        window=said["window"],
        highlighted=said["highlighted"],
        image=read_png(here(template)) if template else None,
        change=change,
        stable=stable,
        region=region,
        timeout=number(arguments, "timeout", 60.0),
        fail_text=fail_text,
        image_file=template,
    )


@dataclass(frozen=True)
class View:
    """What to return of the screen."""

    show: tuple[str, ...] | None  # None: the text, or the picture if there is none
    crop: Region | None
    save_to: Path | None
    active: bool = False  # only the text of the active window

    @classmethod
    def of(cls, arguments: JsonObject) -> View:
        """Read the options of a call."""
        show = strings(arguments, "show") if "show" in arguments else None
        save_to = png_path(arguments, "save_to")
        if save_to is not None and os.path.lexists(here(save_to)):
            raise UsageError(f"{save_to} exists already: give a new name")
        if save_to is not None and not here(save_to).parent.is_dir():
            raise UsageError(f"no folder {save_to.parent}")
        return cls(show, _region(arguments, "crop"), save_to, arguments.get("active") is True)

    def render(self, vm: Vm, outcome: Outcome) -> list[JsonObject]:
        """Return the outcome of a step as the content of a tool's result."""
        frame = outcome.frame
        if frame is None:
            return [text(outcome.message)]
        head = [outcome.message, f"screen: {frame.width}x{frame.height}"]
        if outcome.changed is not None:
            head.append(f"changed since the call began: {outcome.changed}")
        words, pictures = "", []
        part = _part(frame, self.crop)
        if part is None:  # the input may have changed the video mode; what it did matters more
            head.append(f"NO PICTURE of crop {self.crop}: it is outside this screen")
        if self.show is None or "text" in self.show:
            # what was read earlier may be gone, and the windows are those of now: all of it is told
            active = self.active and outcome.screen is None
            words, notes = _read(vm, frame, outcome.screen, active=active)
            head += notes
        earlier = (_part(each, self.crop) for each in outcome.frames[:-1])
        taken = [*(each for each in earlier if each), part] if part else []
        if (self.show is None and not words) or "image" in (self.show or ()):
            pictures += taken
        if "changes" in (self.show or ()) and outcome.changed is not None:
            pictures.append(crop(frame, outcome.changed))
        if self.save_to is not None:
            head.append(_save(sheet(taken), self.save_to) if taken else "NOT saved: no picture")
        said = "\n".join(head) + (f"\n{words}" if words else "")
        return [text(said), *(_image(picture) for picture in pictures)]


def _part(frame: RgbImage, region: Region | None) -> RgbImage | None:
    try:
        return crop(frame, region)
    except ValueError:
        return None


def _save(picture: RgbImage, path: Path) -> str:
    """Save to a new file. A failure is only told: the input is done, the screen matters more."""
    data = encode_png(picture)
    try:
        with here(path).open("xb") as file:  # never over another file, nor through a link
            try:
                file.write(data)
                file.flush()
            except OSError:  # a part of a picture would only be in the way
                if os.path.samestat(os.fstat(file.fileno()), here(path).lstat()):  # still this file
                    here(path).unlink()
                raise
    except OSError as error:
        return f"NOT saved: {error}"
    return f"saved: {path}"


def _read(
    vm: Vm, frame: RgbImage, screen: AnyScreen | None, *, active: bool
) -> tuple[str, list[str]]:
    """Return the text of the screen, which may have been read already, and lines about it."""
    try:
        with telling_loss():
            screen = screen or vm.read_screen(frame)
    except FontsMissingError as error:  # Windows tells its titles without them
        return "", [*_front(vm, frame)[1], f"no text: {error}"]
    except MachineStateError as error:  # what the step did is told anyway
        return "", [f"no text: {error}"]
    if isinstance(screen, ScreenText):
        return _windows(vm, frame, screen, active=active)
    words = screen.text()
    notes = [line.describe() for line in in_text(screen)]
    return words, [*notes, "text mode:" if words.strip() else "text mode, the screen is empty"]


def _windows(vm: Vm, frame: RgbImage, screen: ScreenText, *, active: bool) -> tuple[str, list[str]]:
    """Return the text of a graphics screen, and lines about its windows and the text."""
    where = "on the screen"
    front, notes = _front(vm, frame)
    if front is not None:
        notes += [line.describe() for line in in_windows(screen, front, frame)]
        if active:
            screen, where = front.part_of(screen), "in the active window"
    words = screen.listing()
    said = f"text {where}, each line after its x,y,w,h:" if words else f"no text {where}"
    return words, [*notes, said]


def _front(vm: Vm, frame: RgbImage) -> tuple[Front | None, list[str]]:
    """Return what is in front, and lines about it or about why it is not known."""
    try:
        with telling_loss():
            front = vm.front(frame)
    except (WindowsUnreadError, MachineStateError) as error:
        return None, [f"active window unknown: {error}"]
    return front, front.lines()


def _image(picture: RgbImage) -> JsonObject:
    data = base64.b64encode(encode_png(picture)).decode("ascii")
    return {"type": "image", "data": data, "mimeType": "image/png"}
