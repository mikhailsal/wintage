"""The text of the web page in the guest's browser, and where on the screen each piece of it is.

Pages are drawn with TrueType fonts, which nothing here can read off the screen. But Internet
Explorer 5 and later knows where it has drawn each word. So the proxy adds a script to every page
that tells the visible words, form fields and pictures, each time what is to be seen changes. It
asks for pictures whose addresses hold the words, in several parts if there are many.

The script works in small portions, so that a slow machine stays usable meanwhile. Browsers that
do not know a word's place (Netscape, Internet Explorer 4) say nothing.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import asdict, dataclass, replace
from typing import Any, TypeVar
from urllib.parse import parse_qs, urlsplit

from wintage.image import Region
from wintage.matching import spans_in
from wintage.pagefix import unescape

_T = TypeVar("_T")

SCRIPT_PATH = "/page.js"
TOLD_PATH = "/page"
ASK = "/page?"  # with no host: what `wintage page` asks
WHOLE = ASK + "whole=1"  # all that is known, for a program
MOST_PARTS = 400  # about half a megabyte
_FIELDS = (6, 7)  # of a line that tells one piece: its kind, its place, its text and its words
_HEAD_FIELDS = 6
_MARK = re.compile(r"\d{1,15}\.\d{1,6}")
ANSWERS = "X-Wintage"  # the header by which `wintage page` knows that it asked a proxy of ours
NOT_FOUND = 408  # the status of an answer to `wintage page`: it was waited for in vain
# No `try`: IE 4 takes it for a mistake. A range's `boundingTop` is wrong in IE 5 on a scrolled
# page (the scrolling is taken off twice), its `getBoundingClientRect()` is right, but for a range
# over several cells of a table it is that of the whole table: so only single words are asked.
SCRIPT = """
var wintage={start:wintageStart+"."+Math.floor(Math.random()*1e6),
count:0,walk:0,walking:false,seen:null,told:"",sent:0,lie:null,moved:false,pictures:new Array()};
function wintageLook(){
var w=wintage,b=document.body,d=document,t=new Date().getTime(),all,i;
if(w.walking&&t-w.busy<5000)return;
if(w.walking){w.walking=false;w.seen=null;}
if(!b||d.readyState=="loading")return;
var now=[d.title,wintagePlace(),b.scrollHeight,wintageFields(false),b.innerText].join("|"),
lie=wintageLie();
if(now==w.seen&&t<w.again)return;
if(w.lie!=null&&lie!=w.lie)wintageMoved();
w.lie=lie;
w.seen=now;w.place=wintagePlace();w.width=b.clientWidth;w.height=b.clientHeight;w.line=null;
w.rows=[["page",top==self?1:0,screenLeft,screenTop,wintageClean(d.title),
location.href].join("\\t")];
w.steps=0;w.lists=new Array();
all=d.all.tags("SELECT");
for(i=0;i<all.length;i++)w.lists[i]=all[i].getBoundingClientRect();
w.range=b.createTextRange?b.createTextRange():null;
if(w.range)w.range.collapse(true);
w.walk++;w.walking=true;w.began=w.busy=t;
setTimeout("wintageWalk("+w.walk+")",10);}
function wintagePlace(){
var b=document.body;
return [screenLeft,screenTop,b.clientWidth,b.clientHeight,b.scrollLeft,b.scrollTop].join("|");}
function wintageLie(){return wintagePlace()+"|"+document.body.scrollHeight;}
function wintageMoved(){
var w=wintage;
if(w.moved)return;
w.moved=true;w.note=new Image();
w.note.src="http://{host}/page?s="+w.start+"&n="+(w.count+1)+"&moved=1";}
function wintageClean(s){return String(s).substring(0,1000).replace(/[\\r\\n\\t]/g," ");}
function wintageRow(kind,left,top,right,bottom,text){
var w=wintage;
left=Math.max(left,screenLeft);top=Math.max(top,0);
right=Math.min(right,w.width+screenLeft);bottom=Math.min(bottom,w.height);
if(right-left<1||bottom-top<1)return "";
return [kind,left,top+screenTop,right-left,bottom-top,wintageClean(text)].join("\\t");}
function wintageHidden(p){return p.bottom<=0?-1:p.top>=wintage.height?1:0;}
function wintageUnseen(e){
while(e&&e.currentStyle&&e.currentStyle.visibility=="inherit")e=e.parentElement;
return e&&e.currentStyle&&e.currentStyle.visibility=="hidden";}
function wintageEnd(){
var w=wintage,l=w.line,row;
if(l&&/[^\\s\\xA0]/.test(l.text)){
row=wintageRow("text",l.left,l.top,l.right,l.bottom,l.text);
if(row)w.rows[w.rows.length]=row+"\\t"+l.words;}
w.line=null;}
function wintageWord(word,p){
var w=wintage,l=w.line,text=word.text,x=p.left,y=p.top,right=p.right,end=p.bottom,
middle=(y+end)/2,i,q;
if(right<=x||right<=0||x>=w.width||!text||wintageUnseen(word.parentElement()))return;
for(i=0;i<w.lists.length;i++){
q=w.lists[i];if(q.left>=x&&q.right<=right+2&&q.top<end&&q.bottom>y)return;}
x+=screenLeft;right+=screenLeft;
if(l&&Math.abs(x-l.right)<4&&middle>l.top&&middle<l.bottom){
l.words+=","+l.text.length+","+x;
l.right=right;l.top=Math.min(l.top,y);l.bottom=Math.max(l.bottom,end);l.text+=text;}
else{wintageEnd();w.line={left:x,top:y,right:right,bottom:end,text:text,words:"0,"+x};}}
function wintageWalk(walk){
var w=wintage,r=w.range,until=new Date().getTime()+60,word,place,far,side;
if(walk!=w.walk)return;
if(!document.body||wintagePlace()!=w.place){w.walking=false;w.seen=null;wintageMoved();return;}
if(wintageLie()!=w.lie)wintageMoved();
while(r&&new Date().getTime()<until){
word=r.duplicate();word.expand("word");place=word.getBoundingClientRect();
side=wintageHidden(place);
if(!side)wintageWord(word,place);
if(side&&w.steps<1){
far=r.duplicate();w.steps=20;
if(far.move("word",20)==20){
word=far.duplicate();word.expand("word");
if(wintageHidden(word.getBoundingClientRect())==side){r=w.range=far;w.steps=0;continue;}}}
w.steps--;
if(!r.move("word",1))r=null;}
w.busy=new Date().getTime();
if(r){setTimeout("wintageWalk("+walk+")",20);return;}
wintageEnd();
word=w.rows.join("\\n")+wintageFields(true);
w.walking=false;w.again=w.busy+Math.max(5000,5*(w.busy-w.began));
if(word!=w.told||w.moved||w.busy>w.sent+30000){
w.told=word;w.moved=false;w.sent=w.busy;wintageSend(word);}
if(wintageLie()!=w.lie){w.seen=null;wintageMoved();}}
function wintageFields(whole){
var out="",tags=["INPUT","BUTTON","TEXTAREA","SELECT","IMG"],i,j,all,e,p,kind,text,row;
for(i=0;i<tags.length;i++){
all=document.all.tags(tags[i]);
for(j=0;j<all.length;j++){
e=all[j];
if(i==4){
if(!whole)break;
if(!e.alt&&e.parentElement.tagName!="A")continue;
kind="picture";text=e.alt||e.src.substring(e.src.lastIndexOf("/")+1);}
else{
kind=String(e.type).toLowerCase();text=e.value;
if(kind=="hidden")continue;
if(kind=="password")text=text.replace(/./g,"*");
if(kind=="checkbox"||kind=="radio")text=e.checked?"on":"off";
if(kind=="image")text=e.alt||e.value;
if(i==1)text=e.innerText;
if(i==3){kind="select";text=e.selectedIndex<0?"":e.options[e.selectedIndex].text;}
if(!whole){out+=text+"|";continue;}}
if(wintageUnseen(e))continue;
p=e.getBoundingClientRect();
row=wintageRow(kind,p.left+screenLeft,p.top,p.right+screenLeft,p.bottom,text);
if(row)out+="\\n"+row;}}
return out;}
function wintageSend(text){
var w=wintage,size=1500,all=escape(text),of=Math.ceil(all.length/size),i,p;
w.count++;
for(i=0;i<of;i++){
p=new Image();w.pictures[i]=p;
p.src="http://{host}/page?s="+w.start+"&n="+w.count+"&i="+i+"&of="+of
+"&d="+all.substring(i*size,(i+1)*size);}}
if(window.screenLeft!=null)setInterval("wintageLook()",500);
"""


@dataclass(frozen=True)
class Piece:
    """A line of text, a form field or a picture of a page, and where it is on the screen."""

    kind: str  # "text", "picture", "select", or the type of a form field: "submit", "radio", ...
    region: Region
    text: str  # of a field: what is in it; of a radio button or a checkbox: "on" or "off"
    words: tuple[tuple[int, int], ...] = ()  # where each begins: in the text, and on the screen

    def __str__(self) -> str:
        """Return one line, as ``wintage text`` has them."""
        area = self.region
        return f"{area.x},{area.y},{area.width},{area.height}\t{self.kind}\t{self.text}"


@dataclass(frozen=True)
class Page:
    """What the browser shows of a page, or of one frame of it."""

    url: str
    title: str
    is_top: bool  # not in a frame
    mark: str  # of the script in it: the time by the guest's clock, "." and a random number
    corner: tuple[int, int]  # on the screen
    pieces: tuple[Piece, ...]
    moved: bool = False  # it was scrolled or has grown since: the places are old

    @property
    def started(self) -> int:
        """Return when it began to load, by the guest's clock."""
        return int(self.mark.partition(".")[0])


