"""What the proxy changes in a page: plain links, and a script that reports script errors.

The script has to run in the browsers of 1997 to 2000 (Internet Explorer 4, Netscape 4): no
``getElementById``, no ``XMLHttpRequest``. It reports by asking for a picture whose address holds
the words. It returns false, so the browser also does what it always does with an error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import unquote_to_bytes, urlsplit

LONGEST_WORDS = 600  # each of three, escaped: Internet Explorer 5 takes 2083 in an address
_HTTPS = re.compile(  # but not as a value in the query of another address
    rb"([?&;][\w%.-]*=)?https://((?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]+)?)", re.IGNORECASE
)
_START = re.compile(  # all that may stand before the first thing in the head, and its tag
    rb"(?:\xef\xbb\xbf)?(?:\s+|<!--.*?-->|<\?[^>]*>|<!doctype[^>]*>|<html(?:\s[^>]*)?>)*"
    rb"(?:<head(?:\s[^>]*)?>)?",
    re.IGNORECASE | re.DOTALL,
)
_CUT = re.compile(r"%(?:u[0-9A-Fa-f]{0,3}|[0-9A-Fa-f]?)$")  # the last letter, cut in two
_UNICODE = re.compile(r"%u([0-9A-Fa-f]{4})")
_SCRIPT = """<script language="JavaScript">
var wintageSent=new Array();
window.onerror=function(m,u,l){{
var o=window.wintageOwn?1:0;window.wintageOwn=0;
if(wintageSent.length<20){{var i=new Image();wintageSent[wintageSent.length]=i;
i.src="http://{host}/error?n="+wintageSent.length+"&t="+new Date().getTime()+"&l="+l+"&o="+o
+"&m="+escape(m).substring(0,{longest})+"&u="+escape(u).substring(0,{longest})
+"&p="+escape(location.href).substring(0,{longest});}}
return o==1;}}
</script>"""


@dataclass(frozen=True)
class ScriptError:
    """An error in a script of a page, in the browser's own words."""

    page: str
    file: str
    line: int
    message: str
    own: bool = False  # in the script that the proxy has put there

    def __str__(self) -> str:
        """Return one line for a log."""
        where = self.file if self.file == self.page else f"{self.file} on {self.page}"
        if self.own:
            where = f"of wintage itself on {self.page}"
        return f"SCRIPT ERROR {where}, line {self.line}: {self.message}"


def plain_links(text: bytes) -> tuple[bytes, list[str]]:
    """Turn ``https://`` into ``http://``; also return the hosts that were linked so."""
    hosts: list[str] = []

    def plain(found: re.Match[bytes]) -> bytes:
        if found[1]:
            return found[0]
        hosts.append(found[2].decode("ascii"))
        return b"http://" + found[2]

    return _HTTPS.sub(plain, text), hosts


def with_reporter(page: bytes, host: str, more: str = "") -> bytes:
    """Put the reporting script before every other one, and ``more`` after it.

    The browser tells an error in a script from the net as one of the page. So a script of ours has
    ``wintageOwn`` set while it runs, and its errors bring up no message over the page.

    It is all on one line, so the lines of the page keep the numbers that errors are told with.
    """
    script = _SCRIPT.format(host=host, longest=LONGEST_WORDS).replace("\n", "")
    start = _START.match(page)
    at = start.end() if start else 0
    script += more
    return page[:at] + script.encode("ascii") + page[at:]


def read_report(url: str) -> ScriptError | None:
    """Read what the script sent; None if it is something else."""
    parts = urlsplit(url)
    if parts.path != "/error":
        return None
    words = dict(pair.partition("=")[::2] for pair in parts.query.split("&"))
    line = words.get("l", "")
    return ScriptError(
        page=unescape(words.get("p", "")),
        file=unescape(words.get("u", "")),
        line=int(line) if line.isdecimal() else 0,
        message=unescape(words.get("m", "")),
        own=words.get("o") == "1",
    )


def unescape(text: str) -> str:
    """Undo JavaScript's ``escape``: %uXXXX, and %XX for the letters of Latin-1."""
    whole = _UNICODE.sub(lambda found: chr(int(found[1], 16)), _CUT.sub("", text))
    whole = re.sub(
        r"(?:%[0-9A-Fa-f]{2})+", lambda f: unquote_to_bytes(f[0]).decode("latin-1"), whole
    )
    return whole.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
