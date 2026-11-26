"""The capture configuration served to the extension (GET api/capture/config) and used by this server itself.

One file, `capture_config.json` next to this module (or $APPART_CAPTURE_CONFIG): a purely DECLARATIVE document — data,
never code — that says, per site, which pages are ads or searches, where the ad id is, how a search is paginated
(`param`, `scroll` or `none`), where the ad's data and photos are, what a removed-ad page or a verification page
looks like, and the autopilot's defaults. The extension (0.5.0+) fetches it, checks it against its own hard limits
and applies it: changing a parsing rule or adding a site is an edit of that file, with no extension update and no
server restart (the file is read again when it changes; an invalid file is refused and the last valid one stays).

The same document tells this server which sites it accepts (`listings.source` -> domain) and how to read an ad id
from a URL, so the two sides cannot drift apart.

What is served is `served()`: the file plus, per site, `autopilot.allowed` taken from the household settings
(`capture.autopilot_sites`). The file cannot hold that key: whether the autopilot may run on a site is the owner's
declaration, never the configuration's.
"""
from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

DEFAULT_PATH = Path(__file__).with_name("capture_config.json")
MAX_BYTES = 200_000                       # of the file: the extension refuses a larger document
MAX_REGEX = 600                           # characters of one pattern (same limit in the extension)
CHECK_SECONDS = 1.0                       # the file's date is looked at no more often than this
SITE_ID = r"^[a-z][a-z0-9]{1,19}$"
HOST = r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){1,6}[a-z][a-z0-9-]{1,23}$"
VERSION = r"^\d{1,4}\.\d{1,4}\.\d{1,4}$"
PATH = r"^[A-Za-z0-9_@$-]{1,60}(?:\.[A-Za-z0-9_@$-]{1,60}){0,11}$"


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Rx(_M):
    """A regular expression of the subset both JavaScript and Python read the same way."""
    re: str = Field(min_length=1, max_length=MAX_REGEX)
    flags: Literal["", "i"] = ""

    @field_validator("re")
    @classmethod
    def _compiles(cls, v: str) -> str:
        if re.search(r"\\[1-9]|\(\?<|\(\?P|\(\?[a-zA-Z]+[):-]", v):
            raise ValueError("backreference, lookbehind, named group or inline flag: not allowed")
        try:
            re.compile(v)
        except re.error as e:
            raise ValueError(f"does not compile: {e}") from None
        return v


class AdPath(Rx):
    group: int = Field(1, ge=1, le=9)


class ParamRx(Rx):
    param: str | None = Field(None, pattern=r"^[A-Za-z0-9_.-]{1,40}$")


class RankRule(ParamRx):
    value: int | None = Field(None, ge=0, le=100000)
    dims: bool = False


class BlobValue(_M):
    kind: Literal["next_data", "ld_json", "json", "state"]
    path: str = Field(pattern=PATH)


class EndMarker(_M):
    selector: str | None = Field(None, max_length=300)
    text: Rx | None = None


class PathPages(Rx):
    """Result pages numbered in the PATH (pap: /annonce/<slug>, /annonce/<slug>-2 … then /proximite/<slug>-7 when the
    site widens the search). The pattern is applied to the lower-cased path without its trailing slash."""
    base_group: int = Field(ge=1, le=9)        # the search, whatever its page
    page_group: int = Field(ge=1, le=9)        # the page number (absent: page 1)
    canonical: str = Field(pattern=r"^/(?:[a-z0-9-]{1,40}/){1,3}$")     # prefix of the search itself; signature = canonical + base


