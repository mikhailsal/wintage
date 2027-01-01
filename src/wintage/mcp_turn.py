"""The arguments of the tool ``turn`` of ``wintage mcp``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from wintage.acting import Step
from wintage.mcp_view import strings
from wintage.turns import MOST_FRAMES, Turn

if TYPE_CHECKING:
    from wintage.mcp_server import JsonObject

TURN: dict[str, JsonObject] = {
    "moves": {
        "type": "array",
        "items": {"type": "string"},
        "description": "What to do, one after another, by keys or by the mouse, each with its "
        'seconds (0.1 without them). Keys: "up:0.5", "left-up:0.2" (both at once), ":0.3" (nothing '
        'pressed). Mouse, at pixels of the picture: "click@300,200", "right-click@300,200", '
        '"double-click@300,200", "shift-click@300,200", "move@799,300:1" (only point, as at the '
        'edge of a map to scroll it), "drag@100,100..300,250:0.5" (a frame around units; '
        '"..+200,+150" is so far from the start), "click:0.5" (where the pointer is). A game that '
        'aims by the mouse: "aim@+40,0" moves it by 40 of its units, "w-click-aim@+40,-5:0.3" with '
        "a key and a button down. Without moves the machine only stops where it is",
    },
    "frames": {
        "type": "integer",
        "minimum": 1,
        "maximum": MOST_FRAMES,
        "description": "Return so many pictures, evenly over the turn: to see how something moves. "
        "The last one is of the end",
    },
    "go_on": {
        "type": "boolean",
        "description": "Then let the machine run on by itself: the game is over",
    },
}
ABOUT = (
    "Play a game in turns, by keys or mouse: the machine runs only for the moves, then it stands "
    "still, its clock too, until the next turn. So take all the time you need to look at the "
    "picture. Use it instead of `act` for all that goes on without you. Returns the picture of "
    "the end; no text unless `show` asks for it. TURN BROKEN OFF: the mouse could not do its part, "
    "or pressed beside the place; the moves after it were not made."
)


def turn_step(arguments: JsonObject) -> Step:
    """Return the turn the arguments ask for."""
    frames = arguments.get("frames", 1)
    count = frames if isinstance(frames, int) else 1
    return Step(turn=Turn(strings(arguments, "moves"), count, arguments.get("go_on") is True))
