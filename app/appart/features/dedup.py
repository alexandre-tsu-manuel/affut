"""Duplicate publications of one flat (same site or several sites, same or different price).

Rows of `listings` are never merged: each listing only gets a group (`dup_groups`, `listing_dups`,
`features.dup_group` = "dup-<group id>"). The rule is documented in SCHEMA.md ("Duplicate publications");
its thresholds are in config.toml `[dedup]`. The price is never a condition of the rule.

    result = dedup.compute(listings, hashes, Params.from_config(cfg.raw), previous)
    dedup.group(listings)            # {listing id: "dup-N" | None}, without photos
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from dataclasses import dataclass, field, fields
from .. import deal

BASIS_RANK = {"decision": -1, "origin": 0, "reference": 1, "picture": 1, "photos": 2, "contained": 2, "photos+description": 3,
              "description": 4, "facts": 5, "placeholder": 6, "programme": 7}
# Confidence classes of a pair (SCHEMA.md, "Review of the doubtful pairs"): `sure` pairs are never shown for review.
CLASSES = ("sure", "probable", "uncertain", "near_miss")
CLASS_RANK = {c: n for n, c in enumerate(CLASSES)}
DECISIONS = ("same", "different", "lots")
PLACEHOLDER = "img-"                 # source_id of a SeLoger listing known only by one picture of an alert e-mail
_PICTURE_KEY = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


@dataclass
class Params:
    surface_abs_m2: float = 1.5          # surfaces within this many m² ...
    surface_pct: float = 0.02            # ... or this share of the larger one
    photo_max_hamming: int = 6           # two pictures are the same up to this many differing bits (of 64)
    min_photo_matches: int = 2           # distinct pictures in common that confirm a pair on their own
    few_photos: int = 3                  # "few pictures": one common picture is enough with a similar description
    desc_similar: float = 0.6            # description similarity that completes a single common picture
    desc_very_similar: float = 0.85      # description similarity that confirms alone (no usable picture on one side)
    desc_min_shingles: int = 12          # shorter descriptions are not compared
    generic_min_communes: int = 3        # a picture / a phrase seen in this many communes is generic
    generic_max_hamming: int = 2         # a picture this close to a generic one is generic too
    distance_slack_m: float = 300.0      # two exact positions further apart than this: not the same flat
    near_m: float = 1000.0               # positions this close are the same place, whatever commune each site wrote
    ref_tail_digits: int = 5             # lot number = last run of at least this many digits of a reference
    # sites that hold one entry per dwelling (the landlord's own stock): two rows of one such site are two dwellings
    single_inventory_sources: tuple = ("inli", "cdchabitat")
    # False: twin lots of one programme (same pictures and text, other floor or lot number) stay separate cards.
    # True: they are grouped too, in groups of kind "lots".
    group_twin_lots: bool = False
    price_tie_eur: float = 1.0           # read layer: rents this close are equal when choosing the primary
    # review classes (they change what is shown for review, never what is grouped)
    sure_photo_matches: int = 3          # this many common pictures, or fewer with a similar description: sure
    desc_identical: float = 0.97         # description-only pairs at least this similar are "probable", the others "uncertain"
    near_surface_m2: float = 0.5         # near miss on the facts alone: surfaces this close ...
    near_rent_eur: float = 5.0           # ... and rents within this many euros ...
    near_rent_pct: float = 0.0           # ... or this share of the higher one
    # rules learnt from the first review (SCHEMA.md, "What the first review taught"); each can be switched off
    truncated_prefix: bool = True        # a description cut by the site ("...") is compared by the share of it found in the other
    strip_city: bool = True              # phrases naming the listing's own commune are not distinctive (template texts)
    facts_basis: bool = True             # same commune, floor, surface and rent on two publications: evidence `facts`
    exact_surface_m2: float = 0.1        # ... "same surface" for that evidence
    desc_only_surface_m2: float = 0.3    # description-only evidence: surfaces further apart are two lots (0.5 when a site rounds to the m²)
    room_veto: bool = True               # a room of a flat-share is never the same thing as another listing
    room_rent_ratio: float = 0.5         # ... also a rent per m² under this share of the commune's median
    house_floors: bool = True            # the "floor" of a house says nothing: no floor veto between two houses
    programme_min_lots: int = 2          # this many `lots` decisions in one programme: its other look-alike pairs are lots (0: never)
    # rules of the second review (SCHEMA.md, "What the second review taught"); each can be switched off
    full_gallery: bool = True            # compare every fingerprinted photo of the two galleries (`photo_gallery`), not the first 6 only
    contain_basis: bool = True           # evidence `contained`: the smaller gallery is (almost) entirely inside the other one
    contain_share: float = 0.8           # ... "almost": this share of its distinct real photos, and at least `min_photo_matches`
    contain_single_surface_m2: float = 0.5   # ... a gallery of ONE photo: only with surfaces this close, the same room count on both sides
    landlord_ids: bool = True            # the id of a row of a landlord's own site is its lot reference (in'li publishes none)
    advertiser_refs: bool = True         # two references only tell two dwellings apart inside ONE advertiser (or one lot numbering)
    lot_ref_spread_digits: int = 3       # ... two lot numbers of one numbering differ by their last digits only (this many)
    facts_decimal: bool = True           # two sites publishing the same surface to the cm² (81.42 = 81.42), same rooms and rent: sure
    decimal_surface_m2: float = 0.05     # ... "the same surface" when both sites publish decimals
    facts_rent_eur: float = 1.0          # ... "the same rent" (a distributor adds or drops a euro; lots of one programme differ by 3 EUR or more)
    supported_sure: bool = True          # the exact facts plus a photo or the text in common: sure, no question
    landlord_lots_sure: bool = True      # two lot numbers of one advertiser on one site, two entries of a landlord's site: lots, no question
    placeholder_facts: bool = True       # an e-mail placeholder whose commune, rooms, surface and rent match exactly ONE flat is that flat
    placeholder_programmes: bool = False  # ... also when that flat is a lot of a programme with twin lots (the e-mail cannot say which lot)

    @classmethod
    def from_config(cls, raw: dict | None) -> "Params":
        conf = (raw or {}).get("dedup", {})
        names = {f.name for f in fields(cls)}
        kw = {k: v for k, v in conf.items() if k in names}
        if "single_inventory_sources" in kw:
            kw["single_inventory_sources"] = tuple(kw["single_inventory_sources"])
        return cls(**kw)


# ---- text ---------------------------------------------------------------------------------
_WORD = re.compile(r"[a-z]{2,}")
# Sentences every ad of an advertiser ends with: removed before comparing (the corpus-wide filter of
# `Corpus` removes the rest: any phrase seen in several communes).
BOILERPLATE = re.compile(
    r"les informations sur les risques auxquels ce bien est expose[^.]*(georisques[^ ]*)?"
    r"|honoraires[^.]*\."
    r"|depot de garantie[^.]*\."
    r"|reference a rappeler[^.]*?(?=les informations|$)", re.S)


def tokens(text: str | None) -> list[str]:
    """Lower case, no accents, no numbers (prices, surfaces, references, phone numbers), no boilerplate."""
    t = unicodedata.normalize("NFKD", (text or "").lower())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    t = BOILERPLATE.sub(" ", t)
    t = re.sub(r"\w*\d\w*", " ", t)
    return _WORD.findall(t)


def is_truncated(text: str | None) -> bool:
    """The site cut the description (SeLoger search results stop at about 500 characters, with an ellipsis)."""
    return (text or "").rstrip().endswith(("...", "…"))


def shingles(text: str | None, k: int = 3, cut: bool = False, stop: frozenset = frozenset()) -> frozenset[str]:
    """Word k-grams. `cut`: the text was truncated, its last word may be half a word and is dropped.
    `stop`: k-grams holding one of these words are left out."""
    w = tokens(text)
    if cut and w:
        w = w[:-1]
    return frozenset(" ".join(w[i:i + k]) for i in range(len(w) - k + 1) if not stop or stop.isdisjoint(w[i:i + k]))


_ROOM_REF = re.compile(r"chambre[\s_-]*\d*\s*$", re.I)
_ROOM_TITLE = re.compile(r"^\s*chambre\b|\bchambre (disponible|a louer|à louer|en colocation|meublee dans|meublée dans|dans (une|un) )", re.I)


def jaccard(a: frozenset, b: frozenset) -> float:
    u = len(a | b)
    return len(a & b) / u if u else 0.0


# ---- references ---------------------------------------------------------------------------
def ref_norm(r) -> str | None:
    s = re.sub(r"[^A-Z0-9]", "", str(r or "").upper())
    return s or None


def ref_tail(r, digits: int = 5) -> str | None:
    """Lot number of a landlord's reference: 'SNI_0000_389736' and 'A810-389736' are the lot 389736.
    A reference made of digits only ('25862') is an agency's ad counter, not a lot number: None."""
    text = str(r or "")
    runs = re.findall(r"\d+", text)
    if not runs or len(runs[-1]) < digits or re.fullmatch(r"\W*\d+\W*", text):
        return None
    return runs[-1]


def site_of(l: dict) -> str:
    """The site an ad is published on: for an aggregator row (Jinka), the site it copied, not the aggregator."""
    return str(l.get("origin") or l["source"])


def _agency(l: dict) -> str:
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", str(l.get("agency_name") or "").lower()))


def same_advertiser(a: dict, b: dict) -> bool:
    """One advertiser on one site: the same site and no two different agency names."""
    if site_of(a) != site_of(b):
        return False
    aa, ab = _agency(a), _agency(b)
    return not (aa and ab and aa != ab)


def embedded_ref(needle: str | None, hay: str | None) -> bool:
    """A lot id written inside a longer reference: 'PRV341249' in 'LFPRV341249COLOMB' (never the start of a longer
    number: 'PRV34124' is not in it)."""
    if not needle or not hay or len(needle) < 8 or len(needle) >= len(hay) or sum(ch.isdigit() for ch in needle) < 5:
        return False
    pattern = ("(?<![0-9])" if needle[0].isdigit() else "") + re.escape(needle) + ("(?![0-9])" if needle[-1].isdigit() else "")
    return re.search(pattern, hay) is not None


