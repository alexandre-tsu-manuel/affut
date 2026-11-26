"""Kind of an ad: the OFFER of a dwelling, or the ad of someone LOOKING FOR one ("demande de location").

One verdict per listing, kept in the table `ad_kinds` (SCHEMA.md, "Ad kind"):

    kind    offer | wanted | unknown-suspect
    basis   structured   the site's own field says it is a demand (Leboncoin `ad_type`)
            text         the wording of the title and of the description (textrules.ad_kind)
            ai           the AI sheet: `home.ad_kind`, which overrides the text rule when it is there; else a
                         red flag of the sheet that says the ad is a search request (`red_flag_kind`)
            human        set by hand (`python -m appart adkind --set ID KIND`): never recomputed
    reason  a short line: the wording found, or the model's reason

A WANTED ad stays in the database (nothing is deleted) and is left out of everything derived: the read layer and so
the dashboard, the duplicate detection, the enrichment selection, the photo downloads. `unknown-suspect` stays
visible with a badge. The verdict is refreshed whenever a listing is stored (store.upsert_listing: collection,
browser captures, alert e-mails) and whenever its AI sheet is written (enrich.store / store_home).
"""
from __future__ import annotations

import json
import re
import sqlite3

from ..db import ADKIND_DDL as DDL, utcnow
from . import textrules

KINDS = ("offer", "wanted", "unknown-suspect")
RULE_VERSION = 2          # 2: red flags of the AI sheet, description that only points at a photo
DEMAND_WORDS = ("demand", "demande", "demands", "demandes", "wanted", "request")

# ---- red flags of the AI sheet (`red_flags`: [{flag, evidence}], in French) -------------------------------------
# The model reads the photos; a search request written INSIDE a photo shows up as a red flag ("Fausse annonce : c'est
# une demande de location, pas une offre", evidence quoting the photo) even on a sheet without `home.ad_kind`
# (listing 1277, 11/2026). Scam flags ("annonce possiblement frauduleuse", "prix anormalement bas", "arnaque") say
# nothing here: another concern, left alone.
_RF_DWELLING = (r"(?:appartements?|apparts?|maisons?|pavillons?|logements?|locations?|studios?|duplex|villas?|"
                r"[tf]\s?[1-7]\b|\d\s*pi[èe]ces)")
_RF_ART = r"(?:(?:une?|des|d['’]\s*une?|de|son|leur|mon|notre)\s+)?"
_RF_WANTED = re.compile(
    r"\bdemandes?\s+de\s+(?:location|logement)\b(?!\s+(?:d['’]|de\s+)(?:argent|fonds|paiement|virement|mandat))|"
    r"\b(?:pas|non|plut[oô]t\s+qu['’]?)\s*une\s+offre\b|\b(?:pas\s+d['’]\s*|non\s+)offre\s+de\s+location\b|"
    r"\bannonce\s+de\s+(?:recherche|demande)\b|\brecherche\s+de\s+(?:logement|location)\b|"
    rf"\b(?:en|[àa]\s+la)\s+recherche\s+(?:active\s+)?(?:de\s+|d['’]\s*)(?:une?\s+)?{_RF_DWELLING}|"
    rf"\b(?:re)?cherch(?:e|ons|ent|ant)\s+{_RF_ART}(?:(?:petite?|grande?|autre|nouveau|nouvelle)\s+)?{_RF_DWELLING}|"
    rf"\b(?:re)?cherch(?:e|ons|ent|ant)\b[^.;!?\n]{{0,60}}?\b[àa]\s+louer\b", re.I)
# "ce n'est pas une demande de location", "aucune recherche de logement": the flag denies it
_RF_DENIED = re.compile(r"(?:\bpas|\bni|\bnon|\baucune?|\bsans)\s+(?:(?:une?|de|d['’]|la|le)\s*){0,2}$", re.I)
# weaker: the pictures show no dwelling at all (a text, a logo), or the text sends the reader to a picture
_RF_NOT_A_DWELLING = re.compile(
    r"\bpas\s+(?:celles?|des\s+photos?|des\s+images?)\s+d['’]\s*un\s+(?:logement|appartement|bien)\b|"
    r"\btextes?\s+sur\s+fond\b|\b(?:photos?|images?)\s+(?:de|contenant\s+du|avec\s+du|compos[ée]e?s?\s+de)\s+texte\b", re.I)