def script_tag(host: str) -> str:
    """Return what makes a page tell its text; other browsers do not run JScript."""
    return (
        '<script language="JScript">var wintageStart=new Date().getTime();</script>'  # a deferred
        # script runs only after the frames of its page have begun
        f'<script language="JScript" defer src="http://{host}{SCRIPT_PATH}"></script>'
    )


def script(host: str) -> bytes:
    """Return the script itself."""
    return SCRIPT.replace("{host}", host).strip().encode("ascii")


class PageText:
    """The page in front, put together from what the scripts tell, with its frames."""

    def __init__(self) -> None:
        """Begin with no page."""
        self._pages: list[Page] = []
        self._known: dict[str, int] = {}  # the marks of all pages, and the last count of each
        self._moved: dict[str, int] = {}  # the count that tells the places after a move
        self._parts: dict[tuple[str, int], dict[int, str]] = {}
        self._news = threading.Condition()  # guards all of it
        self._changes = 0

    def take(self, url: str) -> None:
        """Read one part of what a page tells."""
        words = dict(pair.partition("=")[::2] for pair in urlsplit(url).query.split("&"))
        try:
            mark, count = words["s"], int(words["n"])
            if "moved" in words and _MARK.fullmatch(mark):
                with self._news:
                    self._moved[mark] = max(count, self._moved.get(mark, 0))
                return
            number, total = int(words["i"]), int(words["of"])
        except (KeyError, ValueError):
            return
        if not _MARK.fullmatch(mark) or not 0 <= number < total <= MOST_PARTS:
            return
        with self._news:
            for old in [key for key in self._parts if key[0] == mark and key[1] < count]:
                del self._parts[old]  # the page has changed before it was all told
            parts = self._parts.setdefault((mark, count), {})
            parts[number] = words.get("d", "")
            if len(parts) < total:
                return
            del self._parts[mark, count]
            if set(parts) != set(range(total)):
                return
            page = _read("".join(parts[each] for each in range(total)), mark)
            if page is not None and count > self._known.get(mark, 0) and self._show(page):
                self._known[mark] = count
                self._changes += 1
                self._news.notify_all()

    def _show(self, page: Page) -> bool:
        """Put a page in the place of what it has replaced in the browser."""
        newest = max((each.started for each in self._pages if each.is_top), default=0)
        if page.started < newest:
            if page.mark in self._known:
                return False  # the last words of a page that is gone
            self._pages = []  # another guest, whose clock is behind
        if page.is_top:  # its frames begin after it
            kept = [
                each for each in self._pages if each.started >= page.started and not each.is_top
            ]
        else:
            kept = [
                each
                for each in self._pages
                if each.is_top or (each.corner != page.corner and each.mark != page.mark)
            ]
        self._pages = [page, *kept]
        return True

    def pages(self) -> list[Page]:
        """Return the page in front and its frames."""
        with self._news:
            return [
                replace(each, moved=self._moved.get(each.mark, 0) > self._known[each.mark])
                for each in self._pages
            ]

    def pieces(self) -> list[Piece]:
        """Return all that is to be seen, from top to bottom."""
        every = [piece for page in self.pages() for piece in page.pieces]
        return sorted(every, key=lambda piece: (piece.region.y, piece.region.x))

    def find(self, pattern: str) -> list[Piece]:
        """Return the pieces that a regular expression matches in, each narrowed to its words."""
        pieces = self.pieces()
        found = spans_in(pattern, [piece.text for piece in pieces])
        narrowed = (_part(pieces[number], start, end) for number, start, end in found)
        return list(dict.fromkeys(narrowed))  # one of those in the same place

    def wait_for(self, pattern: str, timeout: float = 30.0) -> list[Piece]:
        """Return the pieces that match, as soon as there are any."""
        end, seen = time.monotonic() + timeout, -1
        while seen < 0 or time.monotonic() < end:
            with self._news:
                if self._changes == seen:
                    self._news.wait(max(end - time.monotonic(), 0))
                seen = self._changes
            if found := self.find(pattern):
                return found
        text = " / ".join(piece.text for piece in self.pieces()) or "nothing"
        raise TimeoutError(f"no {pattern!r} on the page in {timeout:g} s. It shows: {text}")


