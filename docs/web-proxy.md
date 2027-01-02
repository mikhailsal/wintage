# A web proxy for old browsers

`wintage proxy` stands between the browser in a guest and the web. It listens on 127.0.0.1 only;
the guest sees that as 10.0.2.2.

```sh
uv run wintage proxy --host site.ru=127.0.0.1:8000       # runs until Ctrl+C; [--only site.ru]
uv run wintage up win98se@try1 --ready browser
uv run wintage play win98se@try1 ie-proxy port=8118      # tell Internet Explorer, once a run
uv run wintage play win98se@try1 ie-open url=http://site.ru/ title=Home
```

What it prints:

```
proxy for the guest's browser: 10.0.2.2:8118
200 GET http://site.ru/ text/html 187 bytes 0.03 s | from 127.0.0.1:8000
SCRIPT ERROR http://site.ru/, line 5: 'nothere' - определение отсутствует
```

## What it does

- **Names.** `--host site.ru=127.0.0.1:8000` (more than once) sends requests for a site to a server
  under test. The server gets the name asked for as `Host`.
- **HTTPS sites.** Open them as `http://`. Where the site redirects to `https://`, the proxy goes there
  itself, checks the certificate as usual, and turns the `https://` links in pages and style sheets
  into `http://`. From then on that site is asked over HTTPS for everything, and so is a site that was
  linked to with `https://`. It takes `Secure` off cookies, or the browser would drop them. A site from
  `--host` is always asked over plain HTTP; if it answers only "go to https://", the page is an error.
- **Other sites.** With `--only site.ru` (more than once) the browser gets that site, what is under it
  (`www.site.ru`) and those of `--host`, and an empty 403 for all others, `left out` in the log. An old browser chews
  on today's counters, videos and advertisements for a minute, and a test should not hang on them.
- **Script errors.** An old browser says only "Error on page". The proxy puts a small script first
  into every HTML page; it reports errors with the page, the file, the line and the browser's own
  words. The lines keep their numbers. The browser still shows the error in its own way.
  `--unchanged` leaves the script out (links are changed all the same). A page that sets `window.onerror` itself reports nothing.
- **The text of the page** and where on the screen each word is: next section. `--unchanged` leaves that out too.
- **A log**: each request with its status, type, size, time and cookies. A page out of the
  browser's cache makes no request.

If a site cannot be reached, the browser gets a page titled "HTTP 502 ...", which the recipe `ie-open`
takes for a failure.

## The text of a page

Web pages are drawn in many TrueType fonts and sizes, of which few are read off the screen
([fonts.md](fonts.md)). But Internet Explorer itself knows its words and their places, and a second script in each page tells them to the proxy.

### As a part of the screen

The recipe `ie-proxy` also writes down for the run which proxy its browser goes through (`page_port` in a recipe
of your own, docs/recipes.md). From then on the lines of the page stand among those of the screen, for every
command, for recipes, tests and MCP:

```sh
uv run wintage play win98se@try1 ie-proxy port=8118
uv run wintage play win98se@try1 ie-open url=http://site.ru/ title=Home
uv run wintage click win98se@try1 "^Log in$" --text "Your name"    # a link; then a text of the next page
uv run wintage click win98se@try1 "\[____\]"                       # the only empty field
```

- A field shows what is in it, an empty one `[____]`; a checkbox is `[x]` or `[ ]`, a radio button `(*)` or `( )`,
  a password stars, a picture its `alt` or, if it is a link, the name of its file.
- A line counts only where the window on top has the title of the page: a message, a menu or an open list
  hides what is under it, and a page of the browser's own ("cannot be displayed") hides the page before.
- A page tells of a change up to 1-3 s after it, and later while it still loads (below). A wait for a text that the page before had too is done at once:
  take one that only the new page has. Two pages with the same title cannot be told apart in that time.
- A page that is scrolled says so within half a second, and its new places when it knows them. A click on a text of
  a page asks twice, 1 s apart, and waits for them. What has moved with no change of the page's height, by a script
  for one, may be told only 5 s later, or later still on a long page.
