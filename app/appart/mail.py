"""E-mail alert channel: listings of sites that block this server (Leboncoin, SeLoger, later PAP), read from
the alert e-mails their saved searches send to a dedicated mailbox.

  poll      IMAP over TLS, mailbox opened read-only (EXAMINE) and messages read with BODY.PEEK[]: no flag is
            changed, nothing is moved or deleted. Every message not yet known (folder + UIDVALIDITY + UID) is
            written to <mail dir>/<yyyy-mm>/<id>.eml and gets a `mail_messages` row.
  classify  by sender, subject and the ad links found: lbc_alert | seloger_alert | pap_alert | jinka_code |
            verification | other.
  parse     `parse(kind, message) -> list[ListingDraft]`, from the e-mail alone: the ONLY network connection of
            this module is the IMAP one. Links are never followed, pictures never fetched; redirect wrappers
            are decoded offline when the target is readable in the link, else the link is counted as opaque.
  store     drafts go through `store.upsert_listing` under the sources `leboncoin` / `seloger` / `pap`.
            An e-mail is no "seen in search" signal: these listings are never marked missing or removed.

The credentials come from AFFUT_IMAP_USER / AFFUT_IMAP_PASSWORD (environment, i.e. the secrets file of the
deploy), read at run time; the password is used for LOGIN only and never logged, stored or printed.
E-mails are untrusted input: a listing is accepted only when its link points to the site of the sender, and
when the receiving server did not flag the message as failing DKIM / SPF.
"""
from __future__ import annotations

import base64
import binascii
import email
import email.header
import email.policy
import email.utils
import fcntl
import hashlib
import imaplib
import json
import logging
import os
import re
import ssl
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import timezone
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from bs4 import BeautifulSoup

from . import deal as deal_mod
from . import sale_rules
from .communes import canonicalize
from .config import Config
from .db import utcnow
from .sources.base import scope_check
from .store import get_listing, signature, upsert_listing

log = logging.getLogger("appart.mail")

PARSER_VERSION = 6          # raise when a parser improves: unparsed alerts are then retried by the next poll
#                             6 (2026-11-17): `parse_pap`, written on the 14 real PAP alerts (one ad per e-mail)
#                             4, 5 (2026-11-16): the confirmation that an alert was CREATED / DELETED is no alert (PAP's
#                             first real mails; none of them listed an ad)
KINDS = ("lbc_alert", "seloger_alert", "pap_alert", "jinka_code", "verification", "other")


class MailError(Exception):
    """IMAP or mailbox problem; its text never holds the password."""


# ---- sites and ad links --------------------------------------------------------------------------
@dataclass(frozen=True)
class Site:
    name: str                       # `listings.source`
    kind: str                       # kind of its alert e-mails
    domain: str                     # senders and links: this domain or a subdomain
    host: str                       # host of the canonical ad URL
    patterns: tuple                 # regexes on the URL path, group `id`


# HYPOTHESES until checked against real alert e-mails (see SCHEMA.md, "E-mail alerts").
SITES = (
    Site("leboncoin", "lbc_alert", "leboncoin.fr", "www.leboncoin.fr", (
        re.compile(r"^/ad/[a-z0-9_]+/(?P<id>\d{6,})(?:\.htm)?/?$"),          # /ad/locations/2912345678
        re.compile(r"^/(?:vi|[a-z_]+)/(?P<id>\d{6,})\.htm/?$"),              # older /locations/2912345678.htm
    )),
    Site("seloger", "seloger_alert", "seloger.com", "www.seloger.com", (
        # real shape (price-drop alert, 2026-11): /annonce/location/<region>/<dept>/<city-cp>/<12 letters+digits>
        re.compile(r"^/annonces?/(?:[^/]+/)+(?P<id>[A-Z0-9]{8,20})/?$"),
        re.compile(r"^/annonces/.+?/(?P<id>\d{6,})\.htm/?$"),                # older numeric form (never seen in a real mail)
    )),
    Site("pap", "pap_alert", "pap.fr", "www.pap.fr", (
        re.compile(r"^/annonces?/[a-z0-9-]*-(?P<id>r\d{6,})/?$"),            # /annonces/appartement-...-r451234567
    )),
)
SITE_BY_NAME = {s.name: s for s in SITES}
SITE_BY_KIND = {s.kind: s for s in SITES}
ALERT_KINDS = tuple(SITE_BY_KIND)


@dataclass(frozen=True)
class AdRef:
    site: str
    id: str
    url: str                        # canonical: https, canonical host, no query, no fragment


def _in_domain(host: str | None, domain: str) -> bool:
    host = (host or "").lower().rstrip(".")
    return host == domain or host.endswith("." + domain)


def _direct_ad(url: str) -> AdRef | None:
    try:
        u = urlsplit(url.strip())
        host = u.hostname
    except ValueError:
        return None
    if u.scheme.lower() not in ("http", "https") or not host:
        return None
    for s in SITES:
        if _in_domain(host, s.domain):
            for rx in s.patterns:
                m = rx.match(u.path)
                if m:
                    return AdRef(s.name, m["id"], f"https://{s.host}{u.path.rstrip('/')}")
    return None


def _b64_url(value: str) -> str | None:
    if not re.fullmatch(r"[A-Za-z0-9_\-+/]{16,}={0,2}", value):
        return None
    try:
        text = base64.urlsafe_b64decode(value.replace("+", "-").replace("/", "_") + "=" * (-len(value) % 4))
        text = text.decode("utf-8")
    except (binascii.Error, ValueError):
        return None
    return text if re.match(r"https?://", text, re.I) else None


def _embedded_urls(url: str):
    """URLs carried inside a link (redirect / click-tracking wrappers): query values, fragment, base64 path
    segments, or a URL appended to the path. Decoded from the text of the link only."""
    try:
        u = urlsplit(url)
    except ValueError:
        return
    values = [v for _, v in parse_qsl(u.query)] + ([u.fragment] if u.fragment else [])
    values += [seg for seg in u.path.split("/") if len(seg) >= 16]
    for v in values:
        for cand in (v, unquote(v)):
            if re.match(r"https?://", cand, re.I):
                yield cand
                break
        else:
            decoded = _b64_url(v)
            if decoded:
                yield decoded
    m = re.search(r"https?(?::|%3A)(?://|%2F%2F).+", url[8:], re.I)
    if m:
        yield unquote(m.group(0))


def resolve_ad(url: str, depth: int = 3) -> AdRef | None:
    """The ad a link points to, directly or through redirect wrappers. No network request, ever: a wrapper
    whose target is not readable in the link itself (opaque token) gives None."""
    if not url or len(url) > 8000:
        return None
    ref = _direct_ad(url)
    if ref or depth <= 0:
        return ref
    for inner in _embedded_urls(url):
        ref = resolve_ad(inner, depth - 1)
        if ref:
            return ref
    return None


# ---- message helpers -----------------------------------------------------------------------------
def _hdr(msg, name: str) -> str:
    v = msg.get(name)
    if v is None:
        return ""
    v = str(v)
    if "=?" in v:
        try:
            v = str(email.header.make_header(email.header.decode_header(v)))
        except Exception:
            pass
    return re.sub(r"\s+", " ", v).strip()


def sender_of(msg) -> str:
    return email.utils.parseaddr(_hdr(msg, "From"))[1].lower()