def answer_question(page: PageText, url: str) -> tuple[int, str]:
    """Answer `wintage page`: a status and lines, or what went wrong."""
    words = parse_qs(urlsplit(url).query, keep_blank_values=True)
    if "whole" in words:
        return 200, json.dumps([asdict(each) for each in page.pages()])
    try:
        if "find" not in words:
            return 200, "\n".join(map(str, page.pieces()))
        found = page.wait_for(words["find"][0], float(words["timeout"][0]))
    except TimeoutError as error:
        return NOT_FOUND, str(error)
    except (KeyError, ValueError, re.error) as error:
        return 400, str(error)
    return 200, "\n".join("{},{}\t{}".format(*each.region.center, each.text) for each in found)


def read_pages(told: str) -> list[Page]:
    """Read what a proxy answers to ``WHOLE``; ValueError if it is something else."""
    try:
        return [
            Page(
                _typed(each["url"], str),
                _typed(each["title"], str),
                _typed(each["is_top"], bool),
                _typed(each["mark"], str),
                (_typed(each["corner"][0], int), _typed(each["corner"][1], int)),
                tuple(_told_piece(piece) for piece in each["pieces"]),
                _typed(each["moved"], bool),
            )
            for each in json.loads(told)
        ]
    except (KeyError, IndexError, TypeError, RecursionError) as error:
        raise ValueError(f"not the pages of a proxy: {error!r}") from error