class Pagination(_M):
    mode: Literal["param", "scroll", "none"]
    # mode "param": ?<param>=N, absent on the first page
    param: str | None = Field(None, pattern=r"^[A-Za-z0-9_.-]{1,40}$")
    first: int = Field(1, ge=0, le=1)
    max_page: int = Field(500, ge=1, le=500)
    next_link: str | None = Field(None, max_length=300)
    max_pages: BlobValue | None = None
    total: BlobValue | None = None
    # mode "scroll": one page view, more results appear as the page is scrolled
    step_ms: int = Field(900, ge=300, le=10000)
    quiet_steps: int = Field(4, ge=2, le=20)
    max_steps: int = Field(120, ge=1, le=400)
    max_cards: int = Field(200, ge=1, le=200)
    max_updates: int = Field(40, ge=1, le=60)
    end_marker: EndMarker | None = None
    more_selector: str | None = Field(None, max_length=300)
    # any mode: the pages are numbered in the path; the autopilot then walks them by the page's own links
    path_pages: PathPages | None = None

    @model_validator(mode="after")
    def _mode(self):
        if self.mode == "param" and not self.param:
            raise ValueError('mode "param" needs `param`')
        return self


class Find(_M):
    id_key: str = Field(pattern=r"^[A-Za-z0-9_@$-]{1,60}$")
    require_any: list[dict] = Field(default_factory=list, max_length=6)


class GalleryPath(_M):
    path: str = Field(pattern=PATH)
    item: str | None = Field(None, pattern=PATH)


class AdData(_M):
    kind: Literal["next_data", "ld_json", "json", "state"]
    assign: str | None = Field(None, pattern=r"^[A-Za-z0-9_$]{1,80}$")
    script_id: str | None = Field(None, max_length=80)
    selector: str | None = Field(None, max_length=300)
    ad_path: str | None = Field(None, pattern=PATH)
    find: Find | None = None
    ld_types: list[str] | None = Field(None, max_length=20)
    id_path: str | None = Field(None, pattern=PATH)
    gallery: list[GalleryPath] = Field(default_factory=list, max_length=8)
    authoritative: bool = False


class Dom(_M):
    gallery: str | None = Field(None, max_length=300)
    exclude: list[str] = Field(default_factory=list, max_length=20)


class Batch(_M):
    selector: str = Field(min_length=1, max_length=300)
    attr: str = Field(pattern=r"^data-[a-z0-9-]{1,40}$")


class Cards(_M):
    selector: str | None = Field(None, max_length=300)
    link: str | None = Field(None, max_length=300)
    max: int | None = Field(None, ge=1, le=200)
    text_max: int | None = Field(None, ge=100, le=3000)
    images_max: int | None = Field(None, ge=0, le=32)
    batch: Batch | None = None                # each card carries that attribute of the block of results it sits in


class Photos(_M):
    hosts: list[str] = Field(default_factory=list, max_length=8)
    path_require: Rx | None = None
    key_path: AdPath | None = None            # the part of the path that names the picture whatever its size variant
    exclude_path: list[Rx] = Field(default_factory=list, max_length=20)
    exclude_param: list[ParamRx] = Field(default_factory=list, max_length=20)
    size_params: list[str] | None = Field(None, max_length=2)
    rank: list[RankRule] = Field(default_factory=list, max_length=20)
    rank_default: int | None = Field(None, ge=0, le=100000)
    max_per_ad: int | None = Field(None, ge=1, le=30)
    max_thumbs: int | None = Field(None, ge=0, le=200)
    min_side: int | None = Field(None, ge=60, le=600)

    @field_validator("hosts")
    @classmethod
    def _hosts(cls, v):
        for h in v:
            if not re.fullmatch(HOST, h):
                raise ValueError(f"image host: {h!r}")
        return v


class Gone(_M):
    statuses: list[int] = Field(default_factory=list, max_length=6)
    phrases: list[Rx] = Field(default_factory=list, max_length=30)


class Challenge(_M):
    frame_wall: list[Rx] = Field(default_factory=list, max_length=30)
    frame_form: list[Rx] = Field(default_factory=list, max_length=30)
    titles: list[Rx] = Field(default_factory=list, max_length=30)
    phrases: list[Rx] = Field(default_factory=list, max_length=30)
    statuses: list[int] = Field(default_factory=list, max_length=6)
    thresholds: dict[str, float] | None = None


