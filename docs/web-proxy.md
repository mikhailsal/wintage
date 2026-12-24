# A web proxy for old browsers

`wintage proxy` stands between the browser in a guest and the web. It listens on 127.0.0.1 only;
the guest sees that as 10.0.2.2.

```sh
uv run wintage proxy --host site.ru=127.0.0.1:8000       # runs until Ctrl+C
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
- **Script errors.** An old browser says only "Error on page". The proxy puts a small script first
  into every HTML page; it reports errors with the page, the file, the line and the browser's own
  words. The lines keep their numbers. The browser still shows the error in its own way.
  `--unchanged` leaves the script out (links are changed all the same). A page that sets `window.onerror` itself reports nothing.
- **A log**: each request with its status, type, size, time and cookies. A page out of the
  browser's cache makes no request.

If a site cannot be reached, the browser gets a page titled "HTTP 502 ...", which the recipe `ie-open`
takes for a failure.

## In a test

```python
def test_home_page(wintage_run, wintage_proxy):
    wintage_proxy.hosts["site.ru"] = "127.0.0.1:8000"
    vm = wintage_run("win98se", ready="browser")
    vm.play("ie-proxy", port=str(wintage_proxy.port))
    vm.play("ie-open", url="http://site.ru/", title="Home")
    assert wintage_proxy.wait_for_request("/last-picture.gif").status == 200
    assert not wintage_proxy.errors
```

`ie-open` ends when the title shows; the pictures, the scripts and their errors come after that. So
wait for something that comes last before you say that there was no error, and use
`wait_for_error()` for one that should come. `log`, `errors` and `requests(part)` tell what is there now. Outside pytest: `with WebProxy({"site.ru": "127.0.0.1:8000"}) as proxy:`.

## What it does not do

- An address with `https://` that a script puts together, or that is typed, is refused (501 for
  `CONNECT` in the log).
- `https://` is changed wherever it stands in a page, also in its text, in scripts and in the values of
  forms; only an address in the query of another one is left alone. Compressed pages, pages in UTF-16,
  scripts in files of their own and everything else are passed on as they are.
- A script or a style sheet in a form an old browser does not know stays as it is.
- The whole answer is read before it goes on to the browser: no streams, 64 MB at most.