_RF_NO_INTERIOR = re.compile(
    r"\baucune\s+(?:photo|image)\s+(?:(?:r[ée]elle|int[ée]rieure)\s+)?(?:du|de\s+l['’]|d['’]\s*un|d['’])\s*"
    r"(?:logement|appartement|bien|int[ée]rieur)\b|"
    r"\bne\s+montrent?\s+(?:pas|aucune?)\s+(?:le|de|d['’]\s*un|l['’])\s*(?:logement|appartement|bien|int[ée]rieur)\b", re.I)


def red_flag_kind(ai: dict | None) -> dict | None:
    """What the red flags of an AI sheet say about the kind of the ad: {kind, reason} or None (nothing said).

    wanted           a flag (its `flag` or its `evidence`) states a search request: "demande de location", "pas une
                     offre", "en recherche d'un appartement", "recherche … à louer", "cherche un logement"
    unknown-suspect  a flag says the pictures show no dwelling at all ("photos qui ne sont pas celles d'un
                     logement", "texte sur fond noir"); or the text sends the reader to a picture ("voir photo",
                     "informations sur la seconde photo") AND a flag says no picture shows the dwelling
    None             anything else, the scam flags included (low price, money before the visit, stolen photos)"""
    flags = (ai or {}).get("red_flags")
    if not isinstance(flags, list):
        return None
    texts = []
    for f in flags:
        if isinstance(f, dict):
            t = " — ".join(str(f[k]).strip() for k in ("flag", "evidence") if isinstance(f.get(k), str) and f[k].strip())
            if t:
                texts.append(re.sub(r"\s+", " ", t))
    for t in texts:
        for m in _RF_WANTED.finditer(t):
            if not _RF_DENIED.search(t[:m.start()]):
                return {"kind": "wanted", "reason": t[:200]}
    for t in texts:
        if _RF_NOT_A_DWELLING.search(t):
            return {"kind": "unknown-suspect", "reason": t[:200]}
    if any(_RF_NO_INTERIOR.search(t) for t in texts):
        for t in texts:
            if textrules.PHOTO_DEFERRAL.search(t):
                return {"kind": "unknown-suspect", "reason": t[:200]}
    return None



# ---- a SALE (docs/ARCHITECTURE.md §10): someone who wants to BUY ("cherche à acheter") -----------------------------
# Read on a sale row only, on top of the text rule (whose rental wording is left exactly as it was). Conservative like
# it: the first person or the first words of a sentence. Never matched: an agency looking for a buyer ("recherche
# acquéreur"), "idéal pour un premier achat", "vous cherchez à acheter ? contactez-nous".
_BUY_DWELLING = textrules._AK_DWELLING
_BUY_TO_BUY = r"(?:[àa]\s+acheter|[àa]\s+acqu[ée]rir|en\s+vue\s+d['’]\s*(?:un\s+)?achat|pour\s+(?:un\s+)?achat)"
_BUY_SEEKER = re.compile(
    rf"\b(?:je|j['’]|nous|on)\s*(?:re)?cherch(?:e|ons)\s+{_BUY_TO_BUY}|"
    rf"\b(?:je|j['’]|nous|on)\s*(?:souhaite|souhaitons|d[ée]sire|d[ée]sirons|voudrais|voudrions)\s+(?:acheter|acqu[ée]rir)\b|"
    rf"\b(?:je|j['’]|nous|on)\s*(?:re)?cherch(?:e|ons)\s+(?:(?:une?|des)\s+)?{_BUY_DWELLING}[^.;!?\n]{{0,40}}?{_BUY_TO_BUY}|"
    rf"^(?:{textrules._AK_SUBJECT}\s+)?(?:re)?cherch(?:e|ent)\s+(?:{_BUY_TO_BUY}|(?:(?:une?|des)\s+)?{_BUY_DWELLING}[^.;!?\n]{{0,40}}?{_BUY_TO_BUY})",
    re.I)


def buy_seeker(title: str | None, description: str | None) -> dict | None:
    """{kind, reason} when the ad of a SALE is someone looking to buy: wanted (title, or a description without any
    offer wording), unknown-suspect (a description that also reads like an offer); None otherwise."""
    for where, text in (("title", title or ""), ("description", description or "")):
        for clause in textrules._clauses(text):
            body = textrules._AK_LEAD.sub("", clause)
            m = _BUY_SEEKER.search(body)
            if m:
                doubt = where == "description" and textrules._AK_OFFER.search(text)
                return {"kind": "unknown-suspect" if doubt else "wanted",
                        "reason": textrules._snippet(body, m.start(), m.end())}
    return None