def date_of(msg) -> str | None:
    try:
        d = email.utils.parsedate_to_datetime(_hdr(msg, "Date"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None


SA_TESTS = ("DKIM_VALID_AU", "DKIM_VALID", "DKIM_INVALID", "DMARC_PASS", "DMARC_REJECT", "DMARC_QUAR", "DMARC_NONE",
            "SPF_PASS", "SPF_FAIL", "SPF_SOFTFAIL")


def auth_of(msg, authserv_id: str | None = None) -> str | None:
    """What the receiving server concluded about the sender, e.g. 'spf=pass(bounce.leboncoin.fr) sa=DMARC_PASS,SPF_PASS':
    the verdicts of its Authentication-Results header (the topmost one, or the topmost one of `authserv_id`
    when given) and the authentication tests of its X-Spam-Status. None when it says nothing at all."""
    out = []
    for v in msg.get_all("Authentication-Results") or []:
        v = re.sub(r"\s+", " ", str(v)).strip()
        if authserv_id and v.split(";")[0].strip().lower() != authserv_id.lower():
            continue
        for m in re.finditer(r"\bdkim=(\w+)([^;]*)", v):
            d = re.search(r"header\.(?:d|i)=@?([\w.\-]+)", m.group(2))
            out.append(f"dkim={m.group(1).lower()}" + (f"({d.group(1).lower()})" if d else ""))
        m = re.search(r"\bspf=(\w+)([^;]*)", v)
        if m:
            d = re.search(r"smtp\.mailfrom=(?:[^\s;@]*@)?([\w.\-]+)", m.group(2))
            out.append(f"spf={m.group(1).lower()}" + (f"({d.group(1).lower()})" if d else ""))
        m = re.search(r"\bdmarc=(\w+)", v)
        if m:
            out.append(f"dmarc={m.group(1).lower()}")
        out = out or ["none"]
        break
    tests = set(re.findall(r"[A-Z][A-Z0-9_]+", re.sub(r"\s+", " ", str(msg.get("X-Spam-Status") or "")).partition("tests=")[2]))
    sa = [t for t in SA_TESTS if t in tests]
    if sa:
        out.append("sa=" + ",".join(sa))
    return " ".join(out) or None


def auth_failed(auth: str | None, domain: str) -> bool:
    """True when the receiving server checked the message and nothing vouches for `domain`: no DKIM pass of the
    domain (or a subdomain), no SPF pass of an envelope sender of the domain, no DMARC pass (the server's own
    verdict or its spam filter's DMARC_PASS / DKIM_VALID_AU). False when there is no verdict at all."""
    if not auth:
        return False
    for m in re.finditer(r"\b(?:dkim|spf)=pass\(([\w.\-]+)\)", auth):
        if _in_domain(m.group(1), domain):
            return False
    return not re.search(r"\bdmarc=pass\b|\bDMARC_PASS\b|\bDKIM_VALID_AU\b", auth)


def bodies(msg) -> tuple[str | None, str | None]:
    """(html, plain text) of the message, attachments ignored."""
    html, text = [], []
    for part in msg.walk():
        if part.get_content_maintype() != "text" or part.get_content_disposition() == "attachment":
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        try:
            s = payload.decode(part.get_content_charset() or "utf-8", "replace")
        except LookupError:
            s = payload.decode("utf-8", "replace")
        if part.get_content_subtype() == "html":
            html.append(s)
        elif part.get_content_subtype() == "plain":
            text.append(s)
    return ("\n".join(html) or None), ("\n".join(text) or None)


# ---- structured blocks ---------------------------------------------------------------------------
@dataclass
class Block:
    """What an e-mail holds about one ad: its link, and the text lines / pictures of the smallest part of the
    message that contains every link to this ad and no link to another ad."""
    ref: AdRef
    lines: list[str] = field(default_factory=list)
    link_texts: list[str] = field(default_factory=list)
    images: list[dict] = field(default_factory=list)       # {"src", "alt", "in_link"}


@dataclass
class Scan:
    blocks: list[Block] = field(default_factory=list)
    n_links: int = 0
    other_hosts: Counter = field(default_factory=Counter)  # hosts of the links that are no ad link

    def sites(self) -> set[str]:
        return {b.ref.site for b in self.blocks}


def _lines(strings) -> list[str]:
    out = []
    for s in strings:
        for part in re.split(r"[\n\r·•|]+", s):
            part = re.sub(r"\s+", " ", part.replace(" ", " ").replace(" ", " ")).strip(" -–—,;")
            if part:
                out.append(part)
    return out


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "?").lower()
    except ValueError:
        return "?"


def scan_html(html: str) -> Scan:
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "head", "title"]):
        t.decompose()
    scan = Scan()
    anchors: dict[tuple, list] = defaultdict(list)
    refs: dict[tuple, AdRef] = {}
    inside: dict[int, set] = defaultdict(set)              # element -> ads linked from inside it
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not re.match(r"https?://", href, re.I):
            continue
        scan.n_links += 1
        ref = resolve_ad(href)
        if ref is None:
            scan.other_hosts[_host(href)] += 1
            continue
        key = (ref.site, ref.id)
        refs.setdefault(key, ref)
        anchors[key].append(a)
        for el in (a, *a.parents):
            inside[id(el)].add(key)
    for key, links in anchors.items():
        node = links[0]
        while (node.parent is not None and node.parent.name not in ("body", "html", "[document]")
               and inside[id(node.parent)] == {key}):
            node = node.parent
        block = Block(refs[key], _lines(node.stripped_strings))
        block.link_texts = [t for t in (re.sub(r"\s+", " ", a.get_text(" ")).strip() for a in links) if t]
        for img in node.find_all("img", src=True):
            block.images.append({"src": img["src"].strip(), "alt": (img.get("alt") or "").strip(),
                                 "width": img.get("width"), "in_link": img.find_parent("a") in links})
        scan.blocks.append(block)
    return scan


URL_RE = re.compile(r"https?://[^\s<>\"'\])]+", re.I)


def scan_text(text: str) -> Scan:
    """Plain-text alert: the lines before each ad link (back to the previous link) describe the ad."""
    scan = Scan()
    seen, last = set(), 0
    for m in URL_RE.finditer(text):
        scan.n_links += 1
        ref = resolve_ad(m.group(0).rstrip(".,;"))
        if ref is None:
            scan.other_hosts[_host(m.group(0))] += 1
        elif (ref.site, ref.id) not in seen:
            seen.add((ref.site, ref.id))
            scan.blocks.append(Block(ref, _lines(text[max(last, m.start() - 800):m.start()].split("\n"))))
        last = m.end()
    return scan


def scan_message(msg) -> Scan:
    html, text = bodies(msg)
    scan = scan_html(html) if html else Scan()
    if not scan.blocks and text:
        t = scan_text(text)
        if t.blocks or not html:
            return t
    return scan


# ---- field extraction ----------------------------------------------------------------------------
PRICE_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ .]\d{3})+|\d{2,6})(?:,(\d{1,2}))?\s*(?:€|euros?\b|EUR\b)(?!\s*/\s*m)",
                      re.I)
SURFACE_RE = re.compile(r"(\d{1,4}(?:[.,]\d{1,2})?)\s*m\s?(?:²|2\b)", re.I)
ROOMS_RE = re.compile(r"(\d{1,2})\s*(?:pi[èe]ces?\b|pi[èe]ce\(s\)|p\b)|\b[TF]\s?(\d)\b", re.I)
BEDROOMS_RE = re.compile(r"(\d{1,2})\s*(?:chambres?\b|chambre\(s\)|ch\b)", re.I)
CTA_RE = re.compile(r"^(?:voir|d[ée]couvrir|consulter|afficher|contacter|en savoir|je |acc[ée]der|cliquez|>)", re.I)
CITY = r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’. \-]{1,58}"
LOC_RES = (re.compile(rf"^(?P<city>{CITY}?)\s*[(,]?\s*(?P<cp>\d{{5}})\)?$"),          # Trappes 78190, Trappes (78190)
           re.compile(rf"^(?P<cp>\d{{5}})\s+(?P<city>{CITY})$"),                      # 78190 Trappes
           re.compile(rf"^(?P<city>{CITY}?)\s*\((?P<dep>\d{{2}})\)$"))                # Trappes (78)
LOC_INLINE_RES = (re.compile(r"\b(?P<city>[A-ZÀ-Ý][\w'’\-]+(?:[ \-][\w'’\-]+){0,4}?)\s*\((?P<cp>\d{5})\)"),
                  re.compile(r"\b(?P<city>[A-ZÀ-Ý][\w'’\-]+(?:[ \-][A-ZÀ-Ý][\w'’\-]+){0,3})\s+(?P<cp>\d{5})\b"),
                  re.compile(r"\b(?P<cp>\d{5})\s+(?P<city>[A-ZÀ-Ý][\w'’\-]+(?:[ \-][A-ZÀ-Ý][\w'’\-]+){0,3})"))


def _valid_cp(cp: str) -> bool:
    return 1 <= int(cp[:2]) <= 95 or cp[:2] in ("97", "98")