class Autopilot(_M):
    intervalS: float | None = Field(None, ge=10, le=86400)
    variationPct: float | None = Field(None, ge=0, le=90)
    runCap: int | None = Field(None, ge=1, le=500)
    dayCap: int | None = Field(None, ge=1, le=2000)
    resumeH: float | None = Field(None, ge=0, le=720)
    pageTimeoutMs: int | None = Field(None, ge=20000, le=180000)
    outOfCriteria: bool | None = None       # extension 0.5.3+: also open the ads out of the owners' criteria (default: no)
    start_search: str | None = Field(None, pattern=r"^https://[^\s]{4,1000}$")     # the owner's own search: where "Activer" starts
                                                                                  # when the browser has not seen one yet
    # the same for a household that BUYS (search.kind = "buy"): served as `start_search` by `served()`, never as
    # itself (the extension does not know the key). HYPOTHESIS: the sale searches of the site are not validated.
    start_search_buy: str | None = Field(None, pattern=r"^https://[^\s]{4,1000}$")


class Walk(_M):
    max_pages: int | None = Field(None, ge=1, le=500)
    max_ads_per_page: int | None = Field(None, ge=1, le=200)
    max_signature: int | None = Field(None, ge=100, le=2000)
    resume_ms: int | None = Field(None, ge=0, le=3600000)
    can_complete: bool | None = None
    due_hours: float | None = Field(None, ge=1, le=720)      # a complete walk older than this is to be made again


class Defaults(_M):
    private_segments: list[Rx] = Field(default_factory=list, max_length=30)
    volatile_params: list[Rx] = Field(default_factory=list, max_length=30)
    photos: Photos = Field(default_factory=Photos)
    cards: Cards = Field(default_factory=Cards)
    gone: Gone = Field(default_factory=Gone)
    challenge: Challenge = Field(default_factory=Challenge)
    autopilot: Autopilot = Field(default_factory=Autopilot)
    walk: Walk = Field(default_factory=Walk)


class Site(_M):
    id: str = Field(pattern=SITE_ID)
    label: str = Field(min_length=1, max_length=40)
    validated: bool = False
    enabled: bool = True
    note: str | None = Field(None, max_length=500)
    domain: str = Field(pattern=HOST)
    hosts: list[str] = Field(min_length=1, max_length=6)
    matches: list[str] = Field(min_length=1, max_length=6)
    ad_paths: list[AdPath] = Field(min_length=1, max_length=12)
    search_paths: list[Rx] = Field(default_factory=list, max_length=12)
    private_paths: list[Rx] = Field(default_factory=list, max_length=30)
    volatile_params: list[Rx] = Field(default_factory=list, max_length=30)
    pagination: Pagination
    ad_data: list[AdData] = Field(default_factory=list, max_length=8)
    dom: Dom = Field(default_factory=Dom)
    cards: Cards = Field(default_factory=Cards)
    photos: Photos = Field(default_factory=Photos)
    gone: Gone = Field(default_factory=Gone)
    challenge: Challenge = Field(default_factory=Challenge)
    autopilot: Autopilot = Field(default_factory=Autopilot)
    walk: Walk = Field(default_factory=Walk)

    @model_validator(mode="after")
    def _hosts(self):
        for h in self.hosts:
            if not re.fullmatch(HOST, h) or not (h == self.domain or h.endswith("." + self.domain)):
                raise ValueError(f"host {h!r} is not {self.domain!r} or one of its subdomains")
        if sorted(self.matches) != sorted(f"https://{h}/*" for h in self.hosts):
            raise ValueError("matches must be exactly https://<host>/* for each host")
        if "*" in self.label or "<" in self.label:
            raise ValueError("label: plain text expected")
        return self


