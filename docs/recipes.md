# Recipes

A recipe is a sequence of steps with a machine, written down once and played by a person, a test
or an AI agent. Each step clicks, types or presses something and then waits for what should come of it.

## Play one

```sh
uv run wintage machines                                  # also lists the recipes of each machine
uv run wintage up win98se@try1 --ready browser
uv run wintage play win98se@try1 ie-open url=http://10.0.2.2:8000/ title=Home
uv run wintage play win98se@try1 path/to/own.toml        # a file of your own project
```

In a test (the fixture is in `wintage.pytest_plugin`):

```python
def test_home_page(wintage_run):
    vm = wintage_run("win98se", ready="browser")
    vm.play("ie-open", url="http://10.0.2.2:8000/", title="Home")
```

`ie-open` ends when the title of the page shows, `ie-loaded` when the browser says that all of the page
is there. To wait for a still screen does not do for that: the sign of the browser turns while it loads.

An AI agent has the MCP tool `play` with `recipe` (a name or an absolute path) and `params`.

The first step that fails ends the recipe. The command prints the number of the step, what it
waited for and the text on the screen, saves a picture (`--shot`, or `tmp/<recipe>-failed.png` in
the machine's folder under `var/`) and exits with 5. In a test this is a `RecipeFailedError`, and
the picture goes to the test's `tmp_path`. The machine stays on, so you can look at it. Wrong
parameters and mistakes in the file are refused before the machine is touched.

## Where they live

- `recipes/<machine>/` in this repository: what any project may need of that machine.
- A consumer's own repository: everything about its site or program.

## The format

```toml
about = "Open a page in the Internet Explorer that is in front"
params = ["url", "title"]

[[step]]
keys = ["ctrl-o"]
until_text = "Открыть:"

[[step]]
type = "{url}\n"
until_text = "^{title} - Microsoft Internet Explorer"
fail_text = "^Сервер не найден"
timeout = 90
```

| Field | Meaning |
|---|---|
| `click` | a regular expression: click on the text it matches on the screen, before the rest |
| `click_at` | `"x,y"`: or click at this place, in pixels |
| `drop` | a regular expression: hold the button from the place of the click to this text, and let go there |
| `drop_at` | `"x,y"`: or let go at this place; `"+100,-20"`: or so far from the start |
| `button`, `double` | `"right"` for the right button, `"none"` to point and press nothing; `true` for a double click |
| `hold` | `"ctrl"`, `"shift"` or `"ctrl-shift"`: keys that are down during the click or the drag |
| `wheel` | notches of the mouse wheel after the click: `3` down, `-3` up |
| `type` | text to type, Latin or Russian; `\n` is Enter. The keyboard layout is changed as the letters need it |
| `keys` | combinations to press after the text, one after another; `alt-ф` is the hot key of a Russian menu |
| `hold_seconds` | how long each of the `keys` stays down, 60 at most; without it they are only pressed |
| `until_text` | a regular expression that must show |
| `until_window` | a regular expression that must match the title of the active window (Windows 95 and 98) |
| `until_highlighted` | a regular expression that must match a highlighted line of a menu or a list; in a graphics mode only the active window and its menus are looked at |
| `until_image` | a PNG next to the recipe that must show exactly (never one of Windows in git) |
| `until_change` | `true`: the screen must change, against what it was before the keys; for a click, against what it was with the pointer already there and the item under it lit up. A button drawn pressed counts: better wait for what the new screen has |
| `stable` | seconds without a change; alone, or after what is above |
| `region` | `"x,y,w,h"`: the part of the picture to look at (for `until_image`, `until_change` and `stable`) |
| `fail_text` | a regular expression that means failure: the step ends at once |
| `timeout` | seconds, 60 by default |

A step may instead be a turn of a game: `turn = ["left-up:0.5", ":0.2", "click@300,200"]` lets the machine run only for
these moves (keys and seconds; `:0.2` presses nothing, a key with no time is down for 0.1 s; `wintage turn -h` has
those of the mouse), and then it stands still until the next step. A pointer that cannot be led fails the step. Such a step takes no other field but `go_on = true`, after which the machine runs on, and it
needs nothing to wait for: the guest's own time is what counts. A step that waits lets the machine run meanwhile.

Beside `about` and `params`, `page_port = "{port}"` says that after this recipe the browser goes through the
`wintage proxy` at this port. The machine keeps it, and the text of web pages is then a part of the text
on the screen, for `click` and `until_text` too ([web-proxy.md](web-proxy.md)). Only a recipe that sets up a browser needs it.

`click` wants one place: a text that is not there, or is in several places, fails the step
(`NOT CLICKED`) before anything is typed. Of several places, one where the text is the whole line
wins: `Open` over `Open with`. If that does not settle it, the places in the active window alone
are judged in the same way (Windows 95 and 98). An icon opens with `double = true`. The text of `drop`
is chosen by the same rules, before the button goes down. If a step fails and its message says that the
text is `no part of a button`, use `click_at` with the place it names.

`until_text`, `until_window` and `until_highlighted` go together: all of them must hold at the same
moment. `until_image` and `until_change` go with none of the others.

Every step but a turn needs something to wait for, and an unknown field is an error. `{name}` is a parameter.
In a pattern its value is searched for as plain text, so a title may hold `?` or `(`; an
empty one is refused there, for it is on every screen. For a brace with a word in it write
`{{name}}`.

There are no conditions, no loops and no recipe inside a recipe. When you need them, write Python
and call `vm.play` from it.

## Choose what to wait for

- Take a text that was **not** on the screen before the step. Text comes from all windows, so an
  old one behind the new window proves nothing.
- A pattern also matches inside a longer text: `Home` is found in "My Home", `^Home$` only as a
  whole line. `^` and `$` are the ends of a line in every pattern; those of the whole screen are
  `\A` and `\Z`.
- Is it a window you wait for? `until_window` knows the active one from those behind it, and takes
  the title as Windows keeps it: the whole of it, also when the title bar cuts it, with its real
  letters (a Latin "C" is not a Cyrillic one there). A window is active before it is drawn: add
  `stable = 1` or an `until_text` if the next step needs what is in it.
- Do you walk a menu or a list with the arrow keys? Wait for the line with `until_highlighted`: its
  text is on the screen before the choice comes to it. Each line is matched on its own, so `^` and
  `$` are its ends. In graphics modes only the standard colours of Windows are known.
- Windows draws a menu or a window from the top down. Wait for the last thing drawn, or add
  `stable = 1`.
- Give `fail_text` where you know what failure looks like: a dead server is told in seconds, not
  after the timeout. A failure text left on the screen from before the step does not count until
  it has gone away and come again; another text that the same `fail_text` matches counts at once.
  The answer shows the screen on which the failure was seen, even if it has closed since.
- `fail_text` needs a screen that can be read. If the wait ends on a graphics screen without fonts
  (`wintage fonts` takes them from the machine), the step fails and says so (`SCREEN NOT READ`).

## Draft one from what you did by hand

Everything done with a throwaway run is kept in its journal: the input, the waits, and the screen
before and after. So do it once by hand, then:

```sh
uv run wintage draft win98se@try1 > my-recipe.toml
```

(the MCP tool is `draft`). Where a step waited for stillness or for nothing, the draft suggests the
window that has become active, the line that an arrow key has highlighted, or a text that was new on
the screen, and lists other texts. If the browser goes through the [proxy](web-proxy.md), a new text
of the web page comes first. A look that followed a step becomes the step's wait, and the step keeps its own `fail_text` and `stable`; two
waits that do not fit into one step stay two steps. Check each step, put `{name}` in place of what
changes, and play the recipe on a fresh run.

**The journal keeps everything that is typed, passwords and keys too**, as plain text in
`var/<machine>/runs/<run>/journal/`. Do not type secrets in a run you mean to draft from, and read
a draft before you commit it. `wintage down` deletes the journal with the run; `wintage ready` does
not carry it into the ready point. A base machine has no journal, and what a Python program does with a
`Vm`, `Vm.play` too, is not written down.