def extract_fields(lines: list[str], sale: bool = False) -> dict:
    """Price, surface, rooms, bedrooms, city, postal code, property type found in the text lines of one ad.
    `sale`: the ad is a sale (sale_rules.mail_deal): its price is looked for within the sale bounds."""
    out: dict = {}
    text = " \n ".join(lines)
    lo, hi = (sale_rules.SALE_MIN, sale_rules.SALE_MAX) if sale else (100, 30000)
    for m in PRICE_RE.finditer(text):
        value = float(re.sub(r"[ .]", "", m.group(1)) + ("." + m.group(2) if m.group(2) else ""))
        if lo <= value <= hi:
            out["price"] = value
            if sale:
                break
            after = text[m.end():m.end() + 30]
            out["price_basis"] = ("hc" if re.match(r"\s*(?:/\s*mois\s*)?\(?\s*(?:HC\b|H\.C|hors charges)", after, re.I) else
                                  "cc" if re.match(r"\s*(?:/\s*mois\s*)?\(?\s*(?:CC\b|C\.C|charges comprises)", after, re.I)
                                  else None)
            break
    for m in SURFACE_RE.finditer(text):
        value = float(m.group(1).replace(",", "."))
        if 5 <= value <= 2000:
            out["surface"] = value
            break
    m = ROOMS_RE.search(text)
    if m:
        out["rooms"] = int(m.group(1) or m.group(2))
    elif re.search(r"\bstudio\b", text, re.I):
        out["rooms"] = 1
    m = BEDROOMS_RE.search(text)
    if m:
        out["bedrooms"] = int(m.group(1))
    for line in lines:
        for rx in LOC_RES:
            m = rx.match(line)
            if m and (not m.groupdict().get("cp") or _valid_cp(m["cp"])):
                out["city"], out["postal_code"] = m["city"].strip(" ,-"), m.groupdict().get("cp")
                break
        if "city" in out:
            break
    if "city" not in out:
        for rx in LOC_INLINE_RES:
            m = rx.search(text)
            if m and _valid_cp(m["cp"]):
                out["city"], out["postal_code"] = m["city"].strip(), m["cp"]
                break
    if "postal_code" not in out or out["postal_code"] is None:
        m = re.search(r"(?<![\d.,])(\d{5})(?![\d.,]|\s*(?:€|euros?\b|EUR\b))", text)
        if m and _valid_cp(m.group(1)) and "city" not in out:
            out["postal_code"] = m.group(1)
    if re.search(r"\b(?:maison|villa|pavillon)\b", text, re.I):
        out["property_type"] = "house"
    elif re.search(r"\b(?:appartement|studio|duplex|triplex|loft)\b|\b[TF]\s?\d\b", text, re.I):
        out["property_type"] = "flat"
    return out


@dataclass
class ListingDraft:
    """One listing as an alert e-mail describes it; anything the e-mail does not say stays None."""
    site: str
    external_id: str
    url: str
    title: str | None = None
    price: float | None = None
    price_basis: str | None = None      # "cc" / "hc" when the e-mail says so, else None (stored as rent_cc)
    surface: float | None = None
    rooms: int | None = None
    bedrooms: int | None = None
    city: str | None = None
    postal_code: str | None = None
    property_type: str | None = None
    thumbnail: str | None = None        # text only: never fetched
    snippet: str | None = None
    district: str | None = None         # neighbourhood named by the e-mail (-> `address`)
    agency: str | None = None           # advertiser, when the e-mail names it (-> `agency_name`)
    deal: str | None = None             # "buy": a sale (sale_rules.mail_deal); None: a rental, as before

    def record(self) -> dict:
        """Normalized listing fields (only what is known). A sale: `deal`, `price` (bounded) and the sale fields
        its lines state; never a rent column."""
        if self.deal == "buy":
            rec = {"url": self.url, "title": self.title, "surface": self.surface, "rooms": self.rooms,
                   "bedrooms": self.bedrooms, "city": self.city, "postal_code": self.postal_code,
                   "property_type": self.property_type, "thumbnail_url": self.thumbnail, "description": self.snippet,
                   "address": self.district, "agency_name": self.agency, "deal": "buy", "price_kind": "sale",
                   "price": sale_rules.bounded("price", self.price)}
            for k, v in sale_rules.text_fields(self.site, " \n ".join(x for x in (self.title, self.snippet) if x)).items():
                rec.setdefault(k, v)
            return {k: v for k, v in rec.items() if v is not None}
        rec = {"url": self.url, "title": self.title, "surface": self.surface, "rooms": self.rooms,
               "bedrooms": self.bedrooms, "city": self.city, "postal_code": self.postal_code,
               "property_type": self.property_type, "thumbnail_url": self.thumbnail, "description": self.snippet,
               "address": self.district, "agency_name": self.agency,
               # ASSUMPTION: the price of an alert is the rent with charges unless the e-mail says "HC"
               ("rent_hc" if self.price_basis == "hc" else "rent_cc"): self.price}
        return {k: v for k, v in rec.items() if v is not None}

    def merge(self, later: "ListingDraft") -> "ListingDraft":
        """This draft completed / overridden by a later e-mail about the same ad."""
        vals = asdict(self)
        vals.update({k: v for k, v in asdict(later).items() if v is not None})
        return ListingDraft(**vals)


def _title(block: Block) -> str | None:
    def ok(t):
        return 6 <= len(t) <= 160 and not CTA_RE.match(t) and re.search(r"[A-Za-zÀ-ÿ]{3}", t) \
            and not PRICE_RE.fullmatch(t)
    cands = sorted((t for t in block.link_texts if ok(t)), key=len, reverse=True)
    cands += [i["alt"] for i in block.images if i["in_link"] and ok(i["alt"])]
    cands += [l for l in block.lines if ok(l)]
    return cands[0] if cands else None


def _thumbnail(block: Block) -> str | None:
    def ok(i):
        if not re.match(r"https?://", i["src"], re.I):
            return False
        if str(i.get("width") or "").strip().rstrip("px") in ("0", "1", "2"):
            return False
        return not re.search(r"logo|pixel|spacer|icon|picto|track|open\b|\.gif(?:$|\?)", i["src"], re.I)
    imgs = [i for i in block.images if ok(i)]
    imgs.sort(key=lambda i: not i["in_link"])
    return imgs[0]["src"] if imgs else None


def draft_from_block(block: Block) -> ListingDraft:
    kind = sale_rules.mail_deal(block.ref.site, block.ref.url, " \n ".join(block.lines))
    f = extract_fields(block.lines, sale=kind == "buy")
    d = ListingDraft(block.ref.site, block.ref.id, block.ref.url, deal="buy" if kind == "buy" else None,
                     title=_title(block), price=f.get("price"),
                     price_basis=f.get("price_basis"), surface=f.get("surface"), rooms=f.get("rooms"),
                     bedrooms=f.get("bedrooms"), city=f.get("city"), postal_code=f.get("postal_code"),
                     property_type=f.get("property_type"), thumbnail=_thumbnail(block),
                     snippet=" · ".join(block.lines)[:500] or None)
    if d.city is None and d.postal_code is None and d.site == "seloger":
        # HYPOTHESIS: /annonces/locations/appartement/<city>-<department>/<district>/<id>.htm
        m = re.search(r"/([a-z][a-z0-9\-]*?)-(\d{2,3})/(?:[^/]+/)?\d{6,}\.htm$", d.url)
        if m:
            d.city = m.group(1).replace("-", " ").title()
    return d


@dataclass
class ParseResult:
    drafts: list[ListingDraft] = field(default_factory=list)
    problem: str | None = None          # why nothing (or not everything) could be read


def parse_generic(site: Site, msg) -> ParseResult:
    scan = scan_message(msg)
    blocks = [b for b in scan.blocks if b.ref.site == site.name]
    drafts = [draft_from_block(b) for b in blocks]
    if len(drafts) == 1:
        # an alert about a single ad often says the essentials in its subject
        d = drafts[0]
        f = extract_fields(_lines([_hdr(msg, "Subject")]), sale=d.deal == "buy")
        for k in ("price", "surface", "rooms", "bedrooms", "city", "postal_code", "property_type"):
            if getattr(d, k) is None and f.get(k) is not None:
                setattr(d, k, f[k])
    if drafts:
        return ParseResult(drafts)
    hosts = ", ".join(f"{h} x{n}" for h, n in scan.other_hosts.most_common(6))
    foreign = sorted(scan.sites() - {site.name})
    return ParseResult([], f"no {site.name} ad link recognised among {scan.n_links} links"
                       + (f" (ad links of: {', '.join(foreign)})" if foreign else "")
                       + (f"; link hosts: {hosts}" if hosts else ""))


# ---- SeLoger alerts (written against the real e-mails of 2026-11-12; structure in SCHEMA.md) -----------------
# anchor names: `adprice` (single ad), `adprice1_3` (ad 1 of 3), `adprice1_10&ssa_id=<saved search id>` (digest)
SL_PART_RE = re.compile(r"^ad(image|price|pricechange|type|criteria|location|button)(\d+_\d+)?(?:[&?;#].*)?$")
SL_AGENCY_SUBJECT_RE = re.compile(r"^(.{2,80}?) vous adresse ses derni[èe]res exclusivit[ée]s\b", re.I)
SL_REAL_URL_RE = re.compile(r"https://www\.seloger\.com/annonces?/[^\s\"'<>]+")
SL_IMAGE_RE = re.compile(r"^https://cdnihddipa\.cloudimg\.io/[^?\s]*?([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\.[a-z]+(?:\?[^\s]*)?$")
PLACEHOLDER = "img-"                # id of a SeLoger listing known only by a picture of the ad (no ad address in the mail)