- The letters are the real ones: a Latin "C" does not match a Cyrillic one, as it does in text read off the screen
  (but it does in a pattern that goes over lines of both kinds).
- With the proxy stopped, the screen is read as before, without the page. A ready point keeps the port.
  So does a run that is shut down and started again: the browser has the setting on the disk. Do not play `ie-proxy` again then.
- The journal of a run keeps these texts beside its pictures, and `wintage draft` suggests one that was new on the page
  before anything else: it comes after the title of the window.

### From the proxy itself

Ask the running proxy from another terminal; it does not matter then what lies over the browser:

```sh
uv run wintage page                        # all that is to be seen: x,y,w,h <tab> kind <tab> text
uv run wintage page "Log in"               # waits for it: x,y to click <tab> the whole line
uv run wintage click win98se@try1 --at 151,186
```

- The kinds are `text` (a line), `picture` (its `alt`, or the file's name if it is a link), `select` (what is
  chosen) and the types of form fields: `text`, `submit`, `checkbox`, ... with what is in them (`on` or
  `off` for a checkbox or a radio button; stars for a password).
- Only what is to be seen is told: scroll, and the answer changes. After a change of the page it takes about
  1-3 s to come, so do not take the first answer after a click for the new page: give `wintage page` a text that
  only the new one has. It waits `--timeout` seconds (30) and then exits with 3.
- The proxy knows one browser window: the page that began to load last, with its frames. Two guests at one proxy take turns: start a proxy for each (`--port`).
- A page begins to tell while it loads, and a long one tells every 3 s what it has found so far: a line may be missing at
  first. But Internet Explorer runs no scripts while it waits for one from the net or is busy with a large page: then the
  text comes when that is over. `--only` helps most.
- The words go to `/wintage.invalid/page` on the page's own site; the proxy keeps them, and the site is not asked.
- A page looks at itself twice a second for new text (while it loads, 3 s after the last look has ended), and every 5 s (less often on a long page) for text that has only moved. While it scrolls
  it tells nothing.
- Out of sight, the script skips 20 words at a time: a few words put on the screen by `position` in the middle of a long
  text that is out of sight may be missing. Text cut off by the edge of a frame or hidden under another element is
  told as if it could be seen. A line is told up to 1000 letters.
- A page that has no script of the proxy's in it (compressed, UTF-16, plain text, a picture, a page of the browser's
  own) tells nothing: `wintage page` goes on with the text of the page before. Internet Explorer 5 and 5.5 only: older ones and
  Netscape do not know the place of a word.

## In a test

```python
def test_home_page(wintage_run, wintage_proxy):
    wintage_proxy.hosts["site.ru"] = "127.0.0.1:8000"
    vm = wintage_run("win98se", ready="browser")
    vm.play("ie-proxy", port=str(wintage_proxy.port))
    vm.play("ie-open", url="http://site.ru/", title="Home")
    vm.play("ie-loaded")  # with all pictures
    assert not wintage_proxy.errors
    vm.wait_for_text("Log in")
    vm.click("Log in")
```

`ie-open` ends when the title shows; the pictures, the scripts and their errors come after that. So
play `ie-loaded`, or wait for something that comes last (`wait_for_request("/last-picture.gif")`), before you say that there was no error, and use
`wait_for_error()` for one that should come. `log`, `errors` and `requests(part)` tell what is there now. Outside pytest: `with WebProxy({"site.ru": "127.0.0.1:8000"}) as proxy:`.

## What it does not do

- An address with `https://` that a script puts together, or that is typed, is refused (501 for
  `CONNECT` in the log).
- `https://` is changed wherever it stands in a page, also in its text, in scripts and in the values of
  forms; only an address in the query of another one is left alone. Compressed pages, pages in UTF-16,
  scripts in files of their own and everything else are passed on as they are.
- A script or a style sheet in a form an old browser does not know stays as it is.
- The whole answer is read before it goes on to the browser: no streams, 64 MB at most.