class Document(_M):
    config_version: int = Field(ge=1, le=10**9)
    schema_: int = Field(alias="schema", ge=1, le=1)
    updated_at: str = Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
    min_ext: str = Field(pattern=VERSION)
    limits: dict[str, int]
    defaults: Defaults
    sites: list[Site] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def _sites(self):
        ids = [s.id for s in self.sites]
        if len(set(ids)) != len(ids):
            raise ValueError("two sites with the same id")
        doms = [s.domain for s in self.sites]
        for i, a in enumerate(doms):
            for b in doms[i + 1:]:
                if a == b or a.endswith("." + b) or b.endswith("." + a):
                    raise ValueError(f"sites overlap: {a} / {b}")
        hard = {"html": 600000, "htmlSearch": 1600000, "text": 200000, "images": 300, "blob": 1500000, "blobs": 2000000, "payload": 2800000}
        if set(self.limits) != set(hard) or any(not 0 < self.limits[k] <= hard[k] for k in hard):
            raise ValueError(f"limits: exactly {sorted(hard)}, each at most its hard maximum {hard}")
        return self


class Loaded:
    """One valid document, with what this server derives from it."""

    def __init__(self, raw: dict, model: Document, source: str):
        self.raw = raw                                    # as served: the file's own JSON
        self.model = model
        self.source = source                              # "file" | "shipped" (the file was unreadable: the shipped copy)
        sites = [s for s in model.sites if s.enabled]
        self.domains = {s.id: s.domain for s in sites}    # listings.source -> domain
        self.hosts = {s.id: tuple(h.lower() for h in s.hosts) for s in sites}     # the page hosts the extension may load
        self.ad_paths = {s.id: tuple((re.compile(p.re, re.I if p.flags == "i" else 0), p.group) for p in s.ad_paths) for s in sites}
        self.private_paths = {s.id: tuple(re.compile(p.re, re.I if p.flags == "i" else 0) for p in s.private_paths) for s in sites}
        self.private_segments = tuple(re.compile(p.re, re.I if p.flags == "i" else 0) for p in model.defaults.private_segments)
        # how a walk of the site's search is made: "scroll" (one view) or "param" (page after page, path pages included)
        self.modes = {s.id: ("param" if s.pagination.path_pages else s.pagination.mode) for s in sites}
        can = model.defaults.walk.can_complete
        self.can_complete = {s.id: (s.walk.can_complete if s.walk.can_complete is not None else can is not False) for s in sites}
        self.labels = {s.id: s.label for s in sites}
        self.search_paths = {s.id: tuple(re.compile(p.re, re.I if p.flags == "i" else 0) for p in s.search_paths) for s in sites}
        self.start_search = {s.id: s.autopilot.start_search for s in sites if s.autopilot.start_search}
        due = model.defaults.walk.due_hours or 20.0
        self.due_hours = {s.id: s.walk.due_hours or due for s in sites}


def parse(text: str | bytes) -> tuple[dict, Document]:
    """The document of a JSON text, validated. Raises ValueError with the reason."""
    if len(text) > MAX_BYTES:
        raise ValueError(f"more than {MAX_BYTES} bytes")
    try:
        raw = json.loads(text)
    except ValueError as e:
        raise ValueError(f"not JSON: {e}") from None
    if not isinstance(raw, dict):
        raise ValueError("a JSON object is expected")
    try:
        return raw, Document.model_validate(raw)
    except ValidationError as e:
        first = e.errors()[0]
        raise ValueError(f"{'.'.join(str(x) for x in first['loc'])}: {first['msg']} ({e.error_count()} error(s))") from None


def config_path() -> Path:
    return Path(os.environ.get("APPART_CAPTURE_CONFIG") or DEFAULT_PATH)


_lock = threading.Lock()
_state: dict = {"path": None, "stamp": None, "checked": 0.0, "loaded": None, "error": None}