def _sl_items(html: str | None) -> list[dict]:
    """One dict per ad block of a SeLoger alert: the anchors are named `ad<part><i>_<n>` (`adprice1_3`...; no
    suffix when the mail holds a single ad). {"index", "parts": {part: text}, "href", "image"}."""
    if not html or "name=\"ad" not in html and "name='ad" not in html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    items: dict[str, dict] = {}
    for a in soup.find_all("a", attrs={"name": SL_PART_RE}):
        m = SL_PART_RE.match(a["name"])
        it = items.setdefault(m.group(2) or "", {"index": m.group(2) or "", "parts": {}, "href": None, "image": None})
        it["parts"].setdefault(m.group(1), re.sub(r"\s+", " ", a.get_text(" ").replace("\u00a0", " ")).strip())
        href = (a.get("href") or "").strip()
        if href.startswith("https://") and (it["href"] is None or m.group(1) == "button"):
            it["href"] = href
        if m.group(1) == "image":
            td = a.find_parent("td", attrs={"background": True})
            if td is not None and SL_IMAGE_RE.match(td["background"].strip()):
                it["image"] = td["background"].strip()
    return [it for it in items.values() if "price" in it["parts"] or "location" in it["parts"]]


def parse_seloger(msg) -> ParseResult:
    """SeLoger alert ("N nouvelles annonces", the digest "N annonces correspondant à votre recherche", "Baisse de
    prix", partner "exclusivité"). Every visible link is an
    opaque click-tracking address (`click.by.seloger.com/?qs=<token>`), never followed. The ad's own address is
    only written by the price-drop alert, in a conditional comment for Outlook (`utm_term=<i>_<n>` tells which
    block); otherwise the ad is identified by its picture: id `img-<picture key>`, and the click address as URL
    (for the owner's browser). The price is stated "charges comprises" by the new-ad alert."""
    html, text = bodies(msg)
    items = _sl_items(html)
    if not items:
        return parse_generic(SITE_BY_NAME["seloger"], msg)
    agency = SL_AGENCY_SUBJECT_RE.match(_hdr(msg, "Subject")) if len(items) == 1 else None
    real: dict[str, AdRef] = {}
    for u in SL_REAL_URL_RE.findall((html or "") + "\n" + (text or "")):
        ref = _direct_ad(u.replace("&amp;", "&"))
        if ref is not None:
            term = re.search(r"[?&]utm_term=(\d+_\d+)", u.replace("&amp;", "&"))
            real.setdefault(term.group(1) if term else "", ref)
    drafts, missing = [], 0
    for it in items:
        parts = it["parts"]
        ref = real.get(it["index"]) or (next(iter(real.values())) if len(items) == 1 and len(real) == 1 else None)
        thumb = None
        if it["image"]:
            thumb = re.sub(r"[?&](?:h|w)=\d+", "", it["image"])
        key = SL_IMAGE_RE.match(it["image"]).group(1) if it["image"] else None
        if ref is not None:
            ext_id, url = ref.id, ref.url
        elif key and it["href"] and _in_domain(_host(it["href"]), "seloger.com"):
            ext_id, url = PLACEHOLDER + key, it["href"]
        else:
            missing += 1
            continue
        d = ListingDraft("seloger", ext_id, url, thumbnail=thumb, agency=agency.group(1).strip() if agency else None)
        price_text = parts.get("price") or ""
        kind = sale_rules.mail_deal("seloger", ref.url if ref is not None else None,
                                    " \n ".join(str(parts.get(k) or "") for k in ("type", "price", "criteria")))
        if kind == "buy":
            d.deal = "buy"
        m = re.search(r"(\d[\d \u00a0\u202f.]*)(?:,(\d{1,2}))?\s*€", price_text)
        if m:
            d.price = float(re.sub(r"[ .\u00a0\u202f]", "", m.group(1)) + ("." + m.group(2) if m.group(2) else ""))
            if d.deal == "buy":
                d.price = sale_rules.bounded("price", d.price)
            low = price_text.lower()
            d.price_basis = "cc" if "charges comprises" in low or re.search(r"\bcc\b", low) else (
                "hc" if re.search(r"hors charges|plus charges|\bhc\b|\+ ?ch", low) else None)
        f = extract_fields(_lines([parts.get("criteria") or ""]))
        d.surface, d.rooms, d.bedrooms = f.get("surface"), f.get("rooms"), f.get("bedrooms")
        title = parts.get("type")
        if title and title.upper() not in ("APARTMENT", "HOUSE"):
            d.title = title
        if title:                                   # only a title that starts with the kind of dwelling says it
            t = title.strip().lower()
            d.property_type = "flat" if t.startswith(("appartement", "apartment", "studio", "duplex")) else (
                "house" if t.startswith(("maison", "house", "villa")) else None)
        m = re.match(r"^(?:(.+), )?([^,]+?) \((\d{5})\)$", parts.get("location") or "")
        if m:
            d.district, d.city, d.postal_code = m.group(1), m.group(2).strip(), m.group(3)
        drafts.append(d)
    # `<i>_<n>`: n = the number of ads of the message; the subject announces it too ("10 annonces ...")
    announced = max([int(it["index"].partition("_")[2]) for it in items if it["index"]] or [0])
    m = re.match(r"\s*(\d{1,3}) (?:nouvelles? )?annonces?\b", _hdr(msg, "Subject"), re.I)
    announced = max(announced, int(m.group(1)) if m else 0)
    problems = []
    if missing:
        problems.append(f"{missing} ad block(s) without ad address nor picture")
    if announced > len(items):
        problems.append(f"{len(items)} ad block(s) found, {announced} announced")
    return ParseResult(drafts, "; ".join(problems) or None)


def resolve_placeholder(conn, site: str, external_id: str) -> str:
    """Id under which a picture-identified SeLoger ad must be stored: the listing whose pictures hold this picture
    (it was captured in the owner's browser, or named by an e-mail that gave its address), else the placeholder."""
    if site != "seloger" or not external_id.startswith(PLACEHOLDER):
        return external_id
    key = external_id[len(PLACEHOLDER):]
    row = conn.execute(
        "SELECT source_id FROM listings WHERE source='seloger' AND source_id NOT LIKE 'img-%' "
        "AND (photos LIKE ? OR thumbnail_url LIKE ?) ORDER BY id LIMIT 1", (f"%{key}%", f"%{key}%")).fetchone()
    return row[0] if row else external_id


# ---- PAP alerts (written against the 14 real e-mails of 2026-11-16 / 17; structure in SCHEMA.md) --------------
# One e-mail = ONE ad. Sender `users-alertes@pap.fr`, subject "Alerte email : Appartement 4 pièces Ville-Exemple
# (78999)" / "Alerte email : Maison Bourg-Exemple (95)". HTML part: a heading (`.pap-title`: "Un 4 pièces de 90 m² se
# libère à Ville-Exemple (78999)"), then ONE card = a table whose two links are the ad's — DIRECT links, no
# click-tracking wrapper: `https://www.pap.fr/annonces/-r<digits>?a=<alert id>&email=…&md5=…&utm_*` (no slug; the
# query is personal and dropped) — around a picture (`cdn.pap.fr/photos/pap/<aa>/<bb>/<32 hex>/<x>-p5.jpg`, or an
# older `static.pap.fr/photos/<ref>.thumb.jpg`; sometimes none) and three lines: "Location appartement ·
# Ville-Exemple (78999)", "1.850 € / mois" (nothing about the charges), "4 pièces · 90 m²"; optional badge "Annonce
# Exclusive". No text of the ad, no bedroom count. The rest (Pass Prioritaire, webinar, footer) is the site's own
# promotion and is never read. Text part: the same four lines and the link.
PAP_PHOTO_RE = re.compile(r"^https://(?:cdn|static)\.pap\.fr/photos/[^\s?#]+\.(?:jpe?g|png|webp)$", re.I)
PAP_KIND_RE = re.compile(r"\bLocation\s+(appartement|maison|studio|duplex|loft)\b", re.I)
# a sale alert (HYPOTHESIS, sale_rules.PAP "mail"): "Vente appartement · Ville-Exemple (78999)", "250.000 €"
PAP_SALE_KIND_RE = re.compile(r"\bVente\s+(appartement|maison|studio|duplex|loft)\b", re.I)


PAP_PER_MONTH_RE = re.compile(r"(€|euros?|EUR)\s*/\s*mois\b", re.I)


def _pap_draft(ref: AdRef, lines: list[str], thumbnail: str | None) -> ListingDraft | None:
    # "1.850 € / mois": PRICE_RE refuses an amount followed by "/ m…" (a price per m²); a rent per month is the price
    sale = sale_rules.mail_deal("pap", ref.url, " \n ".join(lines)) == "buy"
    f = extract_fields([PAP_PER_MONTH_RE.sub(r"\1", l) for l in lines], sale=sale)
    if f.get("price") is None and f.get("surface") is None and f.get("city") is None:
        return None
    m = (PAP_SALE_KIND_RE if sale else PAP_KIND_RE).search(" \n ".join(lines))
    kind = m.group(1).capitalize() if m else None
    if kind:
        f["property_type"] = "house" if kind == "Maison" else "flat"
    title = None
    if kind and f.get("rooms") and f.get("surface"):
        title = f"{kind} {f['rooms']} pièces {f['surface']:g} m²"      # same wording as a result card (capture_parsers)
    return ListingDraft(ref.site, ref.id, ref.url, deal="buy" if sale else None, title=title, price=f.get("price"),
                        price_basis=None if sale else f.get("price_basis"),
                        surface=f.get("surface"), rooms=f.get("rooms"), bedrooms=f.get("bedrooms"), city=f.get("city"),
                        postal_code=f.get("postal_code"), property_type=f.get("property_type"), thumbnail=thumbnail)