def distinct_count(hs: list[int], max_hamming: int) -> int:
    """Number of distinct pictures of a gallery (the same picture twice counts once)."""
    kept: list[int] = []
    for h in hs:
        if not any((h ^ k).bit_count() <= max_hamming for k in kept):
            kept.append(h)
    return len(kept)


def _haversine_m(a: dict, b: dict) -> float | None:
    if None in (a.get("lat"), a.get("lon"), b.get("lat"), b.get("lon")):
        return None
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b["lon"] - a["lon"]) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def _rent(l: dict) -> float | None:
    """The amount two publications are compared on: the price of a sale (deal.amount, docs/ARCHITECTURE-H.md
    §11.2.3), the rent with charges of a rental. The tolerances in euros were set for rents (lot H T11: in %)."""
    if deal.of(l) == "buy":
        return deal.amount(l)
    if l.get("rent_cc") is not None:
        return l["rent_cc"]
    if l.get("rent_hc") is not None:
        return l["rent_hc"] + (l.get("charges") or 0)
    return None


def _photo_count(l: dict) -> int:
    p = l.get("photos")
    if isinstance(p, str):
        try:
            p = json.loads(p or "[]")
        except ValueError:
            p = []
    return len(p or [])


def photo_pairs(ha: list[int], hb: list[int], max_hamming: int) -> list[tuple[int, int]]:
    """(position in A, position in B) of the distinct pictures of A that have their own distinct counterpart in B
    (closest pairs first)."""
    cand = sorted((((x ^ y).bit_count(), i, j) for i, x in enumerate(ha) for j, y in enumerate(hb)
                   if (x ^ y).bit_count() <= max_hamming))
    used_a, used_b, kept, pairs = set(), set(), [], []
    for _, i, j in cand:
        if i in used_a or j in used_b:
            continue
        # the same picture twice in one listing counts once
        if any((ha[i] ^ ha[k]).bit_count() <= max_hamming for k in kept):
            used_a.add(i)
            continue
        used_a.add(i)
        used_b.add(j)
        kept.append(i)
        pairs.append((i, j))
    return pairs


def photo_matches(ha: list[int], hb: list[int], max_hamming: int) -> int:
    """Number of distinct pictures of A that have their own distinct counterpart in B."""
    return len(photo_pairs(ha, hb, max_hamming))


def origin_key(l: dict) -> tuple[str, str] | None:
    """(source, source_id) of the row an aggregator row (Jinka) points at, None when it names no origin.
    PAP: Jinka names the site "pap-<3 digits>-<n>" (seen: pap-456-3, pap-459-4...) and gives the ad's number
    without the "r" of the site's own addresses (996100441 for /annonces/…-r996100441): the `pap` row of that ad
    has `source_id` "r996100441" (capture_parsers.pap_id_from_url, mail.SITES). HYPOTHESIS until a real pap capture
    of one of these ads exists; a wrong guess only means no pointer pair (the other rules still compare the rows)."""
    origin, oid = l.get("origin"), l.get("origin_id")
    if not origin or not oid:
        return None
    origin, oid = str(origin), str(oid)
    if origin == "pap" or origin.startswith("pap-"):
        return "pap", ("r" + oid if oid.isdigit() else oid.lower())
    if origin in CDC_JINKA_ORIGINS or str(l.get("agency_name") or "").strip().lower() == CDC_JINKA_LABEL:
        return "cdchabitat", oid
    return origin, oid


# CDC Habitat as Jinka names it: `source` = a partner code, `source_label` (our `agency_name`) "cdc-habitat";
# its `external_id` is the CDC lot id, our `cdchabitat.source_id` (49 of 49 such rows matched a CDC lot of ours or a
# scope skip, 2026-11-22; the 45 stored pairs were already grouped by their photos).
CDC_JINKA_ORIGINS = ("jkr-wpgo5jdafcywyunxkwsx",)
CDC_JINKA_LABEL = "cdc-habitat"


def is_placeholder(l: dict) -> bool:
    return str(l.get("source_id") or "").startswith(PLACEHOLDER)


def picture_keys(l: dict) -> set[str]:
    """Picture keys of the site's own picture addresses of a listing (SeLoger: the file name of each picture)."""
    p = l.get("photos")
    text = (p if isinstance(p, str) else json.dumps(p or [])) + " " + str(l.get("thumbnail_url") or "")
    return set(_PICTURE_KEY.findall(text))


