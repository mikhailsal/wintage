# Recipes

A recipe is a sequence of steps with a machine, written down once and played by a person, a test
or an AI agent. Each step types or presses something and then waits for what should come of it.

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
until_text = "{title} - Microsoft Internet Explorer"
fail_text = "Сервер не найден"
timeout = 90
```

| Field | Meaning |
|---|---|
| `type` | text to type (US layout; `\n` is Enter) |
| `keys` | combinations to press after the text, one after another |
| `until_text` | a regular expression that must show |
| `until_image` | a PNG next to the recipe that must show exactly (never one of Windows in git) |
| `until_change` | `true`: the screen must change |
| `stable` | seconds without a change; alone, or after one of the three above |
| `region` | `"x,y,w,h"`: the part of the picture to look at (not for text) |
| `fail_text` | a regular expression that means failure: the step ends at once |
| `timeout` | seconds, 60 by default |

Every step needs something to wait for, and an unknown field is an error. `{name}` is a parameter.
In a pattern its value is searched for as plain text, so a title may hold `?` or `(`. For a brace
with a word in it write `{{name}}`.

There are no conditions, no loops and no recipe inside a recipe. When you need them, write Python
and call `vm.play` from it.

## Choose what to wait for

- Take a text that was **not** on the screen before the step. Text comes from all windows, so an
  old one behind the new window proves nothing.
- Windows draws a menu or a window from the top down. Wait for the last thing drawn, or add
  `stable = 1`.
- Give `fail_text` where you know what failure looks like: a dead server is told in seconds, not
  after the timeout. A failure text left on the screen from before the step does not count until
  it has gone away and come again.

## Draft one from what you did by hand

Everything done with a throwaway run is kept in its journal: the input, the waits, and the screen
before and after. So do it once by hand, then:

```sh
uv run wintage draft win98se@try1 > my-recipe.toml
```

(the MCP tool is `draft`). Where a step waited for stillness or for nothing, the draft suggests a
text that was new on the screen and lists others. Check each step, put `{name}` in place of what
changes, and play the recipe on a fresh run.

**The journal keeps everything that is typed, passwords and keys too**, as plain text in
`var/<machine>/runs/<run>/journal/`. Do not type secrets in a run you mean to draft from, and read
a draft before you commit it. `wintage down` deletes the journal with the run; `wintage ready` does
not carry it into the ready point. A base machine has no journal.