def parse_pap(msg) -> ParseResult:
    """The ad of a PAP alert: its card only (no `snippet`: the e-mail quotes no text of the ad, and the lines around
    the card are the site's promotion). A message of another shape goes through the generic machinery."""
    html, text = bodies(msg)
    drafts: dict[str, ListingDraft] = {}
    if html:
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.find_all("a", href=True):
            ref = _direct_ad(a["href"])
            if ref is None or ref.site != "pap" or ref.id in drafts:
                continue
            card = None
            for t in a.find_parents("table"):                 # smallest table holding the ad's links AND a price
                ids = {r.id for r in (_direct_ad(x["href"]) for x in t.find_all("a", href=True)) if r is not None}
                if ids != {ref.id}:
                    break
                if PAP_PER_MONTH_RE.search(t.get_text(" ")) or PRICE_RE.search(t.get_text(" ")):
                    card = t
                    break
            if card is None:
                continue
            lines = [l for l in _lines(card.stripped_strings) if not CTA_RE.match(l)]
            pics = [i.get("src") for i in card.find_all("img") if PAP_PHOTO_RE.match(i.get("src") or "")]
            d = _pap_draft(ref, lines, pics[0] if pics else None)
            if d is not None:
                drafts[ref.id] = d
    if not drafts and text:
        # text part: "Location appartement / Ville-Exemple (78999) / 4 pièces - 90 m² / 1.850 € / mois", then the link
        t = BeautifulSoup(text, "html.parser").get_text() if "&" in text else text          # "&nbsp;&euro;" are written as entities
        blocks = re.split(r"\n\s*\n", t)
        for i, b in enumerate(blocks):
            for u in re.findall(r"https?://[^\s<>\"']+", b):
                ref = _direct_ad(u)
                if ref is None or ref.site != "pap" or ref.id in drafts:
                    continue
                # the ad's own block starts with a line that is nothing but "Location <kind>" (the sentence above
                # it quotes the criteria of the SEARCH, prices and surfaces included)
                prev = next((x for x in reversed(blocks[:i]) if PAP_KIND_RE.fullmatch(x.strip().split("\n")[0].strip())
                             or PAP_SALE_KIND_RE.fullmatch(x.strip().split("\n")[0].strip())), "")
                if PAP_PER_MONTH_RE.search(prev) or PRICE_RE.search(prev):
                    d = _pap_draft(ref, _lines(prev.split("\n")), None)
                    if d is not None:
                        drafts[ref.id] = d
    if drafts:
        return ParseResult(list(drafts.values()))
    return parse_generic(SITE_BY_NAME["pap"], msg)


# Site-specific parsers, written against real samples: {kind: fn(message) -> ParseResult}. A kind without an
# entry uses the generic machinery above.
PARSERS: dict = {"seloger_alert": parse_seloger, "pap_alert": parse_pap}


def parse_report(kind: str, msg) -> ParseResult:
    site = SITE_BY_KIND.get(kind)
    if site is None:
        return ParseResult()
    res = PARSERS[kind](msg) if kind in PARSERS else parse_generic(site, msg)
    # whatever the parser, a listing is only accepted with a link to the site itself
    # (a picture-identified SeLoger ad: the site's own click-tracking address, the only one the e-mail holds)
    res.drafts = [d for d in res.drafts if d.site == site.name and d.external_id and (
        _direct_ad(d.url) or (d.external_id.startswith(PLACEHOLDER) and _in_domain(_host(d.url), site.domain)))]
    return res


def parse(kind: str, msg) -> list[ListingDraft]:
    """Listings described by an alert e-mail of this kind ([] for any other kind). No network access."""
    return parse_report(kind, msg).drafts


# ---- classification ------------------------------------------------------------------------------
VERIFICATION_RE = re.compile(
    r"\bcode\b|v[ée]rifi|confirm|\bvalid(?:ez|er|ation)\b|\bactiv(?:ez|er|ation)\b|mot de passe|bienvenue|"
    r"inscription|cr[ée]ation de (?:votre )?compte|a bien [ée]t[ée] (?:cr[ée][ée]e|enregistr[ée]e|activ[ée]e)|"
    # the site confirms that a saved search / alert was set up: it lists no ad (real PAP mail of 2026-11-16,
    # "Création de votre alerte e-mail": one link to the search, one to delete the alert; "Suppression de votre
    # alerte e-mail": no link)
    r"(?:cr[ée]ation|enregistrement|suppression) de (?:votre |l')alerte", re.I)
ALERT_RE = re.compile(
    r"alerte|nouvelles? annonces?|nouveaux? biens?|annonces? (?:qui )?correspond|recherches? sauvegard[ée]e|"
    r"votre recherche|baisse de prix|nouveaut[ée]s", re.I)
JINKA_CODE_RE = re.compile(r"\bcode\b|connexion|connecter|\blogin\b|lien magique|magic link", re.I)


def classify(sender: str, subject: str, ad_sites=()) -> str:
    """Kind of a message from its sender address, its subject and the sites whose ad links it holds."""
    domain = sender.rpartition("@")[2]
    if _in_domain(domain, "jinka.fr"):
        return "jinka_code" if JINKA_CODE_RE.search(subject) else "other"
    site = next((s for s in SITES if _in_domain(domain, s.domain)), None)
    if site is not None and site.name in ad_sites:
        return site.kind                                 # it lists ads of its own site: an alert, whatever the subject
    if VERIFICATION_RE.search(subject):
        return "verification"
    if site is not None and ALERT_RE.search(subject):
        return site.kind                                 # alert without readable ad link: reported by `status`
    return "other"


def classify_message(msg) -> str:
    sites = scan_message(msg).sites()
    sender = sender_of(msg)
    if _in_domain(sender.rpartition("@")[2], "seloger.com") and _sl_items(bodies(msg)[0]):
        sites.add("seloger")                     # ad blocks of a SeLoger alert (their links are opaque)
    return classify(sender, _hdr(msg, "Subject"), sites)


# ---- IMAP (read-only) ----------------------------------------------------------------------------
def read_env(path) -> dict:
    out = {}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as e:
        raise MailError(f"credentials file not readable ({type(e).__name__})") from None
    for m in re.finditer(r"^\s*(?:export\s+)?([A-Z_]+)\s*=\s*(.*?)\s*$", text, re.M):
        v = m.group(2)
        out[m.group(1)] = v[1:-1] if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'" else v
    return out


def _quote(folder: str) -> str:
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


class _VerifiedImap(imaplib.IMAP4_SSL):
    """IMAP4_SSL whose certificate is checked against `tls_hostname` instead of the host connected to, for a
    server whose certificate names another host of the same owner. Verification itself is never relaxed."""

    def __init__(self, host, port, context, timeout, tls_hostname=None):
        self._tls_hostname = tls_hostname or host
        super().__init__(host, port, ssl_context=context, timeout=timeout)

    def _create_socket(self, timeout):
        sock = imaplib.IMAP4._create_socket(self, timeout)
        return self.ssl_context.wrap_socket(sock, server_hostname=self._tls_hostname)


