"""Recipes on a real QEMU: the BIOS menu everywhere, Internet Explorer where Windows is."""

from __future__ import annotations

import functools
import http.server
import shutil
import threading
import time
import tomllib
from typing import TYPE_CHECKING

import pytest

from wintage import cli
from wintage.acting import Step, perform
from wintage.clicking import Click
from wintage.draft import draft
from wintage.journal import recording, step_fields
from wintage.playing import RecipeFailedError
from wintage.recipe import parse_recipe
from wintage.throwaway import ready_names
from wintage.waiting import WaitSpec
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from wintage.pytest_plugin import StartRun
    from wintage.vm import Vm
    from wintage.webproxy import WebProxy

pytest_plugins = ["wintage.pytest_plugin"]
pytestmark = pytest.mark.integration
INK = (0x33, 0x66, 0x99)  # no 16-bit mode shows it exactly
SLOW_S = 4  # a recipe that takes the page before for the new one ends sooner
LATE_S = 25  # a picture that comes long after the text of its page
MENU = """
about = "Open the boot menu"
params = ["title"]
[[step]]
until_text = "Press ESC"
[[step]]
keys = ["esc"]
until_text = "{title}"
fail_text = "No bootable device"
timeout = 5
"""


@pytest.fixture
def recipe(tmp_path: Path) -> Path:
    if shutil.which("qemu-system-i386") is None:
        pytest.skip("qemu-system-i386 is not installed")
    file = tmp_path / "menu.toml"
    file.write_text(MENU, encoding="utf-8")
    return file


def test_a_test_plays_a_recipe(wintage_run: StartRun, recipe: Path, tmp_path: Path) -> None:
    vm = wintage_run("bios-only")
    outcome = vm.play(recipe, title="Select boot device")
    assert outcome.changed is not None
    with pytest.raises(RecipeFailedError, match="step 2 of 2") as told:
        vm.play(recipe, title="Never there")
    assert "Select boot device" in str(told.value)
    assert (tmp_path / "menu-failed.png").is_file()