def _stamp(path: Path):
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def get(force: bool = False) -> Loaded:
    """The current configuration. The file is read again when its date or size changed; when the new content is
    invalid the last valid document stays in force and `error()` tells why. Never raises: with no valid file at
    all, the copy shipped next to this module is used (and, would that one be broken, the start fails loudly)."""
    path = config_path()
    now = time.monotonic()
    with _lock:
        s = _state
        if not force and s["loaded"] is not None and s["path"] == path and now - s["checked"] < CHECK_SECONDS:
            return s["loaded"]
        stamp = _stamp(path)
        if s["loaded"] is not None and s["path"] == path and stamp == s["stamp"]:
            s["checked"] = now
            return s["loaded"]
        try:
            raw, model = parse(path.read_bytes())
            loaded, error = Loaded(raw, model, "file"), None
        except (OSError, ValueError) as e:
            error = f"{path.name}: {e}"
            loaded = s["loaded"] if s["path"] == path else None
            if loaded is None:                              # nothing valid yet: the shipped copy (raises if it is broken too)
                raw, model = parse(DEFAULT_PATH.read_bytes())
                loaded = Loaded(raw, model, "shipped")
        s.update(path=path, stamp=stamp, checked=now, loaded=loaded, error=error)
        return loaded


def autopilot_sites() -> frozenset[str]:
    """The sites for which the household's owner declared, in the Réglages page, that the household has the site's
    permission for an automated consultation: `capture.autopilot_sites` of the household settings (ARCHITECTURE.md
    §5.3). Empty when the settings cannot be read: the autopilot then stays off everywhere."""
    try:
        from appart import household
        sites = household.load().settings.get("capture", {}).get("autopilot_sites", [])
    except Exception:                                    # no deploy, no database, invalid row: nothing is allowed
        return frozenset()
    return frozenset(s for s in sites if isinstance(s, str)) if isinstance(sites, list) else frozenset()


def served(allowed: frozenset[str] | set[str] | None = None, kind: str | None = None) -> dict:
    """The document GET api/capture/config serves: the file in force, plus, for EVERY site, `autopilot.allowed`
    (true only when the site is in `allowed`, by default `autopilot_sites()`). Extension 0.6.0 switches a site's
    autopilot on only when this is true AND the member ticked, in the extension's options, his own declaration for
    that site; 0.5.3 ignores the key. The file itself cannot say `allowed` (the model refuses the key): only the
    household's owner can, from the Réglages page.
    `kind` (default: the household's search.kind): a household that buys gets each site's `start_search_buy` as its
    `start_search` (none when the site declares no sale search); the key `start_search_buy` itself is never served."""
    allowed = autopilot_sites() if allowed is None else frozenset(allowed)
    buying = household_kind() == "buy" if kind is None else kind == "buy"
    doc = copy.deepcopy(get().raw)
    for site in doc.get("sites", []):
        ap = site.get("autopilot")
        site["autopilot"] = dict(ap) if isinstance(ap, dict) else {}
        # the start search of the kind the household searches (rent / buy); the buy one is never served as itself
        buy_start = site["autopilot"].pop("start_search_buy", None)
        if buying:
            if buy_start:
                site["autopilot"]["start_search"] = buy_start
            else:
                site["autopilot"].pop("start_search", None)        # a rental search is no start for a purchase
        site["autopilot"]["allowed"] = site.get("id") in allowed
    return doc


def household_kind() -> str:
    """search.kind of the household ("rent" when it cannot be read: the file is then served as it always was)."""
    try:
        from appart import household
        return household.load().kind
    except Exception:                                    # no deploy, no database, invalid row
        return "rent"


def error() -> str | None:
    """Why the file on disk is not the configuration in force (None when it is)."""
    get()
    return _state["error"]


def reset() -> None:
    """Forget what was loaded (tests)."""
    with _lock:
        _state.update(path=None, stamp=None, checked=0.0, loaded=None, error=None)