class ImapMailbox:
    """The few IMAP commands the poller needs. Only LOGIN, EXAMINE (read-only SELECT), UID SEARCH,
    UID FETCH BODY.PEEK[] and LOGOUT are ever sent: flags stay as they are, nothing is moved or deleted."""

    def __init__(self, host: str, port: int, user: str, password: str, timeout: float = 30, factory=None,
                 tls_hostname: str | None = None):
        self._secret = password
        try:
            if factory is None:
                self.imap = _VerifiedImap(host, int(port), ssl.create_default_context(), timeout, tls_hostname)
            else:
                self.imap = factory(host, int(port))
            self.imap.login(user, password)
        except Exception as e:
            raise MailError(f"IMAP login failed: {self._clean(e)}") from None

    def _clean(self, e) -> str:
        text = f"{type(e).__name__}: {e.decode(errors='replace') if isinstance(e, bytes) else e}"
        return text.replace(self._secret, "***")[:300] if self._secret else text[:300]

    def open(self, folder: str) -> int:
        """Select the folder read-only; returns its UIDVALIDITY."""
        try:
            typ, data = self.imap.select(_quote(folder), readonly=True)
            if typ != "OK":
                raise MailError(f"cannot open folder {folder!r}: {self._clean(data[0] if data else typ)}")
            _, val = self.imap.response("UIDVALIDITY")
            if not val or val[0] is None:
                raise MailError(f"folder {folder!r}: no UIDVALIDITY")
            return int(val[0])
        except MailError:
            raise
        except Exception as e:
            raise MailError(f"cannot open folder {folder!r}: {self._clean(e)}") from None

    def uids(self) -> list[int]:
        try:
            typ, data = self.imap.uid("SEARCH", "ALL")
            if typ != "OK":
                raise MailError("UID SEARCH refused")
            return sorted(int(x) for x in (data[0] or b"").split())
        except MailError:
            raise
        except Exception as e:
            raise MailError(f"UID SEARCH failed: {self._clean(e)}") from None

    def fetch(self, uid: int) -> bytes:
        try:
            typ, data = self.imap.uid("FETCH", str(int(uid)), "(BODY.PEEK[])")
            for item in data or []:
                if isinstance(item, tuple) and len(item) == 2 and isinstance(item[1], (bytes, bytearray)):
                    return bytes(item[1])
            raise MailError(f"message {uid}: empty answer ({typ})")
        except MailError:
            raise
        except Exception as e:
            raise MailError(f"message {uid}: fetch failed: {self._clean(e)}") from None

    def logout(self) -> None:
        try:
            self.imap.logout()
        except Exception:
            pass


def mail_conf(cfg: Config) -> dict:
    """[mail] of Config.raw over the defaults. Server defaults (port, folders, sites): deploy.MAIL_DEFAULTS only."""
    from .deploy import MAIL_DEFAULTS
    conf = {"host": None, "dir": "../var/mail", "max_messages_per_run": 200, "timeout_seconds": 30,
            **json.loads(json.dumps(MAIL_DEFAULTS))}
    conf.update(cfg.raw.get("mail", {}))
    return conf


def mail_dir(cfg: Config) -> Path:
    p = Path(mail_conf(cfg)["dir"])
    return p if p.is_absolute() else (cfg.base / p).resolve()


USER_VAR, PASSWORD_VAR = "AFFUT_IMAP_USER", "AFFUT_IMAP_PASSWORD"
_FILE_KEYS = {USER_VAR: (USER_VAR, "IMAP_USER"), PASSWORD_VAR: (PASSWORD_VAR, "IMAP_PASSWORD")}
_warned_env_file: set = set()


def imap_credentials(conf: dict, secret, base: Path) -> tuple[str | None, str | None, dict]:
    """(user, password, origin) of the mailbox. `secret(name)`: the deploy's environment (deploy.Deploy.secret).
    AFFUT_IMAP_USER / AFFUT_IMAP_PASSWORD from the environment first; then, deprecated, the `env_file` of
    [sources.mail] (KEY=value; AFFUT_IMAP_* or the former IMAP_USER / IMAP_PASSWORD), variable by variable. No
    default file. `origin`: {var: "env" | "env_file" | None}; nothing here ever prints a value."""
    values = {v: secret(v) or None for v in _FILE_KEYS}
    origin = {v: ("env" if values[v] else None) for v in _FILE_KEYS}
    if conf.get("env_file") and not all(values.values()):
        p = Path(conf["env_file"]).expanduser()
        p = p if p.is_absolute() else Path(base) / p
        if str(p) not in _warned_env_file:
            _warned_env_file.add(str(p))
            log.warning("[sources.mail] env_file is deprecated: put %s and %s in the secrets file of the deploy "
                        "(environment) instead", USER_VAR, PASSWORD_VAR)
        env = read_env(p)
        for var, keys in _FILE_KEYS.items():
            if not values[var]:
                values[var] = next((env[k] for k in keys if env.get(k)), None)
                origin[var] = "env_file" if values[var] else None
    return values[USER_VAR], values[PASSWORD_VAR], origin


def _secret_of(cfg: Config):
    d = getattr(cfg, "deploy", None)
    return d.secret if d is not None else (lambda name: os.environ.get(name) or None)


def mask_user(user: str | None) -> str:
    """A login shown without giving it away: "a***@example.org", "a***"."""
    if not user:
        return "-"
    name, at, domain = user.partition("@")
    return f"{name[:1]}***{at}{domain}"


def open_mailbox(cfg: Config, factory=None) -> ImapMailbox:
    conf = mail_conf(cfg)
    if not conf.get("host"):
        raise MailError("no [sources.mail] host configured")
    user, password, _ = imap_credentials(conf, _secret_of(cfg), cfg.base)
    missing = [v for v, x in ((USER_VAR, user), (PASSWORD_VAR, password)) if not x]
    if missing:
        raise MailError(f"{' and '.join(missing)} not set (secrets file of the deploy)")
    return ImapMailbox(conf["host"], conf["port"], user, password, float(conf.get("timeout_seconds", 30)),
                       factory=factory, tls_hostname=conf.get("tls_hostname"))


# ---- ingestion -----------------------------------------------------------------------------------
def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path, 0o700)


def _write_private(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    os.replace(tmp, path)


def ingest(conn, root: Path, folder: str, uidvalidity: int, uid: int, raw: bytes, now: str) -> int | None:
    """Record one raw message and save it under <root>/<yyyy-mm>/<id>.eml. Returns its id, or None when this
    (folder, UIDVALIDITY, UID) is already known. A message already ingested under another UID (moved between
    folders, UIDVALIDITY reset) only gets a row pointing to the first one (`dup_of`). The caller commits."""
    if conn.execute("SELECT 1 FROM mail_messages WHERE folder=? AND uidvalidity=? AND uid=?",
                    (folder, uidvalidity, uid)).fetchone():
        return None
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    digest = hashlib.sha256(raw).hexdigest()
    message_id = _hdr(msg, "Message-ID") or None
    dup = conn.execute("SELECT id, kind FROM mail_messages WHERE dup_of IS NULL AND (sha256=? OR "
                       "(? IS NOT NULL AND message_id=?)) ORDER BY id LIMIT 1",
                       (digest, message_id, message_id)).fetchone()
    cur = conn.execute(
        "INSERT INTO mail_messages(folder, uidvalidity, uid, message_id, sender, subject, date, auth, size, sha256, "
        "fetched_at, dup_of, kind) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (folder, uidvalidity, uid, message_id, sender_of(msg) or None, _hdr(msg, "Subject")[:500] or None,
         date_of(msg), None, len(raw), digest, now, dup["id"] if dup else None,
         dup["kind"] if dup else "other"))
    mid = cur.lastrowid
    if dup is None:
        rel = f"{now[:7]}/{mid}.eml"
        _private_dir(root)
        _private_dir(root / now[:7])
        _write_private(root / rel, raw)
        conn.execute("UPDATE mail_messages SET path=? WHERE id=?", (rel, mid))
    return mid


def fetch_folder(conn, mailbox, root: Path, folder: str, cap: int, now_fn=utcnow) -> int:
    uidvalidity = mailbox.open(folder)
    known = {r[0] for r in conn.execute("SELECT uid FROM mail_messages WHERE folder=? AND uidvalidity=?",
                                        (folder, uidvalidity))}
    n = 0
    for uid in [u for u in mailbox.uids() if u not in known][:cap]:
        raw = mailbox.fetch(uid)
        try:
            if ingest(conn, root, folder, uidvalidity, uid, raw, now_fn()) is not None:
                n += 1
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return n