def structured_type(raw) -> str | None:
    """The site's own offer / demand field, lower case, or None: Leboncoin's `ad_type` in the search item or in
    the ad page (`raw_json.search` / `raw_json.detail`). `raw`: the raw_json text, or the decoded object."""
    if isinstance(raw, str):
        if "ad_type" not in raw:
            return None
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    for part in ("detail", "search"):
        v = (raw.get(part) or {}).get("ad_type") if isinstance(raw.get(part), dict) else None
        if isinstance(v, str) and v.strip():
            return v.strip().lower()
    v = raw.get("ad_type")
    return v.strip().lower() if isinstance(v, str) and v.strip() else None


def resolve(listing, ai: dict | None = None) -> dict:
    """{kind, basis, reason} of one listing (`title`, `description`, `raw_json` or `raw`), without any override
    made by hand. `ai`: its validated AI sheet when there is one.

    1. the site says "demand"                      -> wanted (structured). An "offer" there proves nothing: people
                                                      looking for a dwelling post in the offers.
    2. the AI sheet says offer or wanted           -> that (ai): its explicit `home.ad_kind`
    3. a red flag of the AI sheet says it          -> wanted / unknown-suspect (ai), see `red_flag_kind`
    4. the text rule (textrules.ad_kind)           -> wanted / unknown-suspect / offer (text); a red-flag doubt
                                                      never weakens a "wanted" of the text rule"""
    get = listing.get if isinstance(listing, dict) else (lambda k: listing[k] if k in listing.keys() else None)
    if structured_type(get("raw_json") if get("raw_json") is not None else get("raw")) in DEMAND_WORDS:
        return {"kind": "wanted", "basis": "structured", "reason": "type d'annonce du site : demande"}
    home = (ai or {}).get("home") or {}
    if home.get("ad_kind") in ("offer", "wanted"):
        return {"kind": home["ad_kind"], "basis": "ai", "reason": (home.get("ad_kind_reason") or "").strip()[:200] or None}
    flagged = red_flag_kind(ai)
    text = textrules.ad_kind(get("title"), get("description"))
    if text["value"] == "offer" and get("deal") == "buy":       # a sale: "cherche à acheter" (docs/ARCHITECTURE.md §10)
        seeker = buy_seeker(get("title"), get("description"))
        if seeker:
            text = {"value": seeker["kind"], "evidence": seeker["reason"]}
    if flagged and (flagged["kind"] == "wanted" or text["value"] != "wanted"):
        return {"kind": flagged["kind"], "basis": "ai", "reason": flagged["reason"]}
    return {"kind": text["value"], "basis": "text", "reason": text["evidence"]}


def has_table(conn) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ad_kinds'").fetchone() is not None


def rows(conn) -> dict[int, dict]:
    """{listing id: {kind, basis, reason}}; {} on a database without the table."""
    try:
        return {r[0]: {"kind": r[1], "basis": r[2], "reason": r[3]}
                for r in conn.execute("SELECT listing_id, kind, basis, reason FROM ad_kinds")}
    except sqlite3.OperationalError:
        return {}


def wanted_ids(conn) -> set[int]:
    """Listings to leave out of everything derived; empty on a database without the table."""
    try:
        return {r[0] for r in conn.execute("SELECT listing_id FROM ad_kinds WHERE kind='wanted'")}
    except sqlite3.OperationalError:
        return set()


def _says_something(data: str) -> bool:
    """Cheap test on the stored JSON text: the sheet has `home.ad_kind` or at least one red flag."""
    return '"ad_kind"' in data or '"flag"' in data


def _sheet(conn, listing_id: int) -> dict | None:
    try:
        r = conn.execute("SELECT data FROM enrichments WHERE listing_id=? AND status='ok' AND data IS NOT NULL",
                         (listing_id,)).fetchone()
    except sqlite3.OperationalError:
        return None
    if not r or not _says_something(r[0]):
        return None
    try:
        return json.loads(r[0])
    except ValueError:
        return None


def _write(conn, listing_id: int, verdict: dict, current, now: str) -> bool:
    if current is not None and current[1] == "human":
        return False                         # set by hand: kept
    new = (verdict["kind"], verdict["basis"], verdict["reason"])
    if current is not None and tuple(current) == new:
        return False
    conn.execute("INSERT INTO ad_kinds(listing_id, kind, basis, reason, rule_version, decided_at) VALUES (?,?,?,?,?,?) "
                 "ON CONFLICT(listing_id) DO UPDATE SET kind=excluded.kind, basis=excluded.basis, reason=excluded.reason, "
                 "rule_version=excluded.rule_version, decided_at=excluded.decided_at",
                 (listing_id, *new, RULE_VERSION, now))
    return True


