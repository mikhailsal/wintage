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
        "description": 'Keys and for how many seconds they are down, one after another: "up:0.5", '
        '"left-up:0.2" (both at once), "ctrl" (0.1 s), ":0.3" (nothing pressed). Without moves '
        "the machine only stops where it is",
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
    "Play a game in turns: the machine runs only while the keys of the moves are down, then it "
    "stands still, its clock too, until the next turn. So take all the time you need to look at "
    "the picture. Returns the picture of the end; no text unless `show` asks for it."
)


def turn_step(arguments: JsonObject) -> Step:
    """Return the turn the arguments ask for."""
    frames = arguments.get("frames", 1)
    count = frames if isinstance(frames, int) else 1
    return Step(turn=Turn(strings(arguments, "moves"), count, arguments.get("go_on") is True))