# ---- parse + store -------------------------------------------------------------------------------
def _process(conn, cfg: Config, rows, run_ids: dict, reparse: bool, now_fn) -> dict:
    """Classify and parse the given `mail_messages` rows (oldest first), then upsert each listing once, from
    its drafts merged in message order (a later e-mail completes / overrides an earlier one)."""
    root = mail_dir(cfg)
    stats = {"processed": 0, "kinds": Counter(), "unparsed_alerts": Counter(), "errors": 0, "touched": set(),
             "sites": defaultdict(lambda: dict(n_seen=0, n_new=0, n_changed=0, n_out_of_scope=0, messages=0))}
    merged: dict[tuple, dict] = {}
    keys_of: dict[int, list[tuple]] = {}
    for row in rows:
        now = now_fn()
        kind, n, error = row["kind"], None, None
        try:
            msg = email.message_from_bytes((root / row["path"]).read_bytes(), policy=email.policy.default)
            kind = classify_message(msg)
            auth = auth_of(msg, mail_conf(cfg).get("authserv_id"))
            conn.execute("UPDATE mail_messages SET auth=? WHERE id=?", (auth, row["id"]))
            site = SITE_BY_KIND.get(kind)
            if site is not None:
                res = parse_report(kind, msg)
                n, error = len(res.drafts), res.problem
                if res.drafts and auth_failed(auth, site.domain):
                    # spoofed sender, as far as the receiving server can tell: nothing is stored from it
                    n, error, res.drafts = 0, f"not authenticated as {site.domain} ({auth}): listings ignored", []
                if n == 0:
                    error = error or "no listing recognised"
                    stats["unparsed_alerts"][site.name] += 1
                stats["sites"][site.name]["messages"] += 1
                keys_of[row["id"]] = []
                for d in res.drafts:
                    key = (d.site, d.external_id)
                    keys_of[row["id"]].append(key)
                    if key in merged:
                        merged[key]["draft"] = merged[key]["draft"].merge(d)
                        merged[key]["mails"].append(row["id"])
                    else:
                        merged[key] = {"draft": d, "mails": [row["id"]], "first_fetched": row["fetched_at"]}
        except Exception as e:
            log.exception("mail %s: not parsed", row["id"])
            error = f"{type(e).__name__}: {e}"[:500]
            stats["errors"] += 1
            if kind in ALERT_KINDS:
                n = 0
        stats["processed"] += 1
        stats["kinds"][kind] += 1
        conn.execute("UPDATE mail_messages SET kind=?, parsed_at=?, parser_version=?, n_listings=?, n_stored=?, "
                     "error=? WHERE id=?", (kind, now, PARSER_VERSION, n, 0 if n is not None else None, error,
                                            row["id"]))
        conn.execute("UPDATE mail_messages SET kind=? WHERE dup_of=?", (kind, row["id"]))
        conn.commit()

    stored: set[tuple] = set()
    for key, m in merged.items():
        site, sid = key
        c = stats["sites"][site]
        try:
            if site not in run_ids:
                run_ids[site] = _start_run(conn, site, now_fn())
            now = now_fn()
            rec = m["draft"].record()
            real = resolve_placeholder(conn, site, sid)
            if real != sid:                              # known ad: its own address is kept
                sid = real
                rec.pop("url", None)
                rec.pop("thumbnail_url", None)
            sig = signature(rec)
            row = get_listing(conn, site, sid)
            if row is not None and deal_mod.of(row) != deal_mod.of(rec):
                # the same ad id, named as the other kind (rent / sale): the stored row is left as it is
                conn.execute("INSERT OR REPLACE INTO scope_skips(source, source_id, search_sig, reason, decided_at) "
                             "VALUES (?,?,?,?,?)", (site, sid, sig, f"deal:{deal_mod.of(rec)}", now))
                c["n_out_of_scope"] += 1
                conn.commit()
                continue
            if row is not None and "capture" in (row["raw_json"] or ""):
                # the listing is also known from a browser capture, which says more than an e-mail: the e-mail
                # only brings what changes (the rent, or the price of a sale) and never replaces a full text by its own line
                rec = {k: v for k, v in rec.items() if k in (("price",) if rec.get("deal") == "buy" else ("rent_cc", "rent_hc"))}
                if row["rent_hc"] is None and row["rent_cc"] is not None:
                    # the capture gave one rent, as "with charges" (often its assumption): an e-mail rent labelled
                    # "plus charges" is not written next to it (the pair would read as charges = 0)
                    rec.pop("rent_hc", None)
            if row is None:
                skip = conn.execute("SELECT search_sig, reason FROM scope_skips WHERE source=? AND source_id=?",
                                    (site, sid)).fetchone()
                # a `deal:` verdict depends on the kind searched, not on the ad: decided again
                same = skip and skip[0] == sig and not str(skip[1] or "").startswith("deal:")
                scope, reason = (False, None) if same else scope_check(cfg, rec)
                if scope is False:                       # unknown commune / rooms / surface (None) is stored
                    if reason:
                        conn.execute("INSERT OR REPLACE INTO scope_skips(source, source_id, search_sig, reason, "
                                     "decided_at) VALUES (?,?,?,?,?)", (site, sid, sig, reason, now))
                    c["n_out_of_scope"] += 1
                    conn.commit()
                    continue
            mails = m["mails"]
            if row is not None:
                try:
                    old = (json.loads(row["raw_json"] or "{}").get("mail") or {}).get("mail_ids") or []
                except ValueError:
                    old = []
                mails = sorted(set(old) | set(mails))[-50:]
            # first sight during a reparse: the listing was detected when its e-mail was fetched
            when = m["first_fetched"] if (reparse and row is None) else now
            lid, state = upsert_listing(conn, run_ids[site], when, site, sid, canonicalize(cfg.commune_index, rec),
                                        {"mail": {"mail_ids": mails, "draft": {k: v for k, v in asdict(m["draft"]).items()
                                                                                   if k != "deal" or v is not None}}}, sig,
                                        seen=not reparse)
            conn.commit()
            stored.add(key)
            c["n_seen"] += 1
            if state == "new":
                c["n_new"] += 1
            elif state == "changed":
                c["n_changed"] += 1
            if state != "same":
                stats["touched"].add(lid)
        except Exception:
            conn.rollback()
            log.exception("mail: listing %s %s not stored", site, sid)
            stats["errors"] += 1
    for mid, keys in keys_of.items():
        conn.execute("UPDATE mail_messages SET n_stored=? WHERE id=?", (sum(k in stored for k in set(keys)), mid))
    conn.commit()
    return stats


def _start_run(conn, site: str, now: str) -> int:
    rid = conn.execute("INSERT INTO runs(source, started_at) VALUES (?,?)", (site, now)).lastrowid
    conn.commit()
    return rid