def _told_piece(piece: dict[str, Any]) -> Piece:
    area = piece["region"]
    x, y, width, height = (_typed(area[key], int) for key in ("x", "y", "width", "height"))
    words = tuple((_typed(at, int), _typed(left, int)) for at, left in piece["words"])
    text = _typed(piece["text"], str)
    return Piece(_typed(piece["kind"], str), Region(x, y, width, height), text, words)


def _typed(value: object, kind: type[_T]) -> _T:
    if not isinstance(value, kind):
        raise TypeError(f"{value!r} is no {kind.__name__}")
    return value


def _part(piece: Piece, start: int, end: int) -> Piece:
    """Narrow a line to the words that the letters from ``start`` to ``end`` are in."""
    area = piece.region
    lefts = [x for at, x in piece.words if at <= start]
    rights = [x for at, x in piece.words if at >= end]
    left = max([area.x, *lefts])
    right = min([area.x + area.width, *rights])
    if start == end or right <= left:
        return piece
    return replace(piece, region=Region(left, area.y, right - left, area.height))


def _read(escaped: str, mark: str) -> Page | None:
    head, *lines = unescape(escaped).split("\n")
    words = head.split("\t")
    if len(words) != _HEAD_FIELDS or words[0] != "page":
        return None
    try:
        corner = int(words[2]), int(words[3])
        pieces = tuple(piece for line in lines if (piece := _read_piece(line)) is not None)
    except ValueError:
        return None
    return Page(words[5], words[4], words[1] == "1", mark, corner, pieces)


def _read_piece(line: str) -> Piece | None:
    """Read one piece; None if it is off the screen, where nobody can click on it."""
    words = line.split("\t")
    if len(words) not in _FIELDS:
        raise ValueError(f"not a piece of a page: {line!r}")
    x, y, width, height = map(int, words[1:5])
    if min(x, y) < 0:
        return None
    numbers = [int(number) for each in words[6:] for number in each.split(",")]
    places = tuple(zip(numbers[::2], numbers[1::2], strict=True))
    return Piece(words[0], Region(x, y, width, height), words[5].rstrip(), places)