def test_steps_done_by_hand_become_a_recipe_that_plays(
    recipe: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shutil.copytree(default_root() / "machines", tmp_path / "machines")

    def wintage(*words: str) -> str:
        assert cli.main(["--root", str(tmp_path), *words]) == 0
        return capsys.readouterr().out

    try:
        wintage("up", "bios-only@a")
        wintage("wait", "bios-only@a", "Press ESC")
        wintage("key", "bios-only@a", "esc", "--change", "--stable", "0.5")
        drafted = wintage("draft", "bios-only@a")
        steps = parse_recipe("drafted", tomllib.loads(drafted), tmp_path).steps
        assert [step.keys for step in steps] == [(), ("esc",)]
        assert "Select boot device" in drafted
        recipe.write_text(drafted, encoding="utf-8")
        wintage("up", "bios-only@b")
        assert "played menu" in wintage("play", "bios-only@b", str(recipe))
    finally:
        for run in ("a", "b"):
            wintage("down", f"bios-only@{run}")
    assert not list((tmp_path / "var" / "bios-only" / "runs").iterdir())  # the journal too


FORM = """<title>Form</title><input name=who><p><input type=checkbox name=sure>
<p><input type=button value=Send onclick="out.innerText=who.value+' '+sure.checked">
<input type=button value=Warn onclick="alert('Look out')">
<p id=out>nothing yet<p style="position:absolute;left:370;top:150">under it"""


HEAVY = """<title>Heavy</title><body onload="end.innerText='all is there'"><p>first words
<script src="http://ads.test/x.js"></script><iframe src="http://ads.test/"></iframe>
<img src="http://ads.test/a.gif"><img src="/late.gif"><p id=end>not yet"""


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/late.gif":
            time.sleep(LATE_S)
        if self.path == "/slow.html":
            time.sleep(SLOW_S)
        if self.path == "/gone.html":  # so short that Internet Explorer shows its own page
            self.send_response(404)
            self.send_header("Content-Length", "4")
            self.end_headers()
            self.wfile.write(b"gone")
            return
        super().do_GET()

    def log_message(self, *_args: object) -> None:
        pass


@pytest.fixture
def site(tmp_path: Path) -> Iterator[str]:
    """Pages on this computer, one of them slow; the address a guest sees them at."""
    for name, title in (("one", "First (1+1)?"), ("two", "Second page"), ("slow", "page")):
        (tmp_path / f"{name}.html").write_text(f"<title>{title}</title>{name}", encoding="ascii")
    broken = "<html><head><title>Broken</title></head>\n<body><script>\nnothere.foo();\n</script>"
    (tmp_path / "broken.html").write_text(broken, encoding="ascii")
    rows = "".join(f"<p>Строка {at} <a href=/two.html>дальше {at}</a>" for at in range(99))
    kind = "<meta http-equiv=Content-Type content='text/html; charset=windows-1251'>"
    scroll = "<script>setTimeout('scrollTo(0,1500)',1500)</script>"
    long = f"{kind}<title>Long</title>{rows}{scroll}"
    (tmp_path / "long.html").write_text(long, encoding="cp1251")
    (tmp_path / "form.html").write_text(FORM, encoding="ascii")
    (tmp_path / "heavy.html").write_text(HEAVY, encoding="ascii")
    page = "<title>Ink</title><body bgcolor=#{:02x}{:02x}{:02x}>".format(*INK)
    (tmp_path / "ink.html").write_text(page, encoding="ascii")
    handler = functools.partial(_Quiet, directory=str(tmp_path))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://10.0.2.2:{server.server_port}"
        server.shutdown()


@pytest.fixture
def browser(wintage_run: StartRun) -> Vm:
    """Windows 98 with Internet Explorer open."""
    workspace = Workspace(default_root())
    base = workspace.paths(workspace.machine("win98se"))
    if "browser" not in ready_names(base) or not base.fonts.is_dir():
        pytest.skip("needs win98se with a ready point `browser` and its fonts")
    return wintage_run("win98se", ready="browser")


def test_a_page_has_the_colours_of_its_css(browser: Vm, site: str) -> None:
    browser.play("ie-open", url=f"{site}/ink.html", title="Ink")
    browser.wait(WaitSpec(stable=1, timeout=30))
    frame = browser.frame()
    at = 3 * (frame.width * (frame.height * 3 // 4) + frame.width // 4)  # the pointer is not there
    assert tuple(frame.pixels[at : at + 3]) == INK, "the point `browser` is not in True Color"


def test_a_proxy_gives_a_site_its_name_and_tells_script_errors(
    browser: Vm, wintage_proxy: WebProxy, site: str
) -> None:
    wintage_proxy.hosts["old.test"] = site.replace("http://10.0.2.2", "127.0.0.1")
    browser.play("ie-proxy", port=str(wintage_proxy.port))
    browser.play("ie-open", url="http://old.test/broken.html", title="Broken")
    error = wintage_proxy.wait_for_error()
    assert (error.page, error.file, error.line) == (*["http://old.test/broken.html"] * 2, 3)
    assert "nothere" in error.message
    assert [each.status for each in wintage_proxy.requests("/broken.html")] == [200]


def test_a_link_on_a_scrolled_page_is_found_by_its_text_and_clicked(
    browser: Vm, wintage_proxy: WebProxy, site: str
) -> None:
    wintage_proxy.hosts["old.test"] = site.replace("http://10.0.2.2", "127.0.0.1")
    browser.play("ie-proxy", port=str(wintage_proxy.port))
    browser.play("ie-open", url="http://old.test/long.html", title="Long")
    link = wintage_proxy.page.wait_for("дальше 4[0-9]")[0]
    line = next(each for each in wintage_proxy.page.pieces() if each.text == link.text)
    assert link.region.x > line.region.x, "the place is that of the whole line"
    browser.click(at=link.region.center)
    browser.wait(WaitSpec(window="^Second page", text="^two$", timeout=30))
    assert [piece.text for piece in wintage_proxy.page.pieces()] == ["two"]


def test_a_page_tells_its_text_before_it_is_complete(
    browser: Vm, wintage_proxy: WebProxy, site: str
) -> None:
    wintage_proxy.hosts["old.test"] = site.replace("http://10.0.2.2", "127.0.0.1")
    wintage_proxy.only = ("old.test",)
    browser.play("ie-proxy", port=str(wintage_proxy.port))
    browser.play("ie-open", url="http://old.test/heavy.html", title="Heavy")
    wintage_proxy.page.wait_for("^first words", timeout=LATE_S)
    assert not wintage_proxy.requests("/late.gif"), "told only with the last picture"
    browser.play("ie-loaded")
    assert wintage_proxy.requests("/late.gif"), "ended before the last picture"
    wintage_proxy.page.wait_for("^all is there$", timeout=2 * LATE_S)
    assert {each.status for each in wintage_proxy.requests("ads.test")} == {403}


def test_a_form_on_a_web_page_is_filled_in_by_what_the_screen_says(
    browser: Vm, wintage_proxy: WebProxy, site: str
) -> None:
    wintage_proxy.hosts["old.test"] = site.replace("http://10.0.2.2", "127.0.0.1")
    browser.play("ie-proxy", port=str(wintage_proxy.port))
    browser.play("ie-open", url="http://old.test/form.html", title="Form")
    browser.wait_for_text("^nothing yet$", timeout=30)
    browser.click(r"\[____\]")
    browser.type_text("bob")
    browser.click(r"^\[ \]$")
    browser.click("^Send$")
    browser.wait_for_text("^bob true$", timeout=30)
    browser.click("^Warn$")
    browser.wait(WaitSpec(text="Look out", stable=1, timeout=30))
    assert not browser.read_screen().contains("under"), "the message lies over it"
    browser.press("esc")
    browser.wait_for_text("^under it$", timeout=30)


def test_a_draft_waits_for_a_text_of_the_web_page(
    browser: Vm, wintage_proxy: WebProxy, site: str
) -> None:
    wintage_proxy.hosts["old.test"] = site.replace("http://10.0.2.2", "127.0.0.1")
    browser.play("ie-proxy", port=str(wintage_proxy.port))
    browser.play("ie-open", url="http://old.test/form.html", title="Form")
    browser.wait_for_text("^nothing yet$", timeout=30)
    for step in (Step(click=Click("^Send$")), Step(keys=("home",))):
        with recording(browser, step_fields(step)) as result:
            result.take(perform(browser, step))
        browser.wait_for_text("^ ?false$", timeout=30)  # told late: after the step
    drafted = draft("win98se@a", browser.machine, browser.paths)
    first = tomllib.loads(drafted)["step"][0]
    assert (first["click"], first["until_text"]) == ("^Send$", "false")


def test_internet_explorer_opens_pages(browser: Vm, site: str) -> None:
    vm = browser
    vm.play("ie-open", url=f"{site}/one.html", title="First (1+1)?")
    with pytest.raises(RecipeFailedError, match="FAILURE SEEN"):
        vm.play("ie-open", url="http://10.0.2.2:9/", title="Nobody listens there")
    with pytest.raises(RecipeFailedError, match="FAILURE SEEN"):
        vm.play("ie-open", url=f"{site}/gone.html", title="Nothing is there")
    vm.play("ie-open", url=f"{site}/two.html", title="Second page")  # the old failure is over
    vm.play("ie-open", url=f"{site}/slow.html", title="page")  # "Second page" is not it
    assert "page - Microsoft Internet Explorer" in vm.read_screen().text().splitlines()