@contextmanager
def _poll_lock(root: Path):
    _private_dir(root)
    fd = os.open(root / "poll.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        os.close(fd)


def poll(conn, cfg: Config, reparse: bool = False, mailbox=None, now_fn=utcnow, site: str | None = None) -> dict:
    """Fetch the new messages, parse what is not parsed yet and store the listings. Idempotent.

    `reparse=True`: no IMAP connection; every stored .eml is classified and parsed again. With `site` (reparse
    only): the alert e-mails of that site alone — after ITS parser changed. A full reparse also writes again the
    rent each old e-mail quoted on the listings of the other sites.
    Returns {"runs": [<runs row>, ...], "fetched": {folder: n}, "kinds": {...}, "errors": [...], ...}.
    One `runs` row per configured site (and per other site that yielded a listing), always with
    `search_complete = 0`: a mail run can never mark a listing missing or removed.
    """
    root = mail_dir(cfg)
    with _poll_lock(root) as locked:
        if not locked:
            log.info("mail: another poll is running, nothing done")
            return {"runs": [], "skipped": "another mail poll is running", "fetched": {}, "kinds": {}, "errors": []}
        return _poll(conn, cfg, root, reparse, mailbox, now_fn, site if reparse else None)


def _poll(conn, cfg, root, reparse, mailbox, now_fn, site=None) -> dict:
    conf = mail_conf(cfg)
    if site is not None and site not in SITE_BY_NAME:
        raise MailError(f"unknown site {site!r}")
    run_ids = {s: _start_run(conn, s, now_fn()) for s in conf["sites"] if s in SITE_BY_NAME and site in (None, s)}
    errors: list[str] = []
    fetched: dict[str, int] = {}
    if not reparse:
        try:
            mb = mailbox or open_mailbox(cfg)
            try:
                for folder in conf["folders"]:
                    try:
                        fetched[folder] = fetch_folder(conn, mb, root, folder, int(conf["max_messages_per_run"]),
                                                       now_fn)
                    except MailError as e:
                        errors.append(str(e))
                    except Exception as e:
                        errors.append(f"{folder}: {type(e).__name__}: {e}"[:300])
            finally:
                mb.logout()
        except MailError as e:
            errors.append(str(e))
    where = ("dup_of IS NULL AND path IS NOT NULL" if reparse else
             "dup_of IS NULL AND path IS NOT NULL AND (parsed_at IS NULL OR (kind LIKE '%\\_alert' ESCAPE '\\' "
             f"AND (n_listings = 0 OR error IS NOT NULL) AND COALESCE(parser_version, 0) < {PARSER_VERSION}))")
    args = ()
    if site is not None:
        where, args = where + " AND kind = ?", (SITE_BY_NAME[site].kind,)
    rows = conn.execute(f"SELECT * FROM mail_messages WHERE {where} ORDER BY id", args).fetchall()
    stats = _process(conn, cfg, rows, run_ids, reparse, now_fn)

    runs = []
    for site, rid in run_ids.items():
        c = stats["sites"][site]
        errs = list(errors)
        if stats["unparsed_alerts"][site]:
            errs.append(f"{stats['unparsed_alerts'][site]} alert e-mail(s) without any listing recognised")
        notes = {"channel": "mail", "reparse": reparse, "messages_fetched": sum(fetched.values()),
                 "alert_messages": c["messages"]}
        conn.execute(
            "UPDATE runs SET finished_at=?, status=?, search_complete=0, requests=?, n_seen=?, n_new=?, n_changed=?, "
            "n_out_of_scope=?, error=?, notes=? WHERE id=?",
            (now_fn(), "failed" if errors else "ok", sum(fetched.values()), c["n_seen"], c["n_new"], c["n_changed"],
             c["n_out_of_scope"], "; ".join(errs)[:2000] or None, json.dumps(notes), rid))
        conn.commit()
        runs.append(dict(conn.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()))
    if stats["touched"]:
        try:
            from .features.compute import compute_for
            compute_for(conn, cfg, stats["touched"])
        except Exception:
            log.exception("mail: feature computation failed")
    out = {"runs": runs, "fetched": fetched, "processed": stats["processed"], "kinds": dict(stats["kinds"]),
           "errors": errors, "parse_errors": stats["errors"], "unparsed_alerts": dict(stats["unparsed_alerts"]),
           "listings": {s: {k: v for k, v in c.items() if k != "messages"} for s, c in stats["sites"].items()}}
    log.info("mail: fetched=%s processed=%s kinds=%s listings=%s unparsed_alerts=%s%s", fetched, out["processed"],
             out["kinds"], out["listings"], out["unparsed_alerts"], f" errors={errors}" if errors else "")
    return out


# ---- status --------------------------------------------------------------------------------------
def mail_status(conn, detail: bool = True) -> dict | None:
    """Mailbox channel summary for `status` and the read layer. `unparsed_alerts` is what must be looked at:
    alert e-mails in which no listing was recognised. Without `detail`: no subject, no sender."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='mail_messages'").fetchone():
        return None
    base = "FROM mail_messages WHERE dup_of IS NULL"
    kinds = {r[0]: {"messages": r[1], "listings": r[2], "stored": r[3]} for r in conn.execute(
        f"SELECT kind, COUNT(*), SUM(n_listings), SUM(n_stored) {base} GROUP BY kind ORDER BY kind")}
    last = conn.execute("SELECT MAX(fetched_at), MAX(date), COUNT(*) FROM mail_messages").fetchone()
    cols = "id, kind, date, folder, error" + (", subject, sender" if detail else "")
    unparsed = [dict(r) for r in conn.execute(
        f"SELECT {cols} {base} AND kind LIKE '%\\_alert' ESCAPE '\\' AND parsed_at IS NOT NULL "
        "AND COALESCE(n_listings, 0) = 0 ORDER BY id DESC LIMIT 20")]
    out = {"messages": last[2], "last_fetched_at": last[0], "last_message_date": last[1], "kinds": kinds,
           "pending": conn.execute(f"SELECT COUNT(*) {base} AND parsed_at IS NULL").fetchone()[0],
           "failed": conn.execute(f"SELECT COUNT(*) {base} AND error IS NOT NULL AND kind NOT LIKE '%\\_alert' "
                                  "ESCAPE '\\'").fetchone()[0],
           "unparsed_alerts_total": conn.execute(
               f"SELECT COUNT(*) {base} AND kind LIKE '%\\_alert' ESCAPE '\\' AND parsed_at IS NOT NULL "
               "AND COALESCE(n_listings, 0) = 0").fetchone()[0],
           "unparsed_alerts": unparsed}
    if detail:
        like = " OR ".join("sender LIKE ?" for _ in SITES)
        params = [f"%{s.domain}" for s in SITES]
        out["other_from_sites"] = [dict(r) for r in conn.execute(
            f"SELECT id, date, sender, subject {base} AND kind='other' AND ({like}) ORDER BY id DESC LIMIT 5", params)]
    return out


CHECK_LAST = 30                  # messages whose kind `mail check` shows


def _authserv_ids(msg) -> list[str]:
    """The authserv-id of each Authentication-Results header: what precedes the first ";" (auth_of compares it)."""
    return [re.sub(r"\s+", " ", str(v)).split(";")[0].strip() for v in msg.get_all("Authentication-Results") or []
            if str(v).strip()]


def check_report(cfg: Config, mailbox=None, factory=None, last: int = CHECK_LAST) -> dict:
    """What `mail check` prints, as data. Read only: LOGIN, EXAMINE, UID SEARCH, UID FETCH BODY.PEEK[], LOGOUT;
    nothing is written (no file, no database row). Raises MailError when the mailbox cannot be opened."""
    conf = mail_conf(cfg)
    user, _, origin = imap_credentials(conf, _secret_of(cfg), cfg.base) if mailbox is None else (None, None, {})
    mb = mailbox or open_mailbox(cfg, factory=factory)
    folders, seen = {}, []
    try:
        for folder in conf["folders"]:
            try:
                mb.open(folder)
                uids = mb.uids()
            except MailError as e:
                folders[folder] = {"messages": None, "error": str(e)}
                continue
            folders[folder] = {"messages": len(uids), "error": None}
            for uid in uids[-last:]:
                try:
                    msg = email.message_from_bytes(mb.fetch(uid), policy=email.policy.default)
                    seen.append({"folder": folder, "uid": uid, "date": date_of(msg), "kind": classify_message(msg),
                                 "sender_domain": sender_of(msg).rpartition("@")[2] or None,
                                 "authserv_ids": _authserv_ids(msg)})
                except MailError as e:
                    seen.append({"folder": folder, "uid": uid, "date": None, "kind": None, "sender_domain": None,
                                 "authserv_ids": [], "error": str(e)})
    finally:
        mb.logout()
    seen.sort(key=lambda m: m["date"] or "", reverse=True)
    seen = seen[:last]
    ids = Counter(a for m in seen for a in dict.fromkeys(m["authserv_ids"]))
    kinds = Counter(m["kind"] for m in seen if m["kind"])
    return {"host": conf["host"], "port": conf["port"], "user": mask_user(user), "origin": origin,
            "folders": folders, "messages": seen, "kinds": dict(kinds),
            "authserv_ids": dict(ids.most_common()), "authserv_id": conf.get("authserv_id"),
            "sites": {name: kinds.get(SITE_BY_NAME[name].kind, 0) for name in conf["sites"] if name in SITE_BY_NAME},
            "verification": kinds.get("verification", 0)}


def check(cfg: Config, mailbox=None, factory=None, out=print) -> int:
    """`python -m appart mail check` (docs/ARCHITECTURE.md §7.3): open the mailbox read-only and print
    the messages per folder, the authserv-id seen, the kind of the last 30 messages and the alerts recognised per
    configured site. Stores nothing. Exit code 1 when the connection fails or a folder cannot be opened. Never
    prints a secret (the user name is masked)."""
    conf = mail_conf(cfg)
    if getattr(cfg, "deal", "rent") == "buy":
        out("note: this search is a purchase; the sale alerts are read with rules not validated yet "
            "(docs/SOURCES.md, sale mode of the mail alerts)")
    if not conf.get("host"):
        out("mail check: no [sources.mail] host in affut.toml")
        return 1
    try:
        r = check_report(cfg, mailbox=mailbox, factory=factory)
    except MailError as e:
        out(f"mail check: {conf['host']}:{conf['port']}: connection failed: {e}")
        return 1
    via = {"env": "environment", "env_file": "env_file (deprecated)"}
    origin = ", ".join(sorted({via[o] for o in r["origin"].values() if o})) or "given"
    out(f"mail check: {r['host']}:{r['port']}, user {r['user']} (credentials from {origin}); read-only, "
        "nothing stored")
    out("folders")
    for folder, f in r["folders"].items():
        out(f"  {folder:<12} " + (f"{f['messages']} messages" if f["error"] is None else f"ERROR {f['error']}"))
    out("authserv_id (Authentication-Results)")
    if r["authserv_ids"]:
        out("  seen        " + ", ".join(f"{k} ({n} messages)" for k, n in r["authserv_ids"].items()))
    else:
        out("  seen        none in the messages read")
    top = next(iter(r["authserv_ids"]), None)
    if not r["authserv_id"]:
        out("  configured  none" + (f": copy it into [sources.mail] authserv_id = \"{top}\"" if top else ""))
    elif top and r["authserv_id"].lower() not in {k.lower() for k in r["authserv_ids"]}:
        out(f"  configured  {r['authserv_id']}: NOT seen in these messages, check [sources.mail] authserv_id")
    else:
        out(f"  configured  {r['authserv_id']}")
    out(f"last {len(r['messages'])} messages (newest first)")
    for m in r["messages"]:
        out(f"  {(m['date'] or '-')[:16].replace('T', ' '):<16}  {m['folder']:<10} {m['kind'] or 'ERROR':<14} "
            f"{m['sender_domain'] or m.get('error') or '-'}")
    out("sites")
    for name, n in r["sites"].items():
        out(f"  {name:<12} " + (f"{n} alerts recognised" if n else "no alert received: check the alert on the site"))
    if r["verification"]:
        out(f"verification: {r['verification']} message(s) ask to confirm an alert or an account: the user opens it "
            "in their own mail client and confirms it there (never from this server)")
    return 1 if any(f["error"] for f in r["folders"].values()) else 0