def refresh_one(conn, listing_id: int, now: str | None = None) -> str | None:
    """Recompute and store the verdict of one listing inside the caller's transaction (no commit). Returns the kind
    in force, None when the listing or the table does not exist. Never raises on an older database."""
    try:
        row = conn.execute("SELECT title, description, raw_json, deal FROM listings WHERE id=?", (listing_id,)).fetchone()
        if row is None:
            return None
        cur = conn.execute("SELECT kind, basis, reason FROM ad_kinds WHERE listing_id=?", (listing_id,)).fetchone()
        if cur is not None and cur[1] == "human":
            return cur[0]
        verdict = resolve({"title": row[0], "description": row[1], "raw_json": row[2], "deal": row[3]},
                          _sheet(conn, listing_id))
        _write(conn, listing_id, verdict, cur, now or utcnow())
        return verdict["kind"]
    except sqlite3.OperationalError:
        return None


def refresh_all(conn, now: str | None = None) -> dict:
    """Verdict of every listing, written where it changed, in short transactions (live database). Creates the table
    when needed. Returns {"listings", "changed", "counts": {source: {kind: {basis: n}}}}."""
    conn.executescript(DDL)
    now = now or utcnow()
    current = {r[0]: (r[1], r[2], r[3]) for r in conn.execute("SELECT listing_id, kind, basis, reason FROM ad_kinds")}
    sheets = {}
    try:
        for lid, data in conn.execute("SELECT listing_id, data FROM enrichments WHERE status='ok' AND data IS NOT NULL"):
            if _says_something(data):
                try:
                    sheets[lid] = json.loads(data)
                except ValueError:
                    pass
    except sqlite3.OperationalError:
        pass
    todo = []
    n = 0
    for lid, title, description, raw, kind in conn.execute("SELECT id, title, description, raw_json, deal FROM listings").fetchall():
        n += 1
        cur = current.get(lid)
        if cur is not None and cur[1] == "human":
            continue
        verdict = resolve({"title": title, "description": description, "raw_json": raw, "deal": kind}, sheets.get(lid))
        if cur != (verdict["kind"], verdict["basis"], verdict["reason"]):
            todo.append((lid, verdict, cur))
    for k in range(0, len(todo), 200):
        for lid, verdict, cur in todo[k:k + 200]:
            _write(conn, lid, verdict, cur, now)
        conn.commit()
    return {"listings": n, "changed": len(todo), "counts": counts(conn)}


def set_human(conn, listing_id: int, kind: str | None, note: str | None = None, now: str | None = None) -> dict | None:
    """Override by hand: `kind` offer | wanted | unknown-suspect, or None ("auto") to give the listing back to the
    rule. Returns the verdict in force, None when the listing does not exist."""
    if kind is not None and kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)} or auto")
    conn.executescript(DDL)
    if conn.execute("SELECT 1 FROM listings WHERE id=?", (listing_id,)).fetchone() is None:
        return None
    now = now or utcnow()
    if kind is None:
        conn.execute("DELETE FROM ad_kinds WHERE listing_id=? AND basis='human'", (listing_id,))
        refresh_one(conn, listing_id, now)
    else:
        conn.execute("INSERT OR REPLACE INTO ad_kinds(listing_id, kind, basis, reason, rule_version, decided_at) "
                     "VALUES (?,?,?,?,?,?)", (listing_id, kind, "human", (note or "décidé à la main")[:200], RULE_VERSION, now))
    conn.commit()
    r = conn.execute("SELECT kind, basis, reason FROM ad_kinds WHERE listing_id=?", (listing_id,)).fetchone()
    return {"kind": r[0], "basis": r[1], "reason": r[2]} if r else None


def counts(conn) -> dict:
    """{source: {kind: {basis: n}}} of the stored verdicts ({} without the table)."""
    out: dict = {}
    try:
        for source, kind, basis, n in conn.execute(
                "SELECT l.source, k.kind, k.basis, COUNT(*) FROM ad_kinds k JOIN listings l ON l.id = k.listing_id "
                "GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"):
            out.setdefault(source, {}).setdefault(kind, {})[basis] = n
    except sqlite3.OperationalError:
        pass
    return out


def wanted_by_source(conn) -> dict[str, int]:
    """{source: number of wanted ads left out}; {} when there is none."""
    try:
        return {r[0]: r[1] for r in conn.execute(
            "SELECT l.source, COUNT(*) FROM ad_kinds k JOIN listings l ON l.id = k.listing_id WHERE k.kind='wanted' "
            "GROUP BY 1 ORDER BY 1")}
    except sqlite3.OperationalError:
        return {}