class Corpus:
    """Everything the pair rule needs, precomputed once over all the listings."""

    def __init__(self, listings: list[dict], hashes: dict[int, list[int]] | None = None, params: Params | None = None):
        self.p = params or Params()
        self.listings = {l["id"]: l for l in listings}
        hashes = hashes or {}
        # generic pictures: the same hash on listings of several communes (logo, placeholder, energy label)
        seen: dict[int, set] = {}
        for i, hs in hashes.items():
            l = self.listings.get(i)
            if l is None:
                continue
            for h in hs:
                seen.setdefault(h, set()).add(l.get("insee") or l.get("postal_code") or f"?{i}")
        self.generic = [h for h, where in seen.items() if len(where) >= self.p.generic_min_communes]
        self.hashes = {i: [h for h in hs if not self.is_generic(h)] for i, hs in hashes.items() if i in self.listings}
        self.n_distinct = {i: distinct_count(hs, self.p.photo_max_hamming) for i, hs in self.hashes.items()}
        # generic phrases: shingles seen in several communes (an agency's standard sentences)
        p = self.p
        self.truncated = {l["id"]: p.truncated_prefix and is_truncated(l.get("description")) for l in listings}
        # the name of the listing's own commune makes a phrase look specific when it is a template ("T4 à louer sur
        # Aubervilliers"): such phrases are left out
        city = lambda l: frozenset(t for t in tokens(l.get("city")) if len(t) >= 4) if p.strip_city else frozenset()
        raw = {l["id"]: shingles(l.get("description"), cut=self.truncated[l["id"]], stop=city(l)) for l in listings}
        where: dict[str, set] = {}
        for i, sh in raw.items():
            key = self.listings[i].get("insee") or self.listings[i].get("postal_code") or f"?{i}"
            for s in sh:
                where.setdefault(s, set()).add(key)
        common = {s for s, w in where.items() if len(w) >= self.p.generic_min_communes}
        self.shingles = {i: frozenset(sh - common) for i, sh in raw.items()}
        # rooms of a flat-share: a reference ending in "chambre1", a title that says so, the AI sheet (`room_only`),
        # or a rent per m² far under the commune's median
        per_m2: dict[str, list[float]] = {}
        for l in listings:
            r = _rent(l)
            if r and l.get("surface") and deal.of(l) != "buy":      # rents per m² only: a sale price is no rent
                per_m2.setdefault(l.get("insee") or "?", []).append(r / l["surface"])
        everywhere = sorted(v for vs in per_m2.values() for v in vs)
        median = lambda vs: vs[len(vs) // 2] if vs else None
        norm = {k: median(sorted(vs)) if len(vs) >= 8 else median(everywhere) for k, vs in per_m2.items()}
        self.rooms: dict[int, str] = {}
        for l in listings if p.room_veto else ():
            if deal.of(l) == "buy":            # a room of a flat-share is a rental notion: never a sale
                continue
            r, ref = _rent(l), str(l.get("reference") or "")
            if _ROOM_REF.search(ref) and re.search(r"chambre", ref, re.I):
                self.rooms[l["id"]] = "reference"
            elif _ROOM_TITLE.search(str(l.get("title") or "")):
                self.rooms[l["id"]] = "title"
            elif l.get("room_only") in (1, True):
                self.rooms[l["id"]] = "ai"
            elif r and l.get("surface") and norm.get(l.get("insee") or "?") and r / l["surface"] < p.room_rent_ratio * norm[l.get("insee") or "?"]:
                self.rooms[l["id"]] = "rent"
        # e-mail placeholders (`img-<picture key>`), and the rows of the same site whose own pictures hold that key
        self.placeholders = {i: str(l["source_id"])[len(PLACEHOLDER):] for i, l in self.listings.items() if is_placeholder(l)}
        self.picture_rows: dict[str, set[int]] = {}
        if self.placeholders:
            wanted, sites = set(self.placeholders.values()), {self.listings[i]["source"] for i in self.placeholders}
            for i, l in self.listings.items():
                if i not in self.placeholders and l["source"] in sites:
                    for key in picture_keys(l) & wanted:
                        self.picture_rows.setdefault(key, set()).add(i)

    def is_generic(self, h: int) -> bool:
        return any((h ^ g).bit_count() <= self.p.generic_max_hamming for g in self.generic)

    # ---- hard constraints: what two publications of one flat always share ---------------------
    def constraints(self, a: dict, b: dict, direct: bool = True) -> str | None:
        """None when the pair may be one flat, else why not (commune / position, surface, rooms).
        `direct` = the pair is compared on its own evidence; False = two members of one group tied through
        others: a member without position cannot contradict the place of the others."""
        p = self.p
        if deal.of(a) != deal.of(b):           # a sale and a rental are never one publication (lot H §11.2)
            return "deal"
        sa, sb = a.get("surface"), b.get("surface")
        if sa is None or sb is None:
            return "surface unknown"
        if abs(sa - sb) > max(p.surface_abs_m2, p.surface_pct * max(sa, sb)) + 1e-9:
            return "surface"
        if a.get("rooms") is not None and b.get("rooms") is not None and a["rooms"] != b["rooms"]:
            return "rooms"
        d = _haversine_m(a, b)
        pa, pb = a.get("geo_precision_m"), b.get("geo_precision_m")
        # the blur a site states is often smaller than the real one, and a site may write the agency's commune:
        # positions within `near_m` are the same place
        near = d is not None and d <= max(p.near_m, (pa or 0) + (pb or 0)) + 1e-6
        if a.get("insee") and b.get("insee"):
            same_place = a["insee"] == b["insee"] or near
        else:
            same_place = near or bool(a.get("postal_code") and a.get("postal_code") == b.get("postal_code"))
        if not same_place and not (d is None and not direct):
            return "commune"
        # two EXACT positions far apart are two addresses (a blurred position is no proof: the stated blur is
        # often smaller than the real one)
        if d is not None and pa == 0 and pb == 0 and d > p.distance_slack_m:
            return "position"
        return None

    def distinct_dwellings(self, a: dict, b: dict) -> str | None:
        """Why the two rows are two dwellings although they may look alike (twin lots of one programme)."""
        p = self.p
        houses = p.house_floors and a.get("property_type") == "house" and b.get("property_type") == "house"
        if a.get("floor") is not None and b.get("floor") is not None and a["floor"] != b["floor"] and not houses:
            return "floor"
        ta, tb = ref_tail(self.ref(a), p.ref_tail_digits), ref_tail(self.ref(b), p.ref_tail_digits)
        if ta and tb and len(ta) == len(tb) and ta != tb and self.one_numbering(a, b, ta, tb):
            return "lot reference"
        if a["source"] == b["source"] and a["source"] in p.single_inventory_sources:
            return "two entries of the landlord's own site"
        if (site_of(a) == site_of(b)) if p.advertiser_refs else (a["source"] == b["source"]):
            ra, rb = ref_norm(a.get("reference")), ref_norm(b.get("reference"))
            aa, ab = (a.get("agency_name") or "").strip().lower(), (b.get("agency_name") or "").strip().lower()
            same_floor = a.get("floor") is not None and a.get("floor") == b.get("floor")
            if ra and rb and ra != rb and not (aa and ab and aa != ab) and not same_floor:
                return "reference"            # one advertiser, two references on one site, floor not known equal
        return None

    def ref(self, l: dict):
        """The reference of a listing; a row of a landlord's own site that states none is named by its id there
        (in'li: `PRV-341249`, which its distributors write inside their own reference)."""
        r = l.get("reference")
        if not r and self.p.landlord_ids and l["source"] in self.p.single_inventory_sources:
            return l.get("source_id")
        return r

    def one_numbering(self, a: dict, b: dict, ta: str, tb: str) -> bool:
        """Two different lot numbers tell two dwellings apart only when they belong to ONE numbering: the same
        advertiser on one site, a row of the landlord's own site, or two numbers that differ by their last digits
        (lots of one programme: 389690 / 389722). Two agencies' unrelated references say nothing."""
        p = self.p
        if not p.advertiser_refs:
            return True
        if same_advertiser(a, b) or a["source"] in p.single_inventory_sources or b["source"] in p.single_inventory_sources:
            return True
        keep = max(1, len(ta) - p.lot_ref_spread_digits)
        return ta[:keep] == tb[:keep]

    def reference_match(self, a: dict, b: dict) -> bool:
        ra, rb = ref_norm(self.ref(a)), ref_norm(self.ref(b))
        if ra and ra == rb and len(ra) >= 5:
            return True
        ta, tb = ref_tail(self.ref(a), self.p.ref_tail_digits), ref_tail(self.ref(b), self.p.ref_tail_digits)
        if ta and ta == tb:
            return True
        if self.p.landlord_ids:                  # the landlord's lot id inside its distributor's reference
            for x, y, rx, ry in ((a, b, ra, rb), (b, a, rb, ra)):
                if x["source"] in self.p.single_inventory_sources and embedded_ref(rx, ry):
                    return True
        return False

    def contained(self, a: dict, b: dict, n: int) -> int:
        """Evidence `contained`: the number of distinct real photos of the SMALLER gallery when it is (almost)
        entirely inside the other one, else 0. A gallery of one photo (a result card's thumbnail) only counts
        with surfaces within `contain_single_surface_m2` and the same room count stated on both sides."""
        p = self.p
        k = min(self.n_distinct.get(a["id"], 0), self.n_distinct.get(b["id"], 0))
        if not p.contain_basis or not k or not n:
            return 0
        if k == 1:
            close = abs(a["surface"] - b["surface"]) <= p.contain_single_surface_m2 + 1e-9
            return 1 if close and a.get("rooms") is not None and a.get("rooms") == b.get("rooms") else 0
        if k == 2:
            return 2 if n >= 2 else 0
        return k if n >= max(p.min_photo_matches, math.ceil(p.contain_share * k - 1e-9)) else 0

    def decimal_facts(self, a: dict, b: dict) -> bool:
        """Two publications stating the same surface to the cm² (81.42 = 81.42), in one commune, with the same room
        count, the same rent (within `facts_rent_eur`) and no other floor. Never two rows of a landlord's own site,
        never an e-mail placeholder (it has its own rule)."""
        p = self.p
        if not p.facts_decimal or is_placeholder(a) or is_placeholder(b):
            return False
        if a["source"] == b["source"] and a["source"] in p.single_inventory_sources:
            return False
        if any(float(x["surface"]).is_integer() for x in (a, b)) or abs(a["surface"] - b["surface"]) > p.decimal_surface_m2 + 1e-9:
            return False
        if not (a.get("insee") and a.get("insee") == b.get("insee")) or a.get("rooms") is None or a.get("rooms") != b.get("rooms"):
            return False
        if a.get("floor") is not None and b.get("floor") is not None and a["floor"] != b["floor"]:
            return False
        ra, rb = _rent(a), _rent(b)
        return ra is not None and rb is not None and abs(ra - rb) <= p.facts_rent_eur + 1e-9

    def placeholder_exact(self, a: dict, b: dict) -> bool:
        """An e-mail placeholder and a real row with the same commune, room count, surface (to 0.1 m²; 0.5 when one
        of them is in whole m²) and rent (the e-mail rounds it to the euro)."""
        p = self.p
        if not p.placeholder_facts or is_placeholder(a) == is_placeholder(b):
            return False
        if not (a.get("insee") and a.get("insee") == b.get("insee")) or a.get("rooms") is None or a.get("rooms") != b.get("rooms"):
            return False
        ra, rb = _rent(a), _rent(b)
        if ra is None or rb is None or abs(ra - rb) > p.facts_rent_eur + 1e-9:
            return False
        return abs(a["surface"] - b["surface"]) <= self.surface_tolerance(a, b, p.exact_surface_m2) + 1e-9

    def is_pointer(self, a: dict, b: dict) -> bool:
        """An aggregator row (Jinka) that names the site it took the ad from, and that site's own row."""
        for x, y in ((a, b), (b, a)):
            if origin_key(x) == (y["source"], str(y.get("source_id"))):
                return True
        return False

    def picture_match(self, a: dict, b: dict) -> bool:
        """An e-mail placeholder (`img-<picture key>`) and a row of the same site whose pictures hold that picture:
        the same ad, stored twice because the real row existed before the e-mail could be tied to it."""
        for x, y in ((a, b), (b, a)):
            key = self.placeholders.get(x["id"])
            if key and x["source"] == y["source"] and y["id"] in self.picture_rows.get(key, ()):
                return True
        return False

    def description_similarity(self, a: dict, b: dict) -> float | None:
        """Jaccard of the word 3-grams; None when a description is too short to say anything.
        When one text is a cut copy (much shorter), the share of the short one found in the long one."""
        sa, sb = self.shingles.get(a["id"], frozenset()), self.shingles.get(b["id"], frozenset())
        if min(len(sa), len(sb)) < self.p.desc_min_shingles:
            return None
        j = jaccard(sa, sb)
        (small, i_small), (big, _) = sorted(((sa, a["id"]), (sb, b["id"])), key=lambda x: len(x[0]))
        if len(small) * 2 <= len(big) or self.truncated.get(i_small):      # a cut copy (Jinka; SeLoger's 500 characters)
            j = max(j, len(small & big) / len(small))
        return round(j, 3)

    def surface_tolerance(self, a: dict, b: dict, tight: float) -> float:
        """`tight`, or half a m² when one of the two sites publishes whole m² (67 for 67.5)."""
        whole = any(float(x["surface"]).is_integer() for x in (a, b))
        return max(tight, 0.5) if whole else tight

    def facts_agree(self, a: dict, b: dict, surface: float) -> bool:
        """Same commune, same rent (within `price_tie_eur`), surfaces within `surface`, no other floor."""
        ra, rb = _rent(a), _rent(b)
        if ra is None or rb is None or abs(ra - rb) > self.p.price_tie_eur + 1e-9:
            return False
        if not (a.get("insee") and a.get("insee") == b.get("insee")):
            return False
        if a.get("floor") is not None and b.get("floor") is not None and a["floor"] != b["floor"]:
            return False
        return abs(a["surface"] - b["surface"]) <= self.surface_tolerance(a, b, surface) + 1e-9

    def room_apart(self, a: dict, b: dict) -> bool:
        """A room of a flat-share is never the same thing to rent as another room or as the whole flat. Two rows
        with one reference are the same room published twice; a "room" at the very rent of the other row is a whole
        flat filed under the site's flat-share heading."""
        ra, rb = a["id"] in self.rooms, b["id"] in self.rooms
        if not (ra or rb) or self.reference_match(a, b):
            return False
        if ra and rb:
            return True
        rent_a, rent_b = _rent(a), _rent(b)
        return rent_a is None or rent_b is None or abs(rent_a - rent_b) > self.p.price_tie_eur

    def exact_facts(self, a: dict, b: dict) -> bool:
        """Evidence `facts`: two publications with the same commune, the same floor (known on both sides), the same
        surface and the same rent. Two rows of one landlord's own site are never tied this way (twin lots)."""
        if not self.p.facts_basis:
            return False
        if self.decimal_facts(a, b):
            return True
        if a.get("floor") is None or b.get("floor") is None:
            return False
        if a["source"] == b["source"] and a["source"] in self.p.single_inventory_sources:
            return False
        ra, rb = _rent(a), _rent(b)
        if ra is None or rb is None:
            return False
        # the same rent to the cent, or one site's rent rounded to the euro by the other (1 821.84 -> 1 822); two
        # rents that are merely close (1 249.15 and 1 250) are two publications of two flats
        rounded = float(ra).is_integer() != float(rb).is_integer() and abs(ra - rb) <= 0.5
        return (abs(ra - rb) <= 0.011 or rounded) and self.facts_agree(a, b, self.p.exact_surface_m2)

    def compare(self, a: dict, b: dict) -> dict:
        """Evidence of one pair: {verdict: same | twin | no, basis, n_photos, desc_sim, why, rent_gap}.
        `twin`: the evidence is there but the rows are two dwellings (other floor / lot)."""
        p = self.p
        ev = {"a": a["id"], "b": b["id"], "verdict": "no", "basis": None, "n_photos": 0, "desc_sim": None, "why": None}
        ra, rb = _rent(a), _rent(b)
        ev["rent_gap"] = None if ra is None or rb is None else round(abs(ra - rb), 2)
        if deal.of(a) != deal.of(b):           # never two kinds in one group, not even through a pointer
            ev["why"] = "deal"
            return ev
        if self.is_pointer(a, b):
            ev.update(verdict="same", basis="origin")
            return ev
        picture = self.picture_match(a, b)
        why = self.constraints(a, b)
        if why:
            ev["why"] = why
            if picture:
                ev["picture"] = True             # same picture, other facts: shown for review, never merged
            return ev
        ha, hb = self.hashes.get(a["id"], []), self.hashes.get(b["id"], [])
        n = photo_matches(ha, hb, p.photo_max_hamming) if ha and hb else 0
        sim = self.description_similarity(a, b)
        ev.update(n_photos=n, desc_sim=sim)
        if self.room_apart(a, b):
            ev["why"] = "flat-share room"               # a room and anything else: two things to rent, whatever they share
            return ev
        k = self.contained(a, b, n)
        if k:
            ev["contained"] = k                         # distinct photos of the smaller gallery, all (or nearly) in the other
        if self.reference_match(a, b):
            basis = "reference"
        elif picture:
            basis = "picture"
        elif n >= p.min_photo_matches:
            basis = "photos"
        elif k:
            basis = "contained"                         # the single photo of the smaller gallery, and the facts
        elif n >= 1 and min(_photo_count(a), _photo_count(b)) <= p.few_photos and sim is not None and sim >= p.desc_similar:
            basis = "photos+description"
        elif (not ha or not hb) and sim is not None and sim >= p.desc_very_similar:
            basis = "description"
        elif self.exact_facts(a, b):
            basis = "facts"
        else:
            ev["why"] = "no evidence" if not n and sim is None else "evidence too weak"
            return ev
        ev["basis"] = basis
        distinct = self.distinct_dwellings(a, b)
        if not distinct and basis == "description" and \
                abs(a["surface"] - b["surface"]) > self.surface_tolerance(a, b, p.desc_only_surface_m2) + 1e-9:
            distinct = "surface"                        # the same text for two surfaces: two lots of one programme
        if distinct:
            ev.update(verdict="twin", why=distinct)
        else:
            ev["verdict"] = "same"
            ra, rb = ref_norm(a.get("reference")), ref_norm(b.get("reference"))
            one = same_advertiser(a, b) if p.advertiser_refs else a["source"] == b["source"]
            if one and ra and rb and ra != rb:
                ev["note"] = "two references on one site"       # published again, or two flats of one landing: to review
            if basis != "facts" and (self.exact_facts(a, b) or self.decimal_facts(a, b)):
                ev["facts"] = True                      # the facts agree exactly too (classes only)
        return ev

    # ---- review classes: how sure a pair is (never changes what is grouped) ----------------------
    def classify(self, a: dict, b: dict, ev: dict) -> tuple[str, str]:
        """(class, rule) of a pair the rule confirmed (`same`) or found to be two dwellings (`twin`)."""
        p, basis, n, sim = self.p, ev["basis"], ev["n_photos"], ev["desc_sim"]
        if ev["verdict"] == "twin":
            if ev["why"] == "reference":              # one advertiser, two references, a floor unknown: maybe one flat
                return "near_miss", "veto:reference"
            if ev["why"] == "surface":
                return "near_miss", "lots:surface"     # the same text, two surfaces
            if ev["why"] != "floor" and a.get("floor") is not None and a.get("floor") == b.get("floor"):
                if p.landlord_lots_sure and self.surely_lots(a, b, ev["why"]):
                    return "sure", "lots"              # two lots one advertiser numbers itself, or two entries of its own site
                return "near_miss", "lots:same-floor"  # two lot numbers on one floor
            return "sure", "lots"
        cross = bool(a.get("insee") and b.get("insee") and a["insee"] != b["insee"])
        if basis == "origin":
            return "sure", "origin"
        if ev.get("note"):
            return "uncertain", "new-reference"       # same advertiser, new reference, same floor
        if basis == "reference":
            return ("probable", "reference:cross-commune") if cross else ("sure", "reference")
        if cross:
            return "uncertain", "cross-commune"
        if basis == "picture":
            return "probable", "placeholder:picture"
        if basis == "placeholder":
            return "sure", "placeholder:unique"
        if basis == "contained":
            return "sure", "photo:contained"          # the only photo of one listing is in the other's gallery, same surface and rooms
        facts = p.supported_sure and (ev.get("facts") or basis == "facts")
        if basis == "photos":
            if n >= p.sure_photo_matches or (sim is not None and sim >= p.desc_similar):
                return "sure", "photos"
            if ev.get("contained"):
                return "sure", "photos:contained"     # the smaller gallery is entirely inside the other one
            return ("sure", "photos+facts") if facts else ("probable", "photos:few")
        if basis == "photos+description":
            return ("sure", "photo+text+facts") if facts else ("uncertain", "photo+text")
        if basis == "facts":
            if self.decimal_facts(a, b):
                return "sure", "facts:decimal"        # the same surface to the cm² on two sites, same rooms and rent
            if p.supported_sure and (n >= 1 or (sim is not None and sim >= p.desc_similar)):
                return "sure", "facts:supported"      # the exact facts and a photo or the text in common
            return "probable", "facts:exact"
        if facts:
            return "sure", "description+facts"        # the same text and exactly the same facts
        if (sim or 0) >= p.desc_identical:
            return "probable", "description:identical"
        if self.facts_agree(a, b, p.near_surface_m2):
            return "probable", "description:facts"    # very similar text, same floor, surface and rent
        return "uncertain", "description"

    def surely_lots(self, a: dict, b: dict, why: str) -> bool:
        """Two rows on one floor that are two dwellings without a doubt: two lot numbers of one advertiser on one
        site (or of the landlord's own site), or two entries of a landlord's site whose surface or rent differs.
        (Left as a question: the same facts under two ids of a landlord's site, which may be one lot listed again.)"""
        if why == "lot reference":
            return same_advertiser(a, b) or a["source"] in self.p.single_inventory_sources \
                or b["source"] in self.p.single_inventory_sources
        if why == "two entries of the landlord's own site":
            ra, rb = _rent(a), _rent(b)
            return abs(a["surface"] - b["surface"]) > self.p.exact_surface_m2 + 1e-9 \
                or (ra is not None and rb is not None and abs(ra - rb) > self.p.price_tie_eur + 1e-9)
        return False

    def near_rule(self, a: dict, b: dict, ev: dict) -> str | None:
        """Rule name of a pair the rule did NOT confirm but that may be one flat, else None."""
        p = self.p
        if ev["why"] not in ("no evidence", "evidence too weak"):
            return "placeholder:picture" if ev.get("picture") else None     # fails the candidate conditions, or a room
        if self.distinct_dwellings(a, b) is not None:
            return None                                # two lots of one programme
        if ev["n_photos"]:
            return "photo:one"
        if (ev["desc_sim"] or 0) >= p.desc_similar:
            return "text:similar"
        ra, rb = _rent(a), _rent(b)
        if ra is None or rb is None or abs(a["surface"] - b["surface"]) > p.near_surface_m2 + 1e-9:
            return None
        if abs(ra - rb) > max(p.near_rent_eur, p.near_rent_pct * max(ra, rb)) + 1e-9:
            return None
        return "placeholder:facts" if is_placeholder(a) or is_placeholder(b) else "facts"

    def review_score(self, a: dict, b: dict, ev: dict) -> float:
        """Review order inside a class, highest first: the near misses most likely to be one flat, and the merged
        pairs with the least evidence. Nothing else reads it."""
        rule, sim, gap = ev.get("rule"), ev.get("desc_sim") or 0.0, ev.get("rent_gap")
        if rule in ("facts", "placeholder:facts"):
            s = 0.45 + (0.2 if gap is not None and gap <= self.p.price_tie_eur else 0.0)
            s += 0.1 if abs((a.get("surface") or 0) - (b.get("surface") or 0)) <= 0.05 else 0.0
            s += 0.1 if a.get("floor") is not None and a.get("floor") == b.get("floor") else 0.0
            s += 0.1 if rule == "placeholder:facts" else 0.0
            s -= 0.2 if self.hashes.get(a["id"]) and self.hashes.get(b["id"]) else 0.0   # both have pictures, none shared
            return round(max(0.05, min(s, 0.95)), 3)
        fixed = {"placeholder:picture": 0.95, "chain-guard": 0.9, "photo:one": 0.75, "veto:reference": 0.65,
                 "lots:same-floor": 0.4, "lots:surface": 0.4, "new-reference": 0.9, "cross-commune": 0.8, "photo+text": 0.7,
                 "reference:cross-commune": 0.5, "photos:few": 0.4, "description:identical": 0.2}
        if rule in fixed:
            return fixed[rule]
        if rule == "text:similar":
            return round(0.3 + 0.5 * min(1.0, max(0.0, (sim - self.p.desc_similar) / (1 - self.p.desc_similar))), 3)
        if rule == "description":
            return round(0.6 + min(0.3, max(0.0, self.p.desc_identical - sim)), 3)
        return 0.5

    def facts(self, a: dict, b: dict) -> dict:
        """What the two rows say, side by side: the comparison the review page shows."""
        ra, rb = ref_norm(a.get("reference")), ref_norm(b.get("reference"))
        return {**basic_facts(a, b), "reference_match": self.reference_match(a, b) if ra and rb else None,
                "photos": [len(self.hashes.get(a["id"], [])), len(self.hashes.get(b["id"], []))]}


def basic_facts(a: dict, b: dict) -> dict:
    """The stored fields of two listings side by side (no fingerprint, no text comparison)."""
    d = _haversine_m(a, b)
    ra, rb = _rent(a), _rent(b)
    return {"surface": [a.get("surface"), b.get("surface")], "rooms": [a.get("rooms"), b.get("rooms")],
            "floor": [a.get("floor"), b.get("floor")], "rent": [ra, rb],
            "rent_gap": None if ra is None or rb is None else round(abs(ra - rb), 2),
            "reference": [a.get("reference"), b.get("reference")],
            "agency": [a.get("agency_name"), b.get("agency_name")],
            "same_commune": (a["insee"] == b["insee"]) if a.get("insee") and b.get("insee") else None,
            "distance_m": None if d is None else round(d),
            "placeholder": [is_placeholder(a), is_placeholder(b)]}


def strength(ev: dict) -> tuple:
    """Sort key: the surest evidence first; the rent gap only orders otherwise equal candidates."""
    return (BASIS_RANK[ev["basis"]], -ev["n_photos"], -(ev["desc_sim"] or 0.0),
            ev["rent_gap"] if ev["rent_gap"] is not None else 1e9, ev["a"], ev["b"])


def _pair(i: int, j: int) -> tuple[int, int]:
    return (i, j) if i < j else (j, i)


@dataclass
class Result:
    groups: dict[int, int | None]                 # listing id -> group id
    kinds: dict[int, str]                         # group id -> same | lots
    members: dict[int, list[int]]                 # group id -> listing ids
    evidence: dict[int, dict]                     # listing id -> the pair evidence that ties it to its group
    twins: list[dict] = field(default_factory=list)       # pairs left apart: two dwellings
    refused: list[dict] = field(default_factory=list)     # confirmed pairs not merged (chaining guard)
    weak: list[dict] = field(default_factory=list)        # near misses: some evidence, under the thresholds
    # review (SCHEMA.md, "Review of the doubtful pairs")
    candidates: list[dict] = field(default_factory=list)  # pairs to review: probable | uncertain | near_miss
    applied: list[dict] = field(default_factory=list)     # decisions in force
    conflicts: list[dict] = field(default_factory=list)   # decisions ignored because newer ones contradict them
    orphans: list[dict] = field(default_factory=list)     # decisions about a listing that no longer exists
    splits: list[dict] = field(default_factory=list)      # evidence refused because of a `different` / `lots` decision
    flats: dict[int, int] = field(default_factory=dict)   # listing id -> its flat (smallest listing id of the flat)

    def labels(self) -> dict[int, str | None]:
        return {i: (None if g is None else f"dup-{g}") for i, g in self.groups.items()}


@dataclass
class Evidence:
    """Everything that depends on the listings and the fingerprints only: the costly part of a pass.
    `assemble` turns it into groups under the decisions in force (cheap: a decision never changes it)."""
    corpus: Corpus
    edges: list[dict]                             # pairs the rule confirms as one flat
    twins: list[dict]                             # pairs with the evidence, found to be two dwellings
    near: list[dict]                              # pairs the rule does not confirm but that may be one flat


def pair_evidence(listings: list[dict], hashes: dict[int, list[int]] | None = None, params: Params | None = None) -> Evidence:
    c = Corpus(listings, hashes, params)
    p = c.p
    edges, twins, near = [], [], []
    # candidate pairs: aggregator pointers, e-mail placeholders and the rows holding their picture, then every
    # pair of close surfaces (sorted sweep)
    by_key = {(l["source"], str(l.get("source_id"))): i for i, l in c.listings.items()}
    pairs = set()
    for i, l in c.listings.items():
        j = by_key.get(origin_key(l))
        if j is not None and j != i:
            pairs.add(_pair(i, j))
    for i, key in c.placeholders.items():
        for j in c.picture_rows.get(key, ()):
            if c.listings[j]["source"] == c.listings[i]["source"]:
                pairs.add(_pair(i, j))
    by_surface = sorted((l["surface"], i) for i, l in c.listings.items() if l.get("surface") is not None)
    for x, (sa, i) in enumerate(by_surface):
        for sb, j in by_surface[x + 1:]:
            if sb - sa > max(p.surface_abs_m2, p.surface_pct * sb) + 1e-9:
                break
            pairs.add(_pair(i, j))
    for i, j in sorted(pairs):
        a, b = c.listings[i], c.listings[j]
        ev = c.compare(a, b)
        if ev["verdict"] in ("same", "twin"):
            ev["cls"], ev["rule"] = c.classify(a, b, ev)
            (edges if ev["verdict"] == "same" else twins).append(ev)
        else:
            rule = c.near_rule(a, b, ev)
            if rule:
                ev.update(cls="near_miss", rule=rule)
                if rule == "placeholder:facts" and c.placeholder_exact(a, b):
                    ev["exact"] = True                  # see `assemble`: merged when this is the placeholder's only flat
                near.append(ev)
    edges, near = _unambiguous(c, edges, near)
    return Evidence(corpus=c, edges=edges, twins=twins, near=near)


def _unambiguous(c: Corpus, edges: list[dict], near: list[dict]) -> tuple[list[dict], list[dict]]:
    """A gallery of one or two photos found inside the galleries of two listings that cannot be one flat (the
    picture of a programme on the cards of two of its lots) proves nothing: such `contained` pairs go back to what
    they were without that evidence (`photos` for two photos, a near miss for one)."""
    small = [e for e in edges if e["basis"] in ("contained", "photos") and e.get("contained", 9) <= 2]
    targets: dict[int, list[int]] = {}
    for e in small:
        ka, kb = c.n_distinct.get(e["a"], 0), c.n_distinct.get(e["b"], 0)
        if ka <= kb:
            targets.setdefault(e["a"], []).append(e["b"])
        if kb <= ka:
            targets.setdefault(e["b"], []).append(e["a"])

    def clash(i: int) -> bool:
        ts = targets.get(i, [])
        return any(c.constraints(c.listings[x], c.listings[y], direct=False) or c.distinct_dwellings(c.listings[x], c.listings[y])
                   for n_, x in enumerate(ts) for y in ts[n_ + 1:])

    doubtful = {i for i in targets if len(targets[i]) > 1 and clash(i)}
    if not doubtful:
        return edges, near
    kept = []
    for e in edges:
        if e in small and (e["a"] in doubtful or e["b"] in doubtful):
            a, b = c.listings[e["a"]], c.listings[e["b"]]
            e.pop("contained", None)
            if e["basis"] == "photos":
                e["cls"], e["rule"] = c.classify(a, b, e)
                kept.append(e)
            else:
                e.update(verdict="no", basis=None, why="evidence too weak", cls="near_miss", rule="photo:one")
                e.pop("facts", None)
                near.append(e)
        else:
            kept.append(e)
    return kept, near


class _Sets:
    """Union-find over listing ids."""

    def __init__(self, ids):
        self.parent = {i: i for i in ids}

    def find(self, i):
        parent = self.parent
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(self, i, j) -> bool:
        ri, rj = self.find(i), self.find(j)
        if ri == rj:
            return False
        self.parent[max(ri, rj)] = min(ri, rj)
        return True


def _path(edges: dict[tuple[int, int], dict], a: int, b: int) -> list[dict]:
    """Decisions that tie a to b through forced pairs (breadth first), [] when they are not tied."""
    nxt: dict[int, list] = {}
    for (x, y), d in edges.items():
        nxt.setdefault(x, []).append((y, d))
        nxt.setdefault(y, []).append((x, d))
    seen, queue = {a: []}, [a]
    while queue:
        x = queue.pop(0)
        if x == b:
            return seen[x]
        for y, d in nxt.get(x, ()):
            if y not in seen:
                seen[y] = seen[x] + [d]
                queue.append(y)
    return []


@dataclass
class Decided:
    """The decisions of the review once sorted out (see `resolve_decisions`)."""
    flat: "_Sets"                                 # listings forced into one flat (`same`)
    card: "_Sets"                                 # listings forced into one group (`same`, `lots`)
    apart_flat: dict                              # pair -> decision: never one flat (`different`, `lots`)
    apart_card: dict                              # pair -> decision: never one group (`different`)
    forced: dict                                  # pair -> accepted `same` / `lots` decision
    applied: list
    conflicts: list                               # [{"ignored": decision, "against": [decisions]}]
    orphans: list


def resolve_decisions(decisions: list[dict] | None, known) -> Decided:
    """Sort the decisions ({a, b, decision, id, decided_at}) out, newest first: a decision that cannot hold together
    with newer ones (A = B, B = C, then an older A ≠ C) is ignored and reported with the decisions it contradicts;
    one about a listing that is not in `known` is an orphan. Nothing raises."""
    flat, card = _Sets(known), _Sets(known)            # forced into one flat (`same`) / into one group (`same`, `lots`)
    apart_flat: dict[tuple, dict] = {}             # never one flat: `different` and `lots`
    apart_card: dict[tuple, dict] = {}             # never one group: `different`
    forced: dict[tuple, dict] = {}                 # accepted `same` and `lots`, by pair
    applied, conflicts, orphans = [], [], []

    def joins(sets: _Sets, a: int, b: int, apart: dict):
        """The pair of `apart` that uniting a and b would put together, or None."""
        ra, rb = sets.find(a), sets.find(b)
        if ra == rb:
            return None
        return next((k for k in apart if {sets.find(k[0]), sets.find(k[1])} == {ra, rb}), None)

    order = sorted(decisions or [], key=lambda d: (str(d.get("decided_at") or ""), d.get("id") or 0), reverse=True)
    for d in order:
        if d.get("decision") not in DECISIONS or d.get("a") == d.get("b"):
            continue
        if d.get("a") not in known or d.get("b") not in known:
            orphans.append(d)
            continue
        a, b = _pair(d["a"], d["b"])
        kind, against = d["decision"], None
        if kind == "different":
            if card.find(a) == card.find(b):
                against = _path(forced, a, b)
        else:
            if kind == "lots" and flat.find(a) == flat.find(b):
                against = _path({k: v for k, v in forced.items() if v["decision"] == "same"}, a, b)
            else:
                clash = (joins(flat, a, b, apart_flat) if kind == "same" else None) or joins(card, a, b, apart_card)
                if clash:
                    block = apart_flat.get(clash) or apart_card[clash]
                    against = [block] + _path({**forced, (a, b): d}, clash[0], clash[1])
                    against = [x for x in against if x is not d]
        if against is not None:
            conflicts.append({"ignored": d, "against": against})
            continue
        applied.append(d)
        if kind == "different":
            apart_flat[(a, b)] = apart_card[(a, b)] = d
        else:
            forced[(a, b)] = d
            card.union(a, b)
            if kind == "same":
                flat.union(a, b)
            else:
                apart_flat[(a, b)] = d

    return Decided(flat, card, apart_flat, apart_card, forced, applied, conflicts, orphans)


def assemble(evd: Evidence, decisions: list[dict] | None = None, previous: dict[int, int] | None = None) -> Result:
    """Groups from the pair evidence, under the decisions of the review ({a, b, decision, id, decided_at}).

    Decisions are authoritative: `same` makes the two listings one flat whatever the rule says, and bridges what
    the rule tied to each of them; `different` forbids one group holding both, also through other listings (the
    weakest tie of the chain is the one left out, see `splits`); `lots` forbids one flat holding both and puts
    them in one group of kind `lots`. Two decisions that cannot both hold: the most recent wins, the other is
    ignored and reported in `conflicts`."""
    c, p = evd.corpus, evd.corpus.p
    ids = sorted(c.listings)
    # a decision never ties a sale and a rental (lot H §11.2): such a decision is left out, as if it did not exist
    decisions = [d for d in decisions or [] if not (d.get("a") in c.listings and d.get("b") in c.listings
                 and deal.of(c.listings[d["a"]]) != deal.of(c.listings[d["b"]]))]

    dec = resolve_decisions(decisions, c.listings)
    apart_flat, apart_card, forced = dec.apart_flat, dec.apart_card, dec.forced
    applied, conflicts, orphans = dec.applied, dec.conflicts, dec.orphans

    def forced_ev(a: int, b: int, d: dict) -> dict:
        ev = c.compare(c.listings[a], c.listings[b])
        ev.update(basis_rule=ev.get("basis"), basis="decision", decision=d["decision"], verdict="same")
        return ev

    # ---- groups --------------------------------------------------------------------------------------------------
    # Two layers. `comp`: what the RULE ties together; its chaining guard works inside these sets exactly as it
    # does without any decision. `whole`: the same sets plus the pairs a decision forces together (a decision
    # bridges two sets whatever their facts: everything the rule tied to either side comes along). A decision
    # that keeps two listings apart is checked on `whole`, so it also holds through other listings.
    parent = {i: i for i in ids}
    comp = {i: [i] for i in ids}
    whole = _Sets(ids)
    pointer_pairs = {(e["a"], e["b"]) for e in evd.edges if e["basis"] == "origin"}
    tie: dict[int, dict] = {}
    splits: list[dict] = []

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def tied(ev: dict) -> None:
        whole.union(ev["a"], ev["b"])
        for k in (ev["a"], ev["b"]):
            if k not in tie or strength(ev) < strength(tie[k]):
                tie[k] = ev

    def fits(i, j, lots: bool) -> bool:
        if _pair(i, j) in pointer_pairs:
            return True
        a, b = c.listings[i], c.listings[j]
        if c.constraints(a, b, direct=False):
            return False
        return lots or c.distinct_dwellings(a, b) is None

    def blocked(a: int, b: int, apart: dict):
        """The pair a decision keeps apart that tying a and b would put together, or None."""
        ra, rb = whole.find(a), whole.find(b)
        if ra == rb or not apart:
            return None
        return next((k for k in apart if {whole.find(k[0]), whole.find(k[1])} == {ra, rb}), None)

    def merge(evs, lots: bool) -> list[dict]:
        refused, apart = [], (apart_card if lots else apart_flat)
        for ev in sorted(evs, key=strength):            # surest first: under a decision, the weakest tie is the one cut
            ra, rb = find(ev["a"]), find(ev["b"])
            if ra == rb:
                continue
            block = blocked(ev["a"], ev["b"], apart)
            if block:
                splits.append({"cut": ev, "decision": apart[block]})
                continue
            # chaining guard: every member of one side must be able to be the same flat as every member of the other
            if not all(fits(i, j, lots) for i in comp[ra] for j in comp[rb]):
                refused.append(ev)
                continue
            lo, hi = min(ra, rb), max(ra, rb)
            parent[hi] = lo
            comp[lo] += comp.pop(hi)
            tied(ev)
        return refused

    for (a, b), d in sorted(forced.items()):
        if d["decision"] == "same":
            tied(forced_ev(a, b, d))
    refused = merge(evd.edges, lots=False)
    # e-mail placeholders (no picture file, no text, no floor): one whose commune, rooms, surface and rent match
    # exactly ONE flat is that flat; one that matches two flats stays a question
    options: dict[int, list[dict]] = {}
    for ev in evd.near if p.placeholder_facts else ():
        if ev.get("rule") == "placeholder:facts" and (ev["a"] in c.placeholders) != (ev["b"] in c.placeholders) \
                and (ev["a"], ev["b"]) not in apart_flat:
            options.setdefault(ev["a"] if ev["a"] in c.placeholders else ev["b"], []).append(ev)
    unique = []
    # a flat with known twin lots (same pictures or text on another floor / lot number, or decided `lots`): the e-mail
    # states no floor and no reference, it cannot say which lot it announces (decision #212 of 18/11/2026)
    twin_ids = {i for t in evd.twins for i in (t["a"], t["b"])} | {i for k, d in forced.items() if d["decision"] == "lots" for i in k}
    programmes = set() if p.placeholder_programmes else {whole.find(i) for i in twin_ids}
    for ph, evs in options.items():
        roots = {whole.find(ev["b"] if ev["a"] == ph else ev["a"]) for ev in evs}
        if len(roots) == 1 and not roots & programmes:
            unique += [{**ev, "verdict": "same", "basis": "placeholder", "why": None, "cls": "sure", "rule": "placeholder:unique"}
                       for ev in evs if ev.get("exact")]
    refused += merge(unique, lots=False)
    before = {i: whole.find(i) for i in ids}        # the flats; what follows only puts flats on one card
    for (a, b), d in sorted(forced.items()):
        if d["decision"] == "lots":
            tied(forced_ev(a, b, d))
    # programmes the reviewers know: an advertiser in a commune for which several pairs were decided `lots`. Its other
    # pairs that look alike without being confirmed as one flat are lots too, without a question each.
    programme = lambda i: (re.sub(r"[^a-z0-9]", "", str(c.listings[i].get("agency_name") or "").lower()), c.listings[i].get("insee"))
    known: dict[tuple, int] = {}
    for (a, b), d in forced.items():
        if d["decision"] == "lots" and programme(a) == programme(b) and all(programme(a)):
            known[programme(a)] = known.get(programme(a), 0) + 1
    known = {k for k, n_ in known.items() if p.programme_min_lots and n_ >= p.programme_min_lots}
    in_programme = lambda ev: (programme(ev["a"]) in known and programme(ev["a"]) == programme(ev["b"])
                               and (ev.get("desc_sim") or 0) >= p.desc_similar and before[ev["a"]] != before[ev["b"]])
    auto_lots = [{**ev, "verdict": "twin", "basis": ev["basis"] or "programme", "cls": "sure", "rule": "lots:programme"}
                 for ev in evd.near + [t for t in evd.twins if t["cls"] != "sure"] if known and in_programme(ev)]
    auto_pairs = {(ev["a"], ev["b"]) for ev in auto_lots}
    if p.group_twin_lots:
        merge(evd.twins + auto_lots, lots=True)
    cards: dict[int, list[int]] = {}
    for i in ids:
        cards.setdefault(whole.find(i), []).append(i)
    lot_roots = {root for root, m in cards.items() if len({before[k] for k in m}) > 1}

    # stable group ids: a group keeps the id it had; a new group takes its smallest listing id
    previous = previous or {}
    comps = sorted((sorted(m) for m in cards.values() if len(m) > 1), key=lambda m: m[0])
    taken: set[int] = set()
    gid_of: dict[int, int] = {}
    claims = []
    for n, m in enumerate(comps):
        votes: dict[int, int] = {}
        for i in m:
            if previous.get(i) is not None:
                votes[previous[i]] = votes.get(previous[i], 0) + 1
        for g, v in votes.items():
            claims.append((-v, g, n))
    for _, g, n in sorted(claims):
        if g not in taken and n not in gid_of:
            gid_of[n] = g
            taken.add(g)
    for n, m in enumerate(comps):
        if n not in gid_of:
            g = next(i for i in m if i not in taken)
            gid_of[n] = g
            taken.add(g)
    groups: dict[int, int | None] = {i: None for i in ids}
    kinds, members = {}, {}
    for n, m in enumerate(comps):
        g = gid_of[n]
        members[g] = m
        kinds[g] = "lots" if whole.find(m[0]) in lot_roots else "same"
        for i in m:
            groups[i] = g

    # ---- pairs to review --------------------------------------------------------------------------------------------
    decided = {_pair(d["a"], d["b"]) for d in applied}
    cands: dict[tuple, dict] = {}
    flats: dict[int, set[int]] = {}
    for i, root in before.items():
        flats.setdefault(root, set()).add(i)

    def cand(ev: dict, merged: str, **more) -> dict:
        a, b = c.listings[ev["a"]], c.listings[ev["b"]]
        out = {**ev, **more, "merged": merged}
        out["score"] = c.review_score(a, b, out)
        return out

    # merged as one flat on doubtful evidence: inside each flat, the ties that hold it together when the surest
    # ties are taken first (a listing tied by a sure pair is not a question, whatever its other pairs)
    tree = _Sets(ids)
    for a, b in decided:
        tree.union(a, b)
    inside = [ev for ev in evd.edges if before[ev["a"]] == before[ev["b"]]]
    for ev in sorted(inside, key=lambda e: (CLASS_RANK[e["cls"]], strength(e))):
        if tree.union(ev["a"], ev["b"]) and ev["cls"] != "sure":
            cands[(ev["a"], ev["b"])] = cand(ev, "same")
    # not merged as one flat but plausible: one question per pair of flats, the likeliest pair
    best: dict[tuple, dict] = {}
    loose = ([cand(ev, "apart") for ev in evd.near if (ev["a"], ev["b"]) not in auto_pairs]
             + [cand(ev, "apart", cls="near_miss", rule="chain-guard") for ev in refused]
             + [cand(ev, "lots" if groups[ev["a"]] is not None and groups[ev["a"]] == groups[ev["b"]] else "apart")
                for ev in evd.twins if ev["cls"] != "sure" and (ev["a"], ev["b"]) not in auto_pairs])
    for ev in loose:
        fa, fb = before[ev["a"]], before[ev["b"]]
        if fa == fb or (ev["a"], ev["b"]) in decided:
            continue
        A, B = flats[fa], flats[fb]
        if any((k[0] in A and k[1] in B) or (k[0] in B and k[1] in A) for k in apart_flat):
            continue                               # already answered for these two flats
        key = _pair(fa, fb)
        if key not in best or (ev["score"], -ev["a"], -ev["b"]) > (best[key]["score"], -best[key]["a"], -best[key]["b"]):
            best[key] = ev
    for ev in best.values():
        cands[(ev["a"], ev["b"])] = ev
    for ev in cands.values():
        ev["groups"] = [groups[ev["a"]], groups[ev["b"]]]

    return Result(groups=groups, kinds=kinds, members=members,
                  evidence={i: tie[i] for i in ids if groups[i] is not None and i in tie},
                  twins=[] if p.group_twin_lots else evd.twins, refused=refused,
                  weak=[ev for ev in evd.near if ev["rule"] in ("photo:one", "text:similar")],
                  candidates=sorted(cands.values(), key=lambda e: (CLASS_RANK[e["cls"]], -e["score"], e["a"], e["b"])),
                  applied=applied, conflicts=conflicts, orphans=orphans, splits=splits,
                  flats={i: min(flats[before[i]]) for i in ids})


def compute(listings: list[dict], hashes: dict[int, list[int]] | None = None, params: Params | None = None,
            previous: dict[int, int] | None = None, decisions: list[dict] | None = None) -> Result:
    """Group the listings. `previous` (listing id -> group id of the last pass) keeps the group ids stable;
    `decisions` are those of the review (see `assemble`)."""
    return assemble(pair_evidence(listings, hashes, params), decisions, previous)


def group(listings: list[dict], hashes: dict[int, list[int]] | None = None, params: Params | None = None) -> dict:
    """listing id -> 'dup-<group id>' or None when alone."""
    return compute(listings, hashes, params).labels()


# ---- database -------------------------------------------------------------------------------
COLUMNS = ("id, source, source_id, origin, origin_id, postal_code, insee, surface, rooms, floor, rent_cc, rent_hc, "
           "charges, reference, agency_name, description, photos, lat, lon, geo_precision_m, status, thumbnail_url, "
           "city, title, property_type, deal, price")


REVIEW_TABLES = ("dup_candidates", "dup_decisions")
_EVIDENCE: dict = {"key": None, "evidence": None}       # last pair evidence of this process (see `regroup`)


def ensure_review_tables(conn) -> None:
    """Create `dup_candidates` / `dup_decisions` when the database predates them (additive)."""
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN (?,?)", REVIEW_TABLES)}
    if len(have) < len(REVIEW_TABLES):
        from ..db import DEDUP_REVIEW_DDL
        for stmt in DEDUP_REVIEW_DDL.split(";"):
            if stmt.strip():
                conn.execute(stmt)


def load_decisions(conn, listings: dict[int, dict] | None = None) -> list[dict]:
    """The decisions of the review as `assemble` reads them. With `listings` (id -> row), a decision whose listing
    row was created again under another id is pointed at the new row (same source and source_id), and the stored
    keys follow a listing whose source_id changed (an e-mail placeholder that became the real ad)."""
    rows = [dict(r) for r in conn.execute("SELECT * FROM dup_decisions ORDER BY id")]
    if listings is not None:
        by_key = {f"{l['source']}:{l['source_id']}": i for i, l in listings.items()}
        for r in rows:
            ids = {}
            for side in ("a", "b"):
                i, key = r[f"{side}_id"], r[f"{side}_key"]
                if i in listings:
                    now_key = f"{listings[i]['source']}:{listings[i]['source_id']}"
                    if key != now_key:
                        conn.execute(f"UPDATE dup_decisions SET {side}_key=? WHERE id=?", (now_key, r["id"]))
                        r[f"{side}_key"] = now_key
                    ids[side] = i
                else:
                    ids[side] = by_key.get(key, i)
            a, b = _pair(ids["a"], ids["b"])
            if (a, b) != (r["a_id"], r["b_id"]) and a != b:
                keys = (r["a_key"], r["b_key"]) if ids["a"] == a else (r["b_key"], r["a_key"])
                try:
                    conn.execute("UPDATE dup_decisions SET a_id=?, b_id=?, a_key=?, b_key=? WHERE id=?", (a, b, *keys, r["id"]))
                    r.update(a_id=a, b_id=b, a_key=keys[0], b_key=keys[1])
                except Exception:  # noqa: BLE001  another decision already holds that pair: this one stays an orphan
                    pass
    return [{**r, "a": r["a_id"], "b": r["b_id"]} for r in rows]


def _matching_photos(c: Corpus, rows: dict[int, list], a: int, b: int) -> list[list[str]]:
    """Addresses of the pictures the two listings share: [[picture of a, picture of b], ...]."""
    ra = [(u, h) for u, h in rows.get(a, []) if not c.is_generic(h)]
    rb = [(u, h) for u, h in rows.get(b, []) if not c.is_generic(h)]
    if not ra or not rb:
        return []
    return [[ra[i][0], rb[j][0]] for i, j in photo_pairs([h for _, h in ra], [h for _, h in rb], c.p.photo_max_hamming)]


NOT_REAL_KINDS = ("logo", "dpe", "situation")       # `photo_gallery.kind`: pictures that show no dwelling


def load_photos(conn, full: bool = True) -> dict[int, list[tuple[str, int]]]:
    """listing id -> [(address, fingerprint)] of its own photos: the first ones (`photo_hashes`), then, with `full`,
    every other photo the merged gallery looked at (`photo_gallery`: all the photos of the listings that share a
    flat and of the eligible ones). Left out: what the gallery calls generic, a logo, an energy label or a site
    plan, and rows of an address the listing no longer shows. No file is read, nothing is downloaded."""
    rows: dict[int, list[tuple[str, int]]] = {}
    for r in conn.execute("SELECT listing_id, url, phash FROM photo_hashes WHERE phash IS NOT NULL ORDER BY listing_id, idx"):
        rows.setdefault(r["listing_id"], []).append((r["url"], int(r["phash"], 16)))
    if not full:
        return rows
    cols = {r[1] for r in conn.execute("PRAGMA table_info(photo_gallery)")}
    if not cols:                                    # a database without the gallery table
        return rows
    gallery = conn.execute(f"SELECT listing_id, url, phash, generic, {'kind' if 'kind' in cols else 'NULL'} AS kind FROM photo_gallery "
                           "WHERE state='ok' AND phash IS NOT NULL ORDER BY listing_id, rowid").fetchall()
    shown: dict[int, set] = {}
    for i in {r["listing_id"] for r in gallery}:
        shown[i] = {u for u, _ in rows.get(i, ())}
    for r in conn.execute("SELECT id, photos FROM listings WHERE photos IS NOT NULL"):
        if r["id"] in shown:
            try:
                shown[r["id"]] |= {u for u in json.loads(r["photos"] or "[]") if isinstance(u, str)}
            except ValueError:
                pass
    drop, more = set(), []
    for r in gallery:
        i, url = r["listing_id"], r["url"]
        if r["generic"] or r["kind"] in NOT_REAL_KINDS:
            drop.add((i, url))
        elif url in shown[i] or not str(url).startswith(("http://", "https://")):
            more.append((i, url, int(r["phash"], 16)))
    if drop:
        rows = {i: [x for x in v if (i, x[0]) not in drop] for i, v in rows.items()}
    have = {(i, u) for i, v in rows.items() for u, _ in v}
    for i, url, h in more:
        if (i, url) not in have:
            rows.setdefault(i, []).append((url, h))
            have.add((i, url))
    return {i: v for i, v in rows.items() if v}


def load_listings(conn) -> list[dict]:
    """The rows the rule reads: `COLUMNS` of every listing, plus `room_only` from the AI sheet when there is one.
    The ads of people LOOKING FOR a dwelling (features/adkind.py) are left out: they are no publication of a flat.
    So are the listings set aside as outside the collection scope (store.out_of_scope_ids): we do not follow them."""
    from ..store import out_of_scope_ids
    from .adkind import wanted_ids
    wanted = wanted_ids(conn) | out_of_scope_ids(conn)
    listings = [dict(r) for r in conn.execute(f"SELECT {COLUMNS} FROM listings") if r["id"] not in wanted]
    try:
        rooms = {r[0] for r in conn.execute(
            "SELECT listing_id FROM enrichments WHERE status='ok' AND json_extract(data, '$.home.room_only') = 1")}
    except Exception:  # noqa: BLE001  no enrichment table, or sheets without that key
        rooms = set()
    for l in listings:
        l["room_only"] = 1 if l["id"] in rooms else None
    return listings


def regroup(conn, raw_config: dict | None, now: str) -> Result:
    """Recompute every group from the stored listings, fingerprints and review decisions, and write what changed
    (`dup_groups`, `listing_dups`, `dup_candidates`, `features.dup_group`). No network.
    The pair evidence (about half a second) is kept in memory: a pass over unchanged listings and fingerprints,
    such as the one that follows a decision in the dashboard, only assembles the groups again (milliseconds)."""
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")              # read and write as one: no other writer in between
    ensure_review_tables(conn)
    listings = load_listings(conn)
    params = Params.from_config(raw_config)
    photo_rows = load_photos(conn, full=params.full_gallery)
    hashes = {i: [h for _, h in rows] for i, rows in photo_rows.items()}
    key = hashlib.blake2b(repr((params, sorted(hashes.items()),
                                [tuple(l.items()) for l in listings])).encode("utf-8", "replace"), digest_size=16).hexdigest()
    if _EVIDENCE["key"] != key:
        _EVIDENCE.update(key=key, evidence=pair_evidence(listings, hashes, params))
    evd: Evidence = _EVIDENCE["evidence"]
    c = evd.corpus
    previous = {r["listing_id"]: r["group_id"] for r in conn.execute("SELECT listing_id, group_id FROM listing_dups")}
    res = assemble(evd, load_decisions(conn, c.listings), previous)
    if "flat_id" not in {r[1] for r in conn.execute("PRAGMA table_info(listing_dups)")}:
        conn.execute("ALTER TABLE listing_dups ADD COLUMN flat_id INTEGER")       # additive (older databases)
    old_groups = {r["group_id"]: dict(r) for r in conn.execute("SELECT * FROM dup_groups")}
    old_rows = {r["listing_id"]: dict(r) for r in conn.execute("SELECT * FROM listing_dups")}
    for g, m in res.members.items():
        o = old_groups.get(g)
        if o is None:
            conn.execute("INSERT INTO dup_groups(group_id, kind, n_members, created_at, updated_at) VALUES (?,?,?,?,?)",
                         (g, res.kinds[g], len(m), now, now))
        elif o["kind"] != res.kinds[g] or o["n_members"] != len(m):
            conn.execute("UPDATE dup_groups SET kind=?, n_members=?, updated_at=? WHERE group_id=?",
                         (res.kinds[g], len(m), now, g))
    for g in set(old_groups) - set(res.members):
        conn.execute("DELETE FROM dup_groups WHERE group_id=?", (g,))
    for i, g in res.groups.items():
        o = old_rows.get(i)
        if g is None:
            if o is not None:
                conn.execute("DELETE FROM listing_dups WHERE listing_id=?", (i,))
            continue
        ev = res.evidence.get(i) or {}
        other = ev.get("b") if ev.get("a") == i else ev.get("a")
        keys = ("a", "b", "basis", "n_photos", "desc_sim", "rent_gap", "note") + (("decision",) if ev.get("decision") else ()) \
            + (("contained",) if ev.get("contained") else ())
        row = (g, other, ev.get("basis"), ev.get("n_photos"), ev.get("desc_sim"),
               json.dumps({k: ev.get(k) for k in keys}) if ev else None, res.flats.get(i))
        if o is None or (o["group_id"], o["matched_id"], o["basis"], o["n_photos"], o["desc_sim"], o["evidence"], o["flat_id"]) != row:
            conn.execute("INSERT OR REPLACE INTO listing_dups(listing_id, group_id, matched_id, basis, n_photos, desc_sim, "
                         "evidence, flat_id, updated_at) VALUES (?,?,?,?,?,?,?,?,?)", (i, *row, now))
    for i in set(old_rows) - set(res.groups):
        conn.execute("DELETE FROM listing_dups WHERE listing_id=?", (i,))
    # pairs to review: only what changed is written, a pair keeps the date it first appeared
    old_cands = {(r["a_id"], r["b_id"]): dict(r) for r in conn.execute("SELECT * FROM dup_candidates")}
    for ev in res.candidates:
        k = (ev["a"], ev["b"])
        a, b = c.listings[k[0]], c.listings[k[1]]
        facts = {**c.facts(a, b), "rent_gap": ev.get("rent_gap"), "note": ev.get("note"), "groups": ev.get("groups"),
                 "photo_pairs": _matching_photos(c, photo_rows, *k) if ev.get("n_photos") else []}
        ev["facts"] = facts
        row = (ev["cls"], ev["rule"], ev["merged"], ev.get("basis"), ev.get("why"), ev.get("n_photos"), ev.get("desc_sim"),
               ev["score"], json.dumps(facts, ensure_ascii=False, sort_keys=True))
        o = old_cands.get(k)
        if o is None:
            conn.execute("INSERT INTO dup_candidates(a_id, b_id, class, rule, merged, basis, veto, n_photos, desc_sim, score, "
                         "evidence, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (*k, *row, now, now))
        elif (o["class"], o["rule"], o["merged"], o["basis"], o["veto"], o["n_photos"], o["desc_sim"], o["score"], o["evidence"]) != row:
            conn.execute("UPDATE dup_candidates SET class=?, rule=?, merged=?, basis=?, veto=?, n_photos=?, desc_sim=?, score=?, "
                         "evidence=?, updated_at=? WHERE a_id=? AND b_id=?", (*row, now, *k))
    gone = set(old_cands) - {(ev["a"], ev["b"]) for ev in res.candidates}
    conn.executemany("DELETE FROM dup_candidates WHERE a_id=? AND b_id=?", sorted(gone))
    labels = res.labels()
    current = {r["listing_id"]: r["dup_group"] for r in conn.execute("SELECT listing_id, dup_group FROM features")}
    conn.executemany("UPDATE features SET dup_group=? WHERE listing_id=?",
                     [(labels.get(i), i) for i, g in current.items() if labels.get(i) != g])
    conn.commit()
    return res


# ---- review report ----------------------------------------------------------------------------
def _line(l: dict) -> str:
    rent = _rent(l)
    src = l["source"] + (f"/{l['origin']}" if l.get("origin") else "")
    return (f"#{l['id']:<5} {src[:26]:<26} {l.get('status') or '':<8} {l.get('surface') or '?':>6} m2  "
            f"{l.get('rooms') or '?'} p  floor {'?' if l.get('floor') is None else l['floor']:<3} "
            f"{'?' if rent is None else format(rent, '.0f'):>5} EUR  ref {l.get('reference') or '-'}")


def _ev(ev: dict | None) -> str:
    if not ev:
        return "-"
    sim = "n/a" if ev.get("desc_sim") is None else format(ev["desc_sim"], ".2f")
    gap = "?" if ev.get("rent_gap") is None else format(ev["rent_gap"], ".0f")
    return (f"{ev['basis'] or 'none'} with #{ev['a']}/#{ev['b']}: {ev['n_photos']} photos in common, "
            f"description {sim}, rent gap {gap} EUR" + (f" [{ev['why']}]" if ev.get("why") else "")
            + (f" [{ev['note']}]" if ev.get("note") else ""))


def confidence(ev: dict) -> float:
    """How much evidence a pair has, for the review order only (the rule itself is in `Corpus.compare`)."""
    base = {"decision": 200.0, "origin": 100.0, "reference": 20.0, "picture": 15.0}.get(ev["basis"], 0.0)
    return base + 5.0 * ev["n_photos"] + 10.0 * (ev["desc_sim"] or 0.0) - (25.0 if ev.get("note") else 0.0)


def doubt(res: Result, g: int) -> float:
    """Sort key of a group: its least sure tie (smallest = most doubtful)."""
    return min((confidence(res.evidence[i]) for i in res.members[g] if i in res.evidence), default=0.0)


def report(listings: list[dict], res: Result, limit_weak: int = 40) -> str:
    by = {l["id"]: l for l in listings}
    out = [f"{len(res.members)} groups, {sum(len(m) for m in res.members.values())} listings in a group, "
           f"{sum(len(m) - 1 for m in res.members.values())} cards saved; most doubtful first"]
    for g in sorted(res.members, key=lambda g: (doubt(res, g), g)):
        rents = [r for r in (_rent(by[i]) for i in res.members[g]) if r is not None]
        spread = f"rents {min(rents):.0f}..{max(rents):.0f} EUR" if rents else "rents unknown"
        out.append(f"\ngroup dup-{g} ({res.kinds[g]}, {len(res.members[g])} publications, {spread})")
        for i in res.members[g]:
            out.append(f"  {_line(by[i])}\n        {_ev(res.evidence.get(i))}")
    if res.twins:
        out.append(f"\n{len(res.twins)} pairs left apart as two dwellings (twin lots: same pictures or text, other floor / lot)")
        for ev in sorted(res.twins, key=strength):
            out.append(f"  {_line(by[ev['a']])}\n  {_line(by[ev['b']])}\n        {_ev(ev)}")
    if res.refused:
        out.append(f"\n{len(res.refused)} confirmed pairs not merged (a member of one side cannot be the flat of the other side)")
        for ev in sorted(res.refused, key=strength):
            out.append(f"  {_line(by[ev['a']])}\n  {_line(by[ev['b']])}\n        {_ev(ev)}")
    if res.weak:
        out.append(f"\n{len(res.weak)} near misses (some evidence, under the thresholds); first {limit_weak}")
        for ev in sorted(res.weak, key=lambda e: (-e["n_photos"], -(e["desc_sim"] or 0)))[:limit_weak]:
            out.append(f"  {_line(by[ev['a']])}\n  {_line(by[ev['b']])}\n        {_ev(ev)}")
    return "\n".join(out)
