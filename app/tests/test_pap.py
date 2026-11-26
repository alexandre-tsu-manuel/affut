"""pap.fr as a third capture source (appart/capture_parsers.py "PAP", appart/captures.py). The first tests exercise
the GENERIC first parser (written before any real pap.fr capture existed: pages invented from generic web material,
JSON-LD, og:* meta tags, text lines; the tests of the real search cards and of the real ad page — validated
2026-11-17 — are further down). What is real there: the ad number and reference shapes relayed by Jinka
(`origin` "pap-459-3", `origin_id` "996100441", reference "G61/0441"), the picture host and the search address.
Everything is local: temp databases, temp capture files, no network."""
import json
import sqlite3

import pytest

from appart import capture_parsers as cp
from appart import captures, photosrc
from appart.features import dedup
from appart.features.dedup import Params
from appart.readlayer import export, export_slim, get_listing, load_listings, source_status
from appart.store import apply_removals, upsert_listing
import capture_fixtures as F
import capture_fixtures as FX
from test_captures import put, row
from test_walks import DASH, cid_at, dash

PAP = "https://www.pap.fr"
SEARCH = PAP + "/annonce/location-appartement-maison-rhone-69-g101g102g103-a-partir-du-2-pieces-jusqu-a-1500-euros"
IMG = "https://cdn.pap.fr/photos/pap/aa/bb/{}/a-p1.jpg"
KEY = "0123456789abcdef0123456789abcde{}"
TEXT = "Bel appartement traversant de trois pièces, séjour lumineux, cuisine séparée, deux chambres, cave. " * 2


def ad_url(n: int, slug="appartement-trappes-78190") -> str:
    return f"{PAP}/annonces/{slug}-r{n}"


def ld(price="1300", **over):
    d = {"@context": "https://schema.org", "@type": "Apartment", "name": "Location appartement 3 pièces 64 m²",
         "description": TEXT, "floorSize": {"@type": "QuantitativeValue", "value": 64, "unitCode": "MTK"},
         "numberOfRooms": 3, "numberOfBedrooms": 2,
         "address": {"@type": "PostalAddress", "addressLocality": "Trappes", "postalCode": "78190"},
         "geo": {"@type": "GeoCoordinates", "latitude": 48.7751, "longitude": 1.9992},
         "image": [IMG.format(KEY.format(1)), IMG.format(KEY.format(2))],
         "offers": {"@type": "Offer", "price": price, "priceCurrency": "EUR"}}
    d.update(over)
    return d


def ad_doc(n=451000001, when="2026-11-16T10:00:00Z", blocks=None, cid=None, **cap):
    url = ad_url(n)
    base = {"v": 1, "url": url, "site": "pap", "page_type": "ad", "meta": {}, "html": "", "text": "", "images": [],
            "title": "Location appartement 3 pièces 64 m² Trappes (78190) - 1.300 € - PAP",
            "json": [{"kind": "ld_json", "text": json.dumps(b, ensure_ascii=False)} for b in (blocks or [])]}
    base.update(cap)
    return {"id": cid or cid_at(when), "received_at": when, "site": "pap", "page_type": "ad", "url": url,
            "external_id": f"r{n}", "capture": base}


def card(n, price="1.300 €", city="Trappes (78190)", facts=("3 pièces", "2 chambres", "64 m²"), ident=None):
    return {"id": ident or f"r{n}", "href": ad_url(n) + "?utm_source=x", "text": "\n".join((price, city) + tuple(facts)),
            "images": [IMG.format(KEY.format(n % 10))]}


def search_doc(ns, when, url=SEARCH, cid=None, **cap):
    base = {"v": 1, "url": url, "site": "pap", "page_type": "search", "meta": {}, "json": [], "html": "", "text": "",
            "cards": [card(n) for n in ns]}
    base.update(cap)
    return {"id": cid or cid_at(when), "received_at": when, "site": "pap", "page_type": "search", "url": url,
            "external_id": None, "capture": base}


def scroll_walk(cfg, wid, ns, when, complete=True, why=None, mode="scroll", ids=None, url=SEARCH):
    """A scroll-walk summary as the dashboard stores it: ONE page view, its last cumulative capture (which
    supersedes the earlier ones of that view), the cumulative ad ids. The `mode` column is added when asked."""
    first = search_doc(ns[:1], when, url)
    last = search_doc(ns, when[:17] + "20Z", url)
    last["capture"].update(seq=2, supersedes=first["id"])
    put(cfg, first), put(cfg, last)
    db = sqlite3.connect(cfg.raw["captures"]["dashboard_db"])
    db.executescript(DASH)
    have = {r[1] for r in db.execute("PRAGMA table_info(captures)")}
    if "superseded_by" not in have:
        db.execute("ALTER TABLE captures ADD COLUMN superseded_by TEXT")
    db.execute("UPDATE captures SET superseded_by=? WHERE id=?", (last["id"], first["id"]))
    cols = ("id, site, signature, url, started_at, ended_at, received_at, first_page, n_pages, n_ads, site_total, ended_by, "
            "complete, why, first_capture_at, last_capture_at, pages")
    pages = [{"page": 1, "capture_id": last["id"], "ads": ids or [f"r{n}" for n in ns]}]
    vals = [wid, "pap", captures.search_signature(url), url, when, when, when[:17] + "30Z", 1, 1, len(ns), None,
            "end" if complete else "stopped", int(complete), why, when, when[:17] + "20Z", json.dumps(pages)]
    if mode is not None:
        if "mode" not in {r[1] for r in db.execute("PRAGMA table_info(capture_walks)")}:
            db.execute("ALTER TABLE capture_walks ADD COLUMN mode TEXT")
        cols, vals = cols + ", mode", vals + [mode]
    db.execute(f"INSERT INTO capture_walks({cols}) VALUES ({','.join('?' * len(vals))})", vals)
    db.commit()
    db.close()


def state(conn, n):
    l = row(conn, "pap", f"r{n}")
    return l and (l["status"], l["missing_since"], l["removed_at"], l["removal_evidence"])


A, B, C = 451000001, 451000002, 451000003


# ---- parser -----------------------------------------------------------------------------------------------------
def test_ad_page_from_json_ld_states_only_what_the_page_says():
    doc = ad_doc(blocks=[{"@type": "BreadcrumbList", "name": "Fil d'Ariane"}, ld()],
                 meta={"og:image": IMG.format(KEY.format(1)), "og:url": ad_url(A) + "?x=1"},
                 text="Location appartement 3 pièces 64 m²\n1.300 € charges comprises\ndont charges 120 €\n"
                      "Réf. : G61/0441\nDPE : D\nGES : B")
    (d,) = cp.parse(doc)
    r = d.record
    assert (d.site, d.external_id, d.kind) == ("pap", "r451000001", "ad") and "ld_json" in d.basis
    assert r["url"] == ad_url(A) and (r["rent_cc"], r["rent_hc"], r["charges"], r["charges_known"]) == (1300.0, 1180.0, 120.0, True)
    assert (r["surface"], r["rooms"], r["bedrooms"], r["city"], r["postal_code"]) == (64.0, 3, 2, "Trappes", "78190")
    assert (r["reference"], r["dpe"], r["ges"], r["property_type"]) == ("G61/0441", "D", "B", "flat")
    assert r["description"] == TEXT.strip() and r["photos"] == [IMG.format(KEY.format(1)), IMG.format(KEY.format(2))]
    assert d.extra["price_basis"] == "cc" and d.extra["parser"] == "pap-unvalidated" and d.extra["advertiser_type"] == "private"
    # a point in the page's data is never an exact position: no precision is claimed
    assert (r["lat"], r["lon"]) == (48.7751, 1.9992) and "geo_precision_m" not in r and d.extra["geo_basis"] == "ld_json/unknown-precision"
    for absent in ("floor", "furnished", "elevator", "parking", "agency_name", "published_at"):
        assert absent not in r                                           # unknown stays unknown


def test_price_basis_is_assumed_and_flagged_when_the_page_does_not_say():
    (d,) = cp.parse(ad_doc(meta={"og:description": "Appartement lumineux proche de la gare, à voir."}))    # title only
    assert d.record["rent_cc"] == 1300.0 and "rent_hc" not in d.record and d.extra["price_basis"] == "assumed_cc"
    assert d.basis == "title" and d.extra["price_from"] == "title" and d.extra["description_is_truncated"] is True
    assert (d.record["city"], d.record["postal_code"], d.record["surface"], d.record["rooms"]) == ("Trappes", "78190", 64.0, 3)
    assert "lat" not in d.record and "geo_precision_m" not in d.record       # a city name gives no position here
    # a charges amount without a stated basis is not turned into a split
    (d,) = cp.parse(ad_doc(blocks=[ld()], text="1.300 €\ndont charges 120 €"))
    assert d.extra["price_basis"] == "assumed_cc" and "charges" not in d.record and "rent_hc" not in d.record
    # stated without charges: no rent with charges is invented
    (d,) = cp.parse(ad_doc(title="PAP", html="<h1>Location maison 4 pièces 75 m² Cormeilles-en-Parisis (95240) 1.700 €</h1>",
                           text="3 chambres\n1.700 € hors charges"))
    assert d.record["rent_hc"] == 1700.0 and "rent_cc" not in d.record and d.extra["price_basis"] == "hc"
    assert (d.record["city"], d.record["property_type"], d.record["bedrooms"]) == ("Cormeilles-en-Parisis", "house", 3)
    (d,) = cp.parse(ad_doc(blocks=[ld()], text="Loyer\n1.300 € hors charges\nplus charges 100 €"))
    assert (d.record["rent_hc"], d.record["rent_cc"], d.record["charges"]) == (1300.0, 1400.0, 100.0)


@pytest.mark.parametrize("doc, said", [
    (ad_doc(title="Annonces immobilières entre particuliers"), "minimum not found (rent)"),
    (ad_doc(title="PAP", text="1.300 €"), "surface or title"),
    (ad_doc(title="Just a moment...", text="1.300 €"), "challenge or block page"),
    (ad_doc(title="PAP", text="Cette annonce n'est plus disponible."), "the ad seems gone"),
    (ad_doc(meta={"og:url": ad_url(451000009)}), "another ad (r451000009)"),
    ({**ad_doc(), "url": SEARCH}, "ad id r<digits>"),
])
def test_ad_page_without_the_minimum_is_refused_loudly(doc, said):
    with pytest.raises(cp.ParseProblem) as e:
        cp.parse(doc)
    assert said in str(e.value) and "pap" in str(e.value)


def test_ids_and_search_cards():
    assert cp.pap_id_from_url(ad_url(A) + "?utm_source=x#top") == ("r451000001", ad_url(A))
    assert cp.pap_id_from_url("/annonces/maison-osny-95520-r996100441") == ("r996100441", PAP + "/annonces/maison-osny-95520-r996100441")
    for other in (SEARCH, PAP + "/annonces/r12", "https://www.pap.fr.evil.invalid/annonces/x-r451000001", PAP + "/utilisateur/alertes"):
        assert cp.pap_id_from_url(other) == (None, None), other
    ds = cp.parse(search_doc([A, B], "2026-11-16T09:00:00Z"))
    assert [(d.external_id, d.kind, d.shown, d.extra["price_basis"]) for d in ds] == [
        ("r451000001", "search", True, "assumed_cc"), ("r451000002", "search", True, "assumed_cc")]
    r = ds[0].record
    assert (r["rent_cc"], r["surface"], r["rooms"], r["bedrooms"], r["city"], r["postal_code"]) == (1300.0, 64.0, 3, 2, "Trappes", "78190")
    assert r["url"] == ad_url(A) and ds[0].extra["photos_partial"] is True and "lat" not in r
    # without the compact list: the links of the HTML, each with the element that holds no other ad
    html = ('<main><div><a href="/annonces/maison-osny-95520-r996100441"><img src="' + IMG.format(KEY.format(1)) + '"></a>'
            '<a href="/annonces/maison-osny-95520-r996100441"><span>1.018 €</span> <span>Osny (95520)</span></a>'
            '<ul><li>3 pièces</li><li>67 m²</li></ul></div><div><a href="/annonces/x-r466100744">1.250 €</a><p>Cergy (95000)</p></div></main>')
    a, b = cp.parse(search_doc([], "2026-11-16T09:00:00Z", cards=None, html=html))
    assert (a.external_id, a.record["rent_cc"], a.record["surface"], a.record["city"]) == ("r996100441", 1018.0, 67.0, "Osny")
    assert (b.external_id, b.record["rent_cc"], b.record["city"]) == ("r466100744", 1250.0, "Cergy") and "surface" not in b.record
    with pytest.raises(cp.ParseProblem) as e:
        cp.parse(search_doc([], "2026-11-16T09:00:00Z"))
    assert "pap search page" in str(e.value)


# ---- ingestion: listing, loud failure, ad kind ------------------------------------------------------------------
def test_capture_becomes_a_pap_listing_and_a_failure_is_a_problem_of_status(conn, cfg, capsys, monkeypatch):
    put(cfg, search_doc([A], "2026-11-16T09:00:00Z"))
    put(cfg, ad_doc(A, "2026-11-16T10:00:00Z", blocks=[ld()], text="1.300 € charges comprises"))
    put(cfg, ad_doc(B, "2026-11-16T10:05:00Z", cid="20261116T100500Z-badbad00", title="Annonces immobilières"))   # no rent
    r = captures.run(conn, cfg)
    assert r["sites"]["pap"]["n_new"] == 1 and r["sites"]["pap"]["errors"] == 1 and len(r["errors"]) == 1
    l = row(conn, "pap", "r451000001")
    assert (l["status"], l["rent_cc"], l["surface"], l["city"], l["insee"]) == ("active", 1300.0, 64.0, "Trappes", "78621")
    assert l["detail_fetched_at"] and l["geo_precision_m"] is None and l["first_seen_at"] == "2026-11-16T09:00:00Z"
    assert json.loads(l["raw_json"])["capture"]["extra"]["price_basis"] == "cc"
    assert row(conn, "pap", "r451000002") is None                                   # nothing guessed from the bad page
    log = dict(conn.execute("SELECT capture_id, error FROM capture_log").fetchall())
    assert "minimum not found (rent)" in log["20261116T100500Z-badbad00"] and sum(e is not None for e in log.values()) == 1
    assert captures.run(conn, cfg)["captures"] == 0                                  # not retried until the parser changes

    from appart import cli
    monkeypatch.setattr(cli, "load_config", lambda *a, **k: cfg)
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "PROBLEM    20261116T100500Z-badbad00 pap ad: pap ad page r451000002: " in out
    # read layer and slim export keep working with the new source
    ls = {x["source_id"]: x for x in load_listings(cfg.db_path, cfg=cfg)}
    assert ls["r451000001"]["source"] == "pap" and ls["r451000001"]["photos_origin"] == "remote"
    assert any(x["source"] == "pap" for x in export_slim(cfg.db_path)["listings"])


def test_ad_kind_applies_to_pap_listings(conn, cfg):
    wanted = ld(name="Recherche appartement 3 pièces à louer", description="Couple sérieux recherche un appartement de 3 pièces à louer, "
                "budget 1300 euros maximum, garanties solides. Nous étudions toute proposition dans le secteur.")
    put(cfg, ad_doc(A, "2026-11-16T10:00:00Z", blocks=[wanted], title="Recherche appartement 3 pièces à louer - 1.300 €"))
    put(cfg, ad_doc(B, "2026-11-16T10:01:00Z", blocks=[ld()]))
    captures.run(conn, cfg)
    kinds = dict(conn.execute("SELECT l.source_id, k.kind FROM ad_kinds k JOIN listings l ON l.id=k.listing_id").fetchall())
    assert kinds == {"r451000001": "wanted", "r451000002": "offer"}
    assert [x["source_id"] for x in load_listings(cfg.db_path, cfg=cfg)] == ["r451000002"]


# ---- pictures: never fetched by the server ----------------------------------------------------------------------
def test_pap_pictures_are_never_requested_by_the_server():
    for url in (IMG.format(KEY.format(1)), "https://www.pap.fr/x.jpg", "https://cdn.pap.fr/photos/pap/3f/41/x/3-p1.jpg",
                "http://CDN.PAP.FR./a.jpg", "https://img.pap.fr/a.jpg", "https://pap.fr/a.jpg"):
        assert photosrc.blocked(url), url
    assert not photosrc.blocked("https://pap.fr.example.org/x.jpg") and not photosrc.blocked("https://notpap.fr/x.jpg")
    assert "pap" in photosrc.CAPTURE_SOURCES and not photosrc.may_download("pap", "https://img.example/ok.jpg")
    assert not photosrc.may_download("jinka", IMG.format(KEY.format(1)))            # a Jinka row quoting PAP's picture
    assert "pap" not in photosrc.GUARDED_SOURCES        # no own-picture guard yet: the ad's picture list is unvalidated


# ---- lifecycle: same rules as leboncoin / seloger ---------------------------------------------------------------
SIGNATURES = [
    (SEARCH, "pap /annonce/location-appartement-maison-rhone-69-g101g102g103-a-partir-du-2-pieces-jusqu-a-1500-euros?"),
    (SEARCH + "/?utm_source=utilisateur&utm_medium=email&at_x=1&gclid=z#top",
     "pap /annonce/location-appartement-maison-rhone-69-g101g102g103-a-partir-du-2-pieces-jusqu-a-1500-euros?"),
    (SEARCH.replace("/annonce/", "/Annonce/") + "?a=63604703&utm_campaign=alerte-creation",
     "pap /annonce/location-appartement-maison-rhone-69-g101g102g103-a-partir-du-2-pieces-jusqu-a-1500-euros?"),
    # pap: the search is its path; every query parameter is dropped (the e-mails' `a=<alert id>` included)
    (PAP + "/annonce/locations-trappes-78-g43301?page=2&m=x&b=2,1", "pap /annonce/locations-trappes-78-g43301?"),
    # real addresses (2026-11-17). As the list is scrolled pap.fr rewrites the address: `-<N>` for the result page N,
    # then `/proximite/<slug>-<N>` for the nearby results — one search, one signature (= the extension's rule)
    (PAP + "/annonce/" + F.PAP_REAL_SLUG, "pap /annonce/" + F.PAP_REAL_SLUG + "?"),
    (PAP + "/annonce/" + F.PAP_REAL_SLUG + "-2", "pap /annonce/" + F.PAP_REAL_SLUG + "?"),
    (PAP + "/proximite/" + F.PAP_REAL_SLUG + "-7", "pap /annonce/" + F.PAP_REAL_SLUG + "?"),
    (PAP + "/Proximite/" + F.PAP_REAL_SLUG.upper() + "-123/?a=1#x", "pap /annonce/" + F.PAP_REAL_SLUG + "?"),
    (PAP + "/proximite/locations-trappes-78-g43301", "pap /annonce/locations-trappes-78-g43301?"),
    # accepted loss: a slug whose own last token is 1 to 3 digits (4 digits or more are kept)
    (PAP + "/annonce/locations-rhone-69", "pap /annonce/locations-rhone?"),
    (PAP + "/annonce/locations-jusqu-a-2000", "pap /annonce/locations-jusqu-a-2000?"),
]


@pytest.mark.parametrize("url, sig", SIGNATURES)
def test_search_signature_of_pap(url, sig):
    assert captures.search_signature(url) == sig


def test_search_signature_refuses_pap_ad_and_other_pages():
    for url in (ad_url(A), ad_url(A) + "/", PAP + "/annonces/r451000001", PAP + "/", PAP + "/utilisateur/alertes?email=x",
                "http://www.pap.fr/annonce/locations-trappes-78-g43301", "https://www.pap.fr.evil.invalid/annonce/locations-x",
                PAP + "/annonce/a/b", PAP + "/annonces/locations-trappes-78-g43301", PAP + "/proximite/appartement-poissy-78300-r995900145",
                PAP + "/annonce/locations_x", PAP + "/proximite/", PAP + "/annonce/"):
        assert captures.search_signature(url) is None, url


def test_complete_scroll_walk_marks_missing_then_the_same_two_walk_rule_removes(conn, cfg):
    put(cfg, search_doc([A, B, C], "2026-11-16T09:00:00Z"))
    captures.run(conn, cfg)
    assert conn.execute("SELECT COUNT(*) FROM listing_searches WHERE site='pap'").fetchone()[0] == 3
    scroll_walk(cfg, "walk-s1", [A, B], "2026-11-17T09:00:00Z")
    r = captures.run(conn, cfg)
    (w,) = r["absences"]["walks"]
    assert (w["outcome"], w["mode"], w["n_ads"], w["n_known"], w["n_missing"], w["n_removed"]) == ("applied", "scroll", 2, 3, 1, 0)
    assert r["captures"] == 1                                    # the superseded first capture of the view is not read
    assert state(conn, C) == ("missing", "2026-11-17T09:00:00Z", None, None)
    assert state(conn, A) == state(conn, B) == ("active", None, None, None)
    assert conn.execute("SELECT mode FROM walk_log WHERE walk_id='walk-s1'").fetchone()[0] == "scroll"
    # no shortcut: a second walk less than 12 hours later removes nothing; one 12 hours later does (inferred)
    scroll_walk(cfg, "walk-s2", [A, B], "2026-11-17T12:00:00Z")
    captures.run(conn, cfg)
    assert state(conn, C)[0] == "missing"
    scroll_walk(cfg, "walk-s3", [A, B], "2026-11-17T22:00:00Z")
    captures.run(conn, cfg)
    assert state(conn, C) == ("removed", "2026-11-17T09:00:00Z", "2026-11-17T09:00:00Z", "absent_2_walks")
    # displayed again by a later page: back online
    put(cfg, search_doc([C], "2026-11-18T08:00:00Z"))
    captures.run(conn, cfg)
    assert state(conn, C)[0] == "active"


def test_interrupted_scroll_walk_and_unknown_mode_change_nothing(conn, cfg):
    put(cfg, search_doc([A, B, C], "2026-11-16T09:00:00Z"))
    captures.run(conn, cfg)
    scroll_walk(cfg, "walk-s1", [A], "2026-11-17T09:00:00Z", complete=False, why="stopped:user")
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert (w["outcome"], w["note"], w["n_missing"]) == ("incomplete", "stopped:user", 0)
    scroll_walk(cfg, "walk-x1", [A], "2026-11-17T10:00:00Z", mode="teleport")
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert w["outcome"] == "incomplete" and "unknown walk mode" in w["note"]
    assert all(state(conn, i) == ("active", None, None, None) for i in (A, B, C))


def test_walk_without_the_mode_column_and_ids_without_their_r_are_read_the_same(conn, cfg):
    put(cfg, search_doc([A, B, C], "2026-11-16T09:00:00Z"))
    captures.run(conn, cfg)
    # an older dashboard database (no `mode` column); the walk names the ads by their digits alone
    scroll_walk(cfg, "walk-s1", [A, B], "2026-11-17T09:00:00Z", mode=None, ids=[str(A), str(B)])
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert (w["outcome"], w["mode"], w["n_missing"]) == ("applied", "param", 1)
    assert state(conn, C)[0] == "missing" and state(conn, A)[0] == state(conn, B)[0] == "active"


def test_gone_event_and_no_removal_without_evidence(conn, cfg):
    put(cfg, search_doc([A, B], "2026-11-16T09:00:00Z"))
    captures.run(conn, cfg)
    # a run of the source proves nothing by itself (db.MAIL_SOURCES), exactly like leboncoin / seloger
    rid = conn.execute("INSERT INTO runs(source, started_at, status, search_complete) VALUES ('pap', '2026-11-18T08:00:00Z', 'ok', 1)").lastrowid
    assert apply_removals(conn, rid, "2026-11-18T08:00:00Z") == {"missing": 0, "removed": 0, "checks": 0}
    assert state(conn, A) == ("active", None, None, None)
    for n, ident, when in ((A, f"r{A}", "2026-11-17T09:00:00Z"), (B, str(B), "2026-11-17T09:05:00Z")):
        dash(cfg, "INSERT INTO capture_gone(site, external_id, path, state, evidence, status, at, received_at, by) VALUES (?,?,?,?,?,?,?,?,?)",
             ("pap", ident, f"/annonces/x-r{n}", "gone", "http-404", 404, when, when, "autopilot"))
    r = captures.run(conn, cfg)
    assert [g["outcome"] for g in r["absences"]["gone"]] == ["removed", "removed"]
    assert state(conn, A) == ("removed", "2026-11-17T09:00:00Z", "2026-11-17T09:00:00Z", "detail_404") and state(conn, B)[0] == "removed"


# ---- duplicates: the PAP ads relayed by Jinka -------------------------------------------------------------------
def L(i, source, **kw):
    base = {"id": i, "source": source, "source_id": f"s{i}", "origin": None, "origin_id": None, "postal_code": "95520",
            "insee": "95476", "surface": 67.0, "rooms": 3, "floor": None, "rent_cc": 1018.0, "rent_hc": None, "charges": None,
            "reference": None, "agency_name": None, "description": None, "photos": [], "lat": None, "lon": None,
            "geo_precision_m": None, "status": "active"}
    base.update(kw)
    return base


def test_jinka_relayed_pap_ad_pairs_with_the_pap_listing():
    rows = [L(1, "jinka", origin="pap-459-3", origin_id="996100441", reference="G61/0441", agency_name="pap.fr"),
            L(2, "pap", source_id="r996100441", surface=66.0, rent_cc=1030.0),             # pointer, whatever the facts
            L(3, "jinka", origin="pap-456-4", origin_id="191211753", reference="912/B753", surface=78.0, rooms=4, insee="92036"),
            L(4, "pap", source_id="r999999999", reference="912/B753", surface=78.0, rooms=4, insee="92036"),   # same reference
            L(5, "pap", source_id="r466100442", surface=67.0),                             # another ad: not tied to 1
            L(6, "jinka", origin="pap-459-3", origin_id="R466100442x")]                    # not a number: no guess
    res = dedup.compute(rows, None, Params())
    assert res.groups[1] == res.groups[2] and res.groups[3] == res.groups[4] and res.groups[1] != res.groups[3]
    assert res.evidence[2]["basis"] == "origin" and res.evidence[4]["basis"] == "reference"
    assert res.groups[5] != res.groups[1] or res.groups[5] is None
    assert dedup.origin_key(rows[0]) == ("pap", "r996100441") and dedup.origin_key(rows[5]) == ("pap", "r466100442x")
    assert dedup.origin_key(L(9, "jinka", origin="bienici", origin_id="hektor-1")) == ("bienici", "hektor-1")
    assert dedup.origin_key(L(9, "jinka")) is None


def test_pap_capture_joins_the_jinka_row_in_the_database_and_the_read_layer(conn, cfg):
    rid = conn.execute("INSERT INTO runs(source, started_at) VALUES ('jinka', '2026-11-12T11:00:00Z')").lastrowid
    jid, _ = upsert_listing(conn, rid, "2026-11-12T11:00:00Z", "jinka", "109440478", {
        "url": "https://www.jinka.fr/ad/00000000-0000-4000-8000-000000000001", "title": "Appartement 3 pièces 64 m² Trappes",
        "rent_cc": 1300.0, "surface": 64.0, "rooms": 3, "city": "Trappes", "postal_code": "78190", "insee": "78621",
        "origin": "pap-459-3", "origin_id": str(A), "reference": "G61/0441", "agency_name": "pap.fr",
        "description": TEXT[:90], "photos": [IMG.format(KEY.format(1))]}, {"search": {"source": "pap-459-3"}})
    conn.commit()
    put(cfg, ad_doc(A, "2026-11-16T10:00:00Z", blocks=[ld()], text="Réf. : G61/0441"))
    captures.run(conn, cfg)
    pid = row(conn, "pap", f"r{A}")["id"]
    res = dedup.regroup(conn, cfg.raw.get("dedup"), "2026-11-16T10:10:00Z")
    conn.commit()
    assert res.groups[jid] == res.groups[pid] is not None
    groups = dict(conn.execute("SELECT listing_id, group_id FROM listing_dups").fetchall())
    assert groups[jid] == groups[pid]
    ev = conn.execute("SELECT basis FROM listing_dups WHERE listing_id IN (?,?) AND basis IS NOT NULL", (jid, pid)).fetchall()
    assert ("origin",) in [tuple(e) for e in ev]
    ls = {x["id"]: x for x in load_listings(cfg.db_path, cfg=cfg)}
    assert ls[pid]["dup_group"] is not None and ls[pid]["source"] == "pap"


def test_capture_completes_the_pap_listing_an_alert_email_created(conn, cfg):
    """Same id on both channels: `r<digits>` in the e-mail link (mail.SITES) and in the page address."""
    import email
    import email.policy
    from appart import mail
    from conftest import FIXTURES
    msg = email.message_from_bytes((FIXTURES / "mail" / "pap_alert_text.eml").read_bytes(), policy=email.policy.default)
    (d,) = mail.parse("pap_alert", msg)
    rid = conn.execute("INSERT INTO runs(source, started_at) VALUES ('pap', '2026-11-12T09:10:00Z')").lastrowid
    lid, _ = upsert_listing(conn, rid, "2026-11-12T09:10:00Z", "pap", d.external_id, d.record(), {"mail": {"mail_ids": [1], "draft": {}}})
    conn.commit()
    put(cfg, ad_doc(A, "2026-11-16T10:00:00Z", blocks=[ld()]))
    r = captures.run(conn, cfg)
    l = row(conn, "pap", f"r{A}")
    assert r["sites"]["pap"]["n_changed"] == 1 and l["id"] == lid and conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == 1
    assert (l["first_seen_at"], l["surface"], l["description"]) == ("2026-11-12T09:10:00Z", 64.0, TEXT.strip()) and l["detail_fetched_at"]


# ---- the first REAL search capture (2026-11-17): reduced, anonymised copy in capture_fixtures -------------------
def test_real_search_capture_cards():
    assert cp.PAP_SEARCH_VALIDATED is True and cp.PAP_AD_VALIDATED is True and cp.PAP_VALIDATED is True
    ds = {d.external_id: d for d in cp.parse(F.pap_real_search_doc())}
    assert list(ds) == ["r460000101", "r460000102", "r190000103", "r460000104"]      # the workshop / partner cards are no ads
    a, b, c, d = ds.values()
    r = a.record
    assert (r["rent_cc"], r["city"], r["postal_code"], r["rooms"], r["bedrooms"], r["surface"], r["dpe"], r["property_type"]) == (
        1850.0, "Poissy", "78300", 4, 3, 90.0, "B", "flat")
    assert r["title"] == "Appartement 4 pièces 90 m²" and r["url"] == PAP + "/annonces/appartement-poissy-78300-r460000101"
    assert r["description"].startswith("Duplex récent de 90 m²") and r["description"].endswith("livré en 2020,...")
    assert a.extra["description_is_truncated"] is True and a.extra["price_basis"] == "assumed_cc" and a.extra["parser"] == "pap-search"
    # the gallery in its own order (the carousel's clones come first in the DOM), each picture once
    assert r["photos"] == [F.pap_real_img(460000101, i) for i in range(3)] and r["thumbnail_url"] == r["photos"][0]
    assert "featured" not in a.extra                 # also shown "À la une" further down: it is in the list itself
    # a commune WITHOUT its postal code, a badge line before the price, facts never taken from the excerpt
    assert (b.record["city"], b.record.get("postal_code"), b.record["rent_cc"], b.record["bedrooms"], b.record["dpe"]) == (
        "La Celle-Saint-Cloud", None, 1810.0, 2, "D")
    assert b.extra["virtual_tour"] is True
    assert (c.record["city"], c.record["rooms"], c.record["bedrooms"], c.record["surface"]) == ("Poissy", 3, 2, 80.0)
    assert "dpe" not in c.record and "postal_code" not in c.record       # no DPE mark on that card
    assert d.extra["featured"] is True and d.record["postal_code"] == "95100"
    assert all(x.extra["proximity"] is False and x.extra["proximity_basis"] == "url" and x.extra["batch_page"] == 1 for x in ds.values())


@pytest.mark.parametrize("kw", [{"html": ""}, {"cards": None}])
def test_real_search_capture_from_the_compact_list_alone_and_from_the_html_alone(kw):
    ds = cp.parse(F.pap_real_search_doc(**kw))
    assert [(d.external_id, d.record["rent_cc"], d.record["city"], d.record["rooms"], d.record["bedrooms"], d.record["surface"]) for d in ds] == [
        ("r460000101", 1850.0, "Poissy", 4, 3, 90.0), ("r460000102", 1810.0, "La Celle-Saint-Cloud", 4, 2, 88.0),
        ("r190000103", 1810.0, "Poissy", 3, 2, 80.0), ("r460000104", 1200.0, "Argenteuil", 3, 2, 77.0)]
    assert all(d.extra["description_is_truncated"] and d.record["description"].endswith("...") for d in ds)
    assert [d.extra.get("featured") for d in ds] == [None, None, None, True]
    assert ("dpe" in ds[0].record) == ("cards" in kw)             # the DPE letter is only in the HTML


def test_real_search_capture_is_stored(conn, cfg):
    put(cfg, F.pap_real_search_doc())
    r = captures.run(conn, cfg)
    assert r["errors"] == [] and r["sites"]["pap"]["drafts"] == 4
    l = row(conn, "pap", "r460000102")
    assert (l["rent_cc"], l["surface"], l["rooms"], l["bedrooms"], l["dpe"], l["status"]) == (1810.0, 88.0, 4, 2, "D", "active")
    assert "Celle" in l["city"] and l["description"].endswith("bel...")
    # the "À la une" card is stored and online, but the search is not said to list it
    sigs = {x[0] for x in conn.execute("SELECT l.source_id FROM listing_searches s JOIN listings l ON l.id=s.listing_id")}
    assert sigs == {"r460000101", "r460000102", "r190000103"} and row(conn, "pap", "r460000104")["status"] == "active"


# ---- proximity: the nearby results pap.fr adds under /proximite/ -------------------------------------------------
SLUG = F.PAP_REAL_SLUG
PROX_BATCH = '{"piano":{"page":"annonces\\/location\\/liste-proximite\\/69\\/rhone-69","annonces_total":64,"annonces_page":10},"page":%d}'


def prox(doc):
    return {d.external_id: (d.extra.get("proximity", "absent"), d.extra.get("proximity_basis")) for d in cp.parse(doc)}


def test_proximity_of_a_card():
    a, b, c, d = (f"r{x[0]}" for x in F.PAP_REAL_ADS)
    ads = F.PAP_REAL_ADS
    # extension 0.5.1: `seen_at` = the pathname shown when the card appeared
    more = {ads[0][0]: {"seen_at": f"/annonce/{SLUG}"}, ads[1][0]: {"seen_at": f"/annonce/{SLUG}-3"},
            ads[2][0]: {"seen_at": f"/proximite/{SLUG}-7"}}
    got = prox(F.pap_real_search_doc(html="", card_more=more, shown_url=f"{PAP}/proximite/{SLUG}-7"))
    assert got == {a: (False, "seen_at"), b: (False, "seen_at"), c: (True, "seen_at"), d: (None, "url")}
    # extension 0.5.0 after the rewrite: every card of the page, exact and nearby mixed, nothing per card
    assert set(prox(F.pap_real_search_doc(html="", url=f"{PAP}/proximite/{SLUG}-7")).values()) == {(None, "url")}
    assert set(prox(F.pap_real_search_doc(html="", url=f"{PAP}/annonce/{SLUG}-4")).values()) == {(False, "url")}
    # the batch a card sits in wins over `seen_at` (which may lag by one batch) — when a batch NAMES itself nearby
    # (guessed marker), the batches that do not are the search's own
    more = {ads[1][0]: {"batch": F.PAP_REAL_BATCH % 6, "seen_at": f"/proximite/{SLUG}-7"},
            ads[2][0]: {"batch": PROX_BATCH % 7, "seen_at": f"/annonce/{SLUG}-6"}}
    got = prox(F.pap_real_search_doc(html="", card_more=more, url=f"{PAP}/proximite/{SLUG}-7"))
    assert got == {a: (None, "url"), b: (False, "batch"), c: (True, "batch"), d: (None, "url")}
    # ... the same read from the HTML batches; a batch that says nothing leaves the answer to `seen_at` / the address
    html = F.pap_real_html({1: ads[:2], PROX_BATCH % 7: ads[2:]})
    got = prox(F.pap_real_search_doc(html=html, cards=None, url=f"{PAP}/proximite/{SLUG}-7"))
    assert got == {a: (False, "batch"), b: (False, "batch"), c: (True, "batch"), d: (True, "batch")}
    got = prox(F.pap_real_search_doc(html=F.pap_real_html({1: ads[:2], 2: ads[2:]}), cards=None, url=f"{PAP}/proximite/{SLUG}-7"))
    assert set(got.values()) == {(None, "url")}
    d7 = [x for x in cp.parse(F.pap_real_search_doc(html=html, cards=None)) if x.external_id == c][0]
    assert d7.extra["batch_page"] == 7 and "proximite" in d7.item["batch"]
    # another site's drafts never carry the key
    assert cp.pap_search_path(f"/Proximite/{SLUG}-12/") == ("proximite", SLUG, 12) and cp.pap_search_path("/annonces/x-r451000001") == (None, None, None)


def test_a_later_proximity_sighting_never_takes_anything_away(conn, cfg):
    ads = F.PAP_REAL_ADS[:3]
    n1, n2, n3 = (x[0] for x in ads)

    def ex(n):
        e = json.loads(row(conn, "pap", f"r{n}")["raw_json"])["capture"]["extra"]
        return e.get("proximity", "absent"), e.get("proximity_basis")
    put(cfg, F.pap_real_search_doc(cid="20261117T100000Z-aaaaaaa1", received="2026-11-17T10:00:00Z", html="", ads=ads[:1]))
    more = {n1: {"seen_at": f"/proximite/{SLUG}-7"}, n2: {"seen_at": f"/proximite/{SLUG}-7"}}
    put(cfg, F.pap_real_search_doc(cid="20261117T110000Z-aaaaaaa2", received="2026-11-17T11:00:00Z", html="", ads=ads, card_more=more,
                                   url=f"{PAP}/proximite/{SLUG}-7"))
    captures.run(conn, cfg)
    # seen in the exact results at 10:00: stays so; the two others were only ever nearby / unknown
    assert (ex(n1), ex(n2), ex(n3)) == ((False, "url"), (True, "seen_at"), (None, "url"))
    assert row(conn, "pap", f"r{n1}")["last_seen_at"] == "2026-11-17T11:00:00Z"        # still: it WAS displayed at 11:00
    listed = {x[0] for x in conn.execute("SELECT l.source_id FROM listing_searches s JOIN listings l ON l.id=s.listing_id")}
    assert listed == {f"r{n1}"}
    # an unknown sighting does not erase "nearby", an exact one settles it, whatever the order of processing
    put(cfg, F.pap_real_search_doc(cid="20261117T120000Z-aaaaaaa3", received="2026-11-17T12:00:00Z", html="", ads=ads[1:2],
                                   url=f"{PAP}/proximite/{SLUG}-8"))
    captures.run(conn, cfg)
    assert ex(n2) == (True, "seen_at")
    put(cfg, F.pap_real_search_doc(cid="20261117T090000Z-aaaaaaa0", received="2026-11-17T09:00:00Z", html="", ads=ads[1:3]))
    captures.run(conn, cfg)
    assert ex(n2) == ex(n3) == (False, "url")
    assert n_listed(conn) == 3


def n_listed(conn):
    return conn.execute("SELECT COUNT(*) FROM listing_searches WHERE site='pap' AND left_at IS NULL").fetchone()[0]


def test_an_ad_seen_only_nearby_is_never_missing_from_a_walk_of_the_search(conn, cfg):
    ads = F.PAP_REAL_ADS[:3]
    n1, n2, n3 = (x[0] for x in ads)
    more = {n1: {"seen_at": f"/annonce/{SLUG}"}, n2: {"seen_at": f"/annonce/{SLUG}-2"}, n3: {"seen_at": f"/proximite/{SLUG}-3"}}
    doc = F.pap_real_search_doc(cid="20261117T100000Z-bbbbbbb1", received="2026-11-17T10:00:00Z", html="", ads=ads, card_more=more,
                                url=PAP + "/annonce/" + SLUG, shown_url=f"{PAP}/proximite/{SLUG}-3")
    put(cfg, doc)
    captures.run(conn, cfg)
    assert n_listed(conn) == 2
    # the walk is filed under the search whatever the address it ended on, and lists only the first ad
    assert captures.search_signature(f"{PAP}/proximite/{SLUG}-3") == captures.search_signature(F.PAP_REAL_SEARCH)
    scroll_walk(cfg, "walk-p1", [n1], "2026-11-18T10:00:00Z", url=f"{PAP}/proximite/{SLUG}-3")
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert (w["outcome"], w["n_known"], w["n_missing"]) == ("applied", 2, 1)
    assert state(conn, n2)[0] == "missing"                       # was in the exact list, is not any more
    assert state(conn, n3) == ("active", None, None, None)       # was never in it: its absence says nothing
    assert state(conn, n1)[0] == "active"


def test_reprocessing_takes_back_a_membership_an_earlier_parser_gave(conn, cfg):
    """The capture of 2026-11-17 was first read by the parser that counted every card as a result of the search."""
    ads = F.PAP_REAL_ADS
    put(cfg, F.pap_real_search_doc())
    captures.run(conn, cfg)
    lid = row(conn, "pap", f"r{ads[3][0]}")["id"]                 # the "À la une" card
    sig = captures.search_signature(F.PAP_REAL_SEARCH)
    conn.execute("INSERT INTO listing_searches(listing_id, signature, site, first_seen_at, last_seen_at, last_capture_id) VALUES (?,?,?,?,?,?)",
                 (lid, sig, "pap", "2026-11-17T11:02:37Z", "2026-11-17T11:02:37Z", "20261117T110237Z-0a0a0a0a"))
    conn.commit()
    assert n_listed(conn) == 4
    # targeted: only the captures of one site are read again
    put(cfg, FX.lbc_search_doc(cards=[FX.lbc_card(9900000001)]))
    captures.run(conn, cfg)
    r = captures.run(conn, cfg, reprocess=True, site="pap")
    assert r["captures"] == 1 and set(r["sites"]) == {"pap"}
    assert [x["site"] for x in captures.pending(conn, cfg, reprocess=True, site="pap")] == ["pap"]
    assert n_listed(conn) == 3 and conn.execute("SELECT left_at FROM listing_searches WHERE listing_id=?", (lid,)).fetchone()[0]
    assert conn.execute("SELECT COUNT(*) FROM listings WHERE source='pap'").fetchone()[0] == 4


def test_real_alert_email_and_capture_are_one_listing(conn, cfg):
    import email
    import email.policy
    from appart import mail
    from conftest import FIXTURES
    msg = email.message_from_bytes((FIXTURES / "mail" / "pap_alert_real.eml").read_bytes(), policy=email.policy.default)
    (d,) = mail.parse("pap_alert", msg)
    assert d.external_id == "r460000101" and d.url == PAP + "/annonces/-r460000101"
    rid = conn.execute("INSERT INTO runs(source, started_at) VALUES ('pap', '2026-11-16T15:09:00Z')").lastrowid
    lid, _ = upsert_listing(conn, rid, "2026-11-16T15:09:00Z", "pap", d.external_id, d.record(), {"mail": {"mail_ids": [1], "draft": {}}})
    conn.commit()
    put(cfg, F.pap_real_search_doc())
    captures.run(conn, cfg)
    l = row(conn, "pap", "r460000101")
    assert l["id"] == lid and l["first_seen_at"] == "2026-11-16T15:09:00Z" and l["bedrooms"] == 3 and l["dpe"] == "B"
    assert l["url"] == PAP + "/annonces/appartement-poissy-78300-r460000101"       # the page's address replaces the slug-less one


# ---- the REAL ad page (21 captures of 2026-11-17; anonymised copy: capture_fixtures.pap_real_ad_doc) -------------
def test_real_ad_page():
    doc = F.pap_real_ad_doc(similar=True)
    (d,) = cp.parse(doc)
    r, imgs = d.record, json.loads(doc["capture"]["json"][0]["text"])["image"]
    assert (d.site, d.external_id, d.kind, d.extra["parser"]) == ("pap", "r461000001", "ad", "pap-ad")
    assert r["url"] == "https://www.pap.fr/annonces/appartement-trappes-78190-r461000001"
    assert r["title"] == "Location appartement 3 pièces 64 m² Trappes (78190)"          # the price span is not the title
    # the price basis is STATED by the page ("Loyer charges comprises" / "Dont charges"), not assumed
    assert (r["rent_cc"], r["rent_hc"], r["charges"], r["charges_known"]) == (1450.0, 1300.0, 150.0, True)
    assert d.extra["price_basis"] == "cc" and d.extra["price_basis_from"] == "conditions" and d.facts["deposit"] == 1300.0
    assert (r["surface"], r["rooms"], r["bedrooms"], r["city"], r["postal_code"]) == (64.0, 3, 2, "Trappes", "78190")
    assert (r["reference"], r["published_at"], r["dpe"], r["ges"]) == ("G61/0001", "2026-11-16", "D", "B")
    assert (r["property_type"], r["furnished"], r["elevator"]) == ("flat", False, True)
    assert d.facts["balcony_or_terrace"] is True and "balcony" not in r and "terrace" not in r and "floor" not in r
    assert r["description"].startswith("Appartement traversant") and "Loyer 1300 €" in r["description"]
    assert "description_is_truncated" not in d.extra
    # the ad's own gallery, in order, complete; the pictures of another block of the page are never read
    assert r["photos"] == imgs and len(imgs) == 3 and r["thumbnail_url"] == imgs[0] and "photos_partial" not in d.extra
    assert all("r499999999" not in u and "499999999"[:6] not in u for u in r["photos"])
    # the street without its number, no position, and never the owner's phone number
    assert r["address"] == "Rue des Tilleuls" and d.extra["address_level"] == "street" and d.facts["map_level"] == "address"
    assert "lat" not in r and "geo_precision_m" not in r and "geo_basis" not in d.extra
    assert d.extra["phone_shown"] is True and "01 00 00 00 00" not in json.dumps([d.record, d.item, d.facts, d.extra], ensure_ascii=False)
    assert d.facts["transports"] == ["Gare Inventée"]


def test_real_ad_page_variants():
    one = lambda **kw: cp.parse(F.pap_real_ad_doc(**kw))[0]
    # the heading carries the ad's postal code, the h2 and the JSON-LD the commune's main one; the street's tail is cut
    d = one(slug="appartement-cergy-95800", h1_place="Cergy (95800)", h2_place="Cergy (95000)", city="Cergy", commune_code="95000",
            street="bis Rue Inventée, 95800 Cergy")
    assert (d.record["city"], d.record["postal_code"], d.record["address"]) == ("Cergy", "95800", "Rue Inventée")
    assert d.facts["commune_postal_code"] == "95000"
    # captured before the page's scripts ran: bare carousel links, and the map dialog with its point — no precision claimed
    d = one(carousel="bare", map_point=("48.774000", "2.000000"))
    assert len(d.record["photos"]) == 3 and (d.record["lat"], d.record["lon"]) == (48.774, 2.00)
    assert "geo_precision_m" not in d.record and d.extra["geo_basis"] == "map/street/unknown-precision"
    # one picture, the owner shows the commune only, no deposit, no energy block, heading without postal code
    d = one(carousel="none", n_photos=1, map_text="Voir la commune sur une carte", street="", deposit=None, dpe=None, ges=None,
            h1_place="Trappes", slug="appartement-trappes", phone=None)
    assert len(d.record["photos"]) == 1 and d.record["postal_code"] == "78190" and d.extra["address_level"] == "commune"
    assert not {"address", "dpe", "ges", "lat"} & set(d.record) and "deposit" not in d.facts and "phone_shown" not in d.extra
    d = one(street="Rue des Tilleuls", map_text="Voir la commune sur une carte")
    assert "address" not in d.record                                   # the owner hides the address: not taken from the data
    d = one(street="Trappes")
    assert "address" not in d.record and d.extra["address_level"] == "commune"       # the commune's name is no street
    # "Annonce exclusive": no publication date on the page
    d = one(exclusive=True, published=None)
    assert "published_at" not in d.record and d.extra["exclusive"] is True and d.record["reference"] == "G61/0001"
    # a room in a flat-share: neither flat nor house; surface and rooms are the whole flat's
    d = one(kind="Colocation", slug="colocation-pontoise-95000", price=500, charges=50, deposit=500, rooms=4, surface=81, furnished="Oui")
    assert "property_type" not in d.record and d.facts["shared"] is True and d.facts["kind_label"] == "Colocation"
    assert d.record["furnished"] is True and d.record["rent_cc"] == 500.0 and "bedrooms" not in d.record
    # "Dont charges 0 €": no split is invented
    d = one(charges=0)
    assert d.record["rent_cc"] == 1450.0 and not {"charges", "rent_hc", "charges_known"} & set(d.record)
    assert d.extra["charges_stated_zero"] is True and d.extra["price_basis"] == "cc"
    # the page's data names another ad than the address
    doc = F.pap_real_ad_doc()
    doc["capture"]["json"][0]["text"] = doc["capture"]["json"][0]["text"].replace("location-461000001", "location-461000009")
    with pytest.raises(cp.ParseProblem) as e:
        cp.parse(doc)
    assert "another ad (r461000009)" in str(e.value)


def test_real_ad_page_completes_the_listing_of_its_result_card(conn, cfg):
    put(cfg, search_doc([461000001], "2026-11-17T11:00:00Z"))
    put(cfg, F.pap_real_ad_doc())
    r = captures.run(conn, cfg)
    assert not r["errors"] and r["sites"]["pap"]["ad_pages"] == 1
    l = row(conn, "pap", "r461000001")
    extra = json.loads(l["raw_json"])["capture"]["extra"]
    # the card only ASSUMED "with charges" (1.300 €); the ad page states its price and its split
    assert (l["rent_cc"], l["rent_hc"], l["charges"]) == (1450.0, 1300.0, 150.0) and extra["price_basis"] == "cc"
    assert l["detail_fetched_at"] and l["address"] == "Rue des Tilleuls" and l["lat"] is None and l["dpe"] == "D"
    assert len(json.loads(l["photos"])) == 3 and "photos_partial" not in extra


# ---- the owner's own searches: a foreign search gives no membership and its walks mark nothing ------------------
PONTOISE = PAP + "/annonce/locations-pontoise-95-g43636"


def declare(cfg, url=SEARCH, text=None):
    doc = {"config_version": 9, "sites": [{"id": "leboncoin"}, {"id": "pap", "autopilot": {"start_search": url}}]}
    with open(cfg.raw["captures"]["capture_config"], "w", encoding="utf-8") as f:
        f.write(text if text is not None else json.dumps(doc))


def members(conn):
    return sorted((r["source_id"], r["signature"].split("/annonce/")[1][:9], r["left_at"] is not None) for r in conn.execute(
        "SELECT l.source_id, s.signature, s.left_at FROM listing_searches s JOIN listings l ON l.id=s.listing_id"))


def test_only_the_declared_search_of_a_site_gives_membership_and_walks(conn, cfg):
    declare(cfg)
    sig = captures.search_signature(SEARCH)
    assert captures.owner_searches(cfg) == {"pap": {sig}}
    put(cfg, search_doc([A, B], "2026-11-16T09:00:00Z"))
    put(cfg, search_doc([C], "2026-11-16T09:10:00Z", url=PONTOISE))
    captures.run(conn, cfg)
    # the ad of the foreign search is stored and online like any other; it is in no search
    assert state(conn, C)[0] == "active" and members(conn) == [(f"r{A}", "location-", False), (f"r{B}", "location-", False)]
    roles = dict(conn.execute("SELECT signature, search_role FROM capture_log WHERE page_type='search'").fetchall())
    assert roles == {sig: "owner", captures.search_signature(PONTOISE): "foreign"}
    assert captures.status(conn, cfg)["foreign_searches"] == {captures.search_signature(PONTOISE): 1}
    # a COMPLETE walk of the foreign search that lists nothing known: logged foreign, nothing marked
    scroll_walk(cfg, "walk-foreign", [B], "2026-11-17T09:00:00Z", url=PONTOISE)
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert (w["outcome"], w["n_missing"]) == ("foreign", 0) and state(conn, C)[0] == "active"
    assert members(conn) == [(f"r{A}", "location-", False), (f"r{B}", "location-", False)]       # its captures neither
    # the owner's search is walked as before
    scroll_walk(cfg, "walk-own", [A], "2026-11-17T10:00:00Z")
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert (w["outcome"], w["n_missing"]) == ("applied", 1) and state(conn, B)[0] == "missing" and state(conn, C)[0] == "active"


def test_a_membership_given_before_the_rule_is_closed_and_the_pinned_search_counts(conn, cfg):
    put(cfg, search_doc([A], "2026-11-16T09:00:00Z"))
    put(cfg, search_doc([C], "2026-11-16T09:10:00Z", url=PONTOISE))
    captures.run(conn, cfg)                                             # nothing declared: every search counts (as before)
    assert members(conn) == [(f"r{A}", "location-", False), (f"r{C}", "locations", False)]
    assert captures.owner_searches(cfg) == {} and captures.status(conn, cfg)["foreign_searches"] == {}
    # the search pinned by the owner in the dashboard (table read defensively: absent until now)
    dash(cfg)
    db = sqlite3.connect(cfg.raw["captures"]["dashboard_db"])
    db.execute("CREATE TABLE capture_walk_start(site TEXT PRIMARY KEY, url TEXT, set_at TEXT, login TEXT)")
    db.execute("INSERT INTO capture_walk_start VALUES ('pap', ?, '2026-11-17T12:00:00Z', 'user')", (SEARCH + "?a=12",))
    db.commit(), db.close()
    assert captures.owner_searches(cfg) == {"pap": {captures.search_signature(SEARCH)}}
    captures.run(conn, cfg, reprocess=True, site="pap")
    assert members(conn) == [(f"r{A}", "location-", False), (f"r{C}", "locations", True)]       # closed, not deleted
    assert state(conn, C)[0] == "active"
    # another site declares nothing: untouched
    assert "leboncoin" not in captures.owner_searches(cfg)


def test_an_unreadable_configuration_keeps_the_last_declaration(conn, cfg):
    declare(cfg)
    sig = captures.search_signature(SEARCH)
    assert captures.owner_searches(cfg, conn) == {"pap": {sig}}
    declare(cfg, text="{ not json")                                     # being rewritten
    assert captures.owner_searches(cfg, conn) == {"pap": {sig}} and captures.owner_searches(cfg) == {}
    declare(cfg, url=PONTOISE)                                          # the owner changed his search
    assert captures.owner_searches(cfg, conn) == {"pap": {captures.search_signature(PONTOISE)}}


# ---- pap: an ad address redirected to a listing page = evidence of removal, not proof ---------------------------
def redirect(cfg, n, when, to_kind="search", site="pap", evidence="redirect"):
    dash(cfg)
    db = sqlite3.connect(cfg.raw["captures"]["dashboard_db"])
    if to_kind != "no-column" and "to_kind" not in {r[1] for r in db.execute("PRAGMA table_info(capture_gone)")}:
        db.execute("ALTER TABLE capture_gone ADD COLUMN to_kind TEXT")
    cols = "site, external_id, path, state, evidence, status, title, context, to_path, at, received_at, by"
    vals = [site, f"r{n}" if site == "pap" else str(n), f"/annonces/x-r{n}", "unknown", evidence, 200, "Location Pontoise",
            "Types de bien", "/annonce/locations-pontoise-95-g43636", when, when, "user"]
    if to_kind != "no-column":
        cols, vals = cols + ", to_kind", vals + [to_kind]
    db.execute(f"INSERT INTO capture_gone({cols}) VALUES ({','.join('?' * len(vals))})", vals)
    db.commit(), db.close()


def outcomes(r):
    return [g["outcome"] for g in r["absences"]["gone"]]


def test_redirect_to_a_listing_page_is_missing_first_then_removed_twelve_hours_later(conn, cfg):
    put(cfg, search_doc([A, B], "2026-11-16T09:00:00Z"))
    captures.run(conn, cfg)
    redirect(cfg, A, "2026-11-17T09:00:00Z")
    assert outcomes(captures.run(conn, cfg)) == ["missing"]
    assert state(conn, A) == ("missing", "2026-11-17T09:00:00Z", None, None) and state(conn, B)[0] == "active"
    redirect(cfg, A, "2026-11-17T14:00:00Z")                            # again, 5 hours later: nothing more
    assert outcomes(captures.run(conn, cfg)) == ["redirect_again"] and state(conn, A)[0] == "missing"
    redirect(cfg, A, "2026-11-17T21:00:00Z")                            # 12 hours after the first: confirmed
    assert outcomes(captures.run(conn, cfg)) == ["removed"]
    assert state(conn, A) == ("removed", "2026-11-17T09:00:00Z", "2026-11-17T09:00:00Z", "redirect_2")
    redirect(cfg, A, "2026-11-18T09:00:00Z")
    assert outcomes(captures.run(conn, cfg)) == ["already_removed"]
    assert captures.run(conn, cfg)["absences"]["gone"] == []            # each event once


def test_redirect_then_absent_from_the_next_complete_walk_is_removed_and_a_later_ad_page_reopens(conn, cfg):
    put(cfg, search_doc([A, B, C], "2026-11-16T09:00:00Z"))
    captures.run(conn, cfg)
    redirect(cfg, A, "2026-11-17T09:00:00Z"), redirect(cfg, B, "2026-11-17T09:00:10Z")
    assert outcomes(captures.run(conn, cfg)) == ["missing", "missing"]
    # the ad page of B is captured afterwards: online again (the existing rule)
    put(cfg, ad_doc(B, "2026-11-17T09:30:00Z", blocks=[ld()]))
    captures.run(conn, cfg)
    assert state(conn, B) == ("active", None, None, None)
    # the next complete walk of their search lists neither A nor C: A is confirmed, C only begins to be missing
    scroll_walk(cfg, "walk-1", [B], "2026-11-17T10:00:00Z")
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert (w["outcome"], w["n_removed"], w["n_missing"]) == ("applied", 1, 1)
    assert state(conn, A) == ("removed", "2026-11-17T09:00:00Z", "2026-11-17T09:00:00Z", "redirect_absent_walk")
    assert state(conn, C)[0] == "missing" and state(conn, B)[0] == "active"
    # a redirect older than the last sighting says nothing
    redirect(cfg, B, "2026-11-17T09:20:00Z")
    assert outcomes(captures.run(conn, cfg)) == ["seen_later"] and state(conn, B)[0] == "active"


@pytest.mark.parametrize("kw", [dict(to_kind="ad"), dict(to_kind="other"), dict(to_kind=None), dict(to_kind="no-column"),
                                dict(evidence="text")])
def test_other_redirects_and_unknown_events_change_nothing(conn, cfg, kw):
    put(cfg, search_doc([A], "2026-11-16T09:00:00Z"))
    captures.run(conn, cfg)
    redirect(cfg, A, "2026-11-17T09:00:00Z", **kw), redirect(cfg, A, "2026-11-18T09:00:00Z", **kw)
    assert outcomes(captures.run(conn, cfg)) == ["unknown", "unknown"] and state(conn, A) == ("active", None, None, None)


def test_redirect_on_another_site_changes_nothing_and_a_mail_only_pap_listing_becomes_missing(conn, cfg):
    import test_walks as W
    W.search(cfg, [W.A], "2026-11-16T09:00:00Z")
    rid = conn.execute("INSERT INTO runs(source, started_at) VALUES ('pap', '2026-11-16T08:00:00Z')").lastrowid
    upsert_listing(conn, rid, "2026-11-16T08:00:00Z", "pap", f"r{A}", {"url": ad_url(A), "city": "Pontoise", "rent_cc": 1180.0},
                   {"mail": {}}, seen=False)
    conn.commit()
    captures.run(conn, cfg)
    redirect(cfg, W.A, "2026-11-17T09:00:00Z", site="leboncoin"), redirect(cfg, A, "2026-11-17T09:00:10Z")
    assert outcomes(captures.run(conn, cfg)) == ["unknown", "missing"]
    assert W.state(conn, W.A)[0] == "active" and state(conn, A) == ("missing", "2026-11-17T09:00:10Z", None, None)
    redirect(cfg, 451000099, "2026-11-17T10:00:00Z")
    assert outcomes(captures.run(conn, cfg)) == ["no_listing"]


def test_the_validated_reading_replaces_what_the_first_parser_stored(conn, cfg):
    # the same capture, first read by the generic parser (a page it only half understood: the commune as the street)
    doc = F.pap_real_ad_doc(street="Trappes")
    doc["capture"]["html"] = ""
    captures.run(conn, cfg)
    put(cfg, doc)
    captures.run(conn, cfg)
    l = row(conn, "pap", "r461000001")
    assert json.loads(l["raw_json"])["capture"]["extra"]["parser"] == "pap-unvalidated" and l["address"] == "Trappes"
    put(cfg, F.pap_real_ad_doc(street="Trappes"))                      # the real page, read again
    captures.run(conn, cfg, reprocess=True, site="pap")
    l = row(conn, "pap", "r461000001")
    state_ = json.loads(l["raw_json"])["capture"]
    assert state_["extra"]["parser"] == "pap-ad" and l["address"] is None and "address" not in state_["ad"]["record"]
    assert (l["rent_cc"], l["rent_hc"], l["dpe"]) == (1450.0, 1300.0, "D")


# ---- the first real walk by numbered pages (2026-11-17): re-read once complete, exact results against the announced total ----
def page_walk(cfg, wid, docs, complete=True, why=None, url=F.PAP_REAL_SEARCH):
    """A walk by numbered pages as the dashboard stores it: one capture per page (`docs`, already stored with `put`)."""
    db = sqlite3.connect(cfg.raw["captures"]["dashboard_db"])
    db.executescript(DASH)
    pages = [{"page": i + 1, "capture_id": d["id"], "ads": sorted({c["id"] for c in d["capture"]["cards"]})} for i, d in enumerate(docs)]
    when = docs[0]["received_at"]
    db.execute("INSERT INTO capture_walks(id, site, signature, url, started_at, ended_at, received_at, first_page, n_pages, n_ads, site_total,"
               " ended_by, complete, why, first_capture_at, last_capture_at, pages) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (wid, "pap", captures.search_signature(url), url, when, when, docs[-1]["received_at"], 1, len(docs),
                len({a for p in pages for a in p["ads"]}), None, "end", int(complete), why, when, docs[-1]["received_at"], json.dumps(pages)))
    db.commit(), db.close()


def set_walk(cfg, wid, **cols):
    db = sqlite3.connect(cfg.raw["captures"]["dashboard_db"])
    db.execute(f"UPDATE capture_walks SET {', '.join(k + '=?' for k in cols)} WHERE id=?", [*cols.values(), wid])
    db.commit(), db.close()


def two_pages(cfg, total, day="2026-11-17"):
    """Two page captures like the real ones: page N holds the blocks N-1 and N, each block announces `total` results
    and holds a promoted card ("À la une"); ad 104 is promoted in block 1 and an ordinary result in block 2."""
    a1, a2, a3, a4 = F.PAP_REAL_ADS
    plain4 = a4[:6] + (None,) + a4[7:]
    raw = lambda page: F.PAP_REAL_BATCH.replace('"annonces_total":64', f'"annonces_total":{total}') % page
    p1 = F.pap_real_search_doc(cid=f"{day.replace('-', '')}T131437Z-000000a1", received=f"{day}T13:14:37Z", ads=[a1, a4],
                               html=F.pap_real_html({raw(1): [a1, a4]}))
    p2 = F.pap_real_search_doc(cid=f"{day.replace('-', '')}T131512Z-000000a2", received=f"{day}T13:15:12Z", ads=[a1, a4, a2, a3],
                               url=F.PAP_REAL_SEARCH + "-2", html=F.pap_real_html({raw(1): [a1, a4], raw(2): [a2, a3, plain4]}))
    put(cfg, p1), put(cfg, p2)
    return p1, p2


def test_a_walk_stored_incomplete_then_declared_complete_by_the_dashboard_is_read_again(conn, cfg):
    declare(cfg, F.PAP_REAL_SEARCH)
    put(cfg, F.pap_real_search_doc(cid="20261116T090000Z-000000a0", received="2026-11-16T09:00:00Z"))     # known before: 101, 102, 103
    docs = two_pages(cfg, total=4)
    page_walk(cfg, "walk-n1", docs, complete=False, why="unvalidated")
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert (w["outcome"], w["note"], w["complete"]) == ("incomplete", "unvalidated", 0)
    assert captures.run(conn, cfg)["absences"]["walks"] == []
    # the web server evaluated the SAME row again (rules validated since): same id, same received_at, complete now
    set_walk(cfg, "walk-n1", complete=1, why=None)
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert (w["outcome"], w["complete"], w["n_ads"], w["n_known"], w["n_missing"]) == ("applied", 1, 4, 4, 0)
    assert w["note"] == "4 distinct exact results in the walk's captures, the site announced 4"
    assert captures.status(conn, cfg)["walks"]["last_complete"]["pap"] == "2026-11-17T13:14:37Z"
    # applied once: neither again as it is, nor when the dashboard's row changes afterwards
    assert captures.run(conn, cfg)["absences"]["walks"] == []
    set_walk(cfg, "walk-n1", complete=0, why="serveur : autre")
    assert captures.run(conn, cfg)["absences"]["walks"] == []
    assert conn.execute("SELECT outcome FROM walk_log WHERE walk_id='walk-n1'").fetchone()[0] == "applied"


def test_a_walk_logged_before_the_column_existed_is_read_again_when_the_dashboard_says_complete(conn, cfg):
    docs = two_pages(cfg, total=4)
    page_walk(cfg, "walk-n2", docs, complete=False, why="unvalidated")
    captures.run(conn, cfg)
    conn.execute("UPDATE walk_log SET complete=NULL")              # a row written before `walk_log.complete` existed
    conn.commit()
    assert captures.run(conn, cfg)["absences"]["walks"] == []      # still incomplete on the dashboard's side: nothing
    set_walk(cfg, "walk-n2", complete=1, why=None)
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert (w["outcome"], w["complete"]) == ("applied", 1)


def test_pap_walk_with_fewer_exact_results_than_announced_is_not_applied(conn, cfg):
    put(cfg, search_doc([A], "2026-11-16T09:00:00Z", url=F.PAP_REAL_SEARCH))       # known from the search, not in the walk
    captures.run(conn, cfg)
    docs = two_pages(cfg, total=5)                               # 4 exact results in the captures, 5 announced
    assert captures.pap_walk_exact(cfg, [{"capture_id": d["id"]} for d in docs]) == (5, 4, 2)
    page_walk(cfg, "walk-short", docs)
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert (w["outcome"], w["n_missing"]) == ("short", 0) and state(conn, A)[0] == "active"
    assert w["note"] == "4 distinct exact results in the walk's captures, the site announced 5"
    assert [x["walk_id"] for x in captures.status(conn, cfg)["walks"]["short"]] == ["walk-short"]
    assert captures.status(conn, cfg)["walks"]["last_complete"]["pap"] is None
    assert captures.run(conn, cfg)["absences"]["walks"] == []     # not looked at again as it is
    # more exact results than announced is fine (the site's count may lag)
    docs = two_pages(cfg, total=3, day="2026-11-18")
    page_walk(cfg, "walk-more", docs)
    (w,) = captures.run(conn, cfg)["absences"]["walks"]
    assert (w["outcome"], w["n_missing"]) == ("applied", 1) and state(conn, A)[0] == "missing"
    assert captures.status(conn, cfg)["walks"]["short"] == []


@pytest.mark.parametrize("first", [0, 1])
def test_promoted_on_one_page_and_an_ordinary_result_on_another_is_a_member_in_any_order(conn, cfg, first):
    docs = two_pages(cfg, total=4)
    db = sqlite3.connect(cfg.raw["captures"]["dashboard_db"])
    db.execute("UPDATE captures SET received_at='2099-01-01T00:00:00Z' WHERE id=?", (docs[1 - first]["id"],))   # held back
    db.commit()
    captures.run(conn, cfg)
    db.execute("UPDATE captures SET received_at=? WHERE id=?", (docs[1 - first]["received_at"], docs[1 - first]["id"]))
    db.commit(), db.close()
    captures.run(conn, cfg, reprocess=True, site="pap")
    captures.run(conn, cfg, reprocess=True, site="pap")
    got = {r["source_id"]: r["left_at"] for r in conn.execute(
        "SELECT l.source_id, s.left_at FROM listing_searches s JOIN listings l ON l.id=s.listing_id")}
    assert got == {"r460000101": None, "r460000102": None, "r190000103": None, "r460000104": None}
    l = row(conn, "pap", "r460000104")
    assert "featured" not in json.loads(l["raw_json"])["capture"]["extra"]


# ---- scope re-check of stored listings (captures.scope_recheck) ---------------------------------------------------
D = 451000004


def pap_ad(n, when, **kw):
    return F.pap_real_ad_doc(n=n, cid=cid_at(when), received=when, **kw)


def test_an_ad_page_outside_the_scope_sets_the_stored_listing_aside_and_no_sighting_reopens_it(conn, cfg):
    declare(cfg)
    put(cfg, search_doc([A, B, C], "2026-11-16T09:00:00Z", url=PONTOISE))          # a foreign search: stored, no membership
    r = captures.run(conn, cfg)
    assert r["scope_recheck"]["out"] == [] and all(state(conn, x)[0] == "active" for x in (A, B, C))
    put(cfg, pap_ad(A, "2026-11-16T10:00:00Z", furnished="Oui"))
    put(cfg, pap_ad(B, "2026-11-16T10:01:00Z", kind="Colocation", slug="colocation-pontoise-95000", price=500, charges=None))
    put(cfg, pap_ad(C, "2026-11-16T10:02:00Z"))
    put(cfg, pap_ad(D, "2026-11-16T10:03:00Z", kind="Colocation", slug="colocation-pontoise-95000", price=500, charges=None))
    r = captures.run(conn, cfg)
    assert sorted((x["source_id"], x["rule"], x["reason"]) for x in r["scope_recheck"]["out"]) == [
        (f"r{A}", "ad_page", "furnished"), (f"r{B}", "ad_page", "flat-share")]
    for x in (A, B):
        st = state(conn, x)
        assert st[0] == "removed" and st[2] and st[3] == "out_of_scope"
    assert state(conn, C)[0] == "active"
    assert row(conn, "pap", f"r{D}") is None                      # a flat-share never seen before is not stored at all
    assert dict(conn.execute("SELECT source_id, reason FROM scope_skips WHERE source='pap'").fetchall()) == {
        f"r{A}": "furnished", f"r{B}": "flat-share", f"r{D}": "flat-share"}
    notes = [x[0] for x in conn.execute("SELECT h.note FROM listing_history h JOIN listings l ON l.id=h.listing_id "
                                        "WHERE l.source_id=? AND h.field='status' ORDER BY h.id", (f"r{A}",))]
    assert notes[-1] == "out of scope (ad_page): furnished"
    assert json.loads(r["runs"][0]["notes"])["scope_out"] == 2
    # set aside is not removed (the ads are still online): the read layer and everything derived leave them out —
    # no arrival and no removal for the dashboard's market statistics —, the tools ask for them
    assert [l["source_id"] for l in load_listings(cfg.db_path, cfg)] == [f"r{C}"]
    assert load_listings(cfg.db_path, cfg, statuses=["removed"]) == []
    assert [l["source_id"] for l in export_slim(cfg.db_path, cfg)["listings"]] == [f"r{C}"]
    by = {l["source_id"]: (l["status"], l["removal_evidence"]) for l in load_listings(cfg.db_path, cfg, include_out_of_scope=True)}
    assert by == {f"r{A}": ("removed", "out_of_scope"), f"r{B}": ("removed", "out_of_scope"), f"r{C}": ("active", None)}
    assert export(cfg.db_path, cfg, include_out_of_scope=True)["count"] == 3 and export(cfg.db_path, cfg)["count"] == 1
    lid = row(conn, "pap", f"r{A}")["id"]
    assert get_listing(lid, cfg.db_path, cfg)["removal_evidence"] == "out_of_scope"      # one listing by id: still there
    st = {x["source"]: x for x in source_status(conn)}["pap"]
    assert st["counts"] == {"active": 1, "missing": 0, "removed": 0} and st["out_of_scope"] == 2
    assert {l["source_id"] for l in dedup.load_listings(conn)} == {f"r{C}"}               # no duplicate group either
    # displayed again later (search page, ad page): not reopened, set aside once
    put(cfg, search_doc([A, B, C], "2026-11-16T12:00:00Z", url=PONTOISE))
    put(cfg, pap_ad(A, "2026-11-16T12:01:00Z", furnished="Oui"))
    r = captures.run(conn, cfg)
    assert r["scope_recheck"]["out"] == [] and state(conn, A)[0] == "removed" and state(conn, B)[0] == "removed"
    assert captures.run(conn, cfg, reprocess=True, site="pap")["scope_recheck"]["out"] == []
    assert state(conn, A)[0] == "removed" and conn.execute("SELECT COUNT(*) FROM listings WHERE source='pap'").fetchone()[0] == 3
    # the ad page now says unfurnished: back
    put(cfg, pap_ad(A, "2026-11-16T13:00:00Z", furnished="Non"))
    r = captures.run(conn, cfg)
    assert [x["source_id"] for x in r["scope_recheck"]["back"]] == [f"r{A}"] and state(conn, A) == ("active", None, None, None)
    assert f"r{A}" not in dict(conn.execute("SELECT source_id, reason FROM scope_skips").fetchall())


def test_a_result_of_the_owner_s_declared_search_is_held_not_set_aside(conn, cfg):
    declare(cfg)
    put(cfg, search_doc([A], "2026-11-16T09:00:00Z"))             # an exact result of the declared search
    put(cfg, pap_ad(A, "2026-11-16T10:00:00Z", furnished="Oui"))
    r = captures.run(conn, cfg)
    assert r["scope_recheck"]["out"] == [] and state(conn, A)[0] == "active"
    assert [(x["source_id"], x["rule"], x["reason"]) for x in r["scope_recheck"]["held"]] == [(f"r{A}", "ad_page", "furnished")]
    cfg.raw["captures"]["scope_recheck_members"] = True            # the owner decided: the ad page wins
    r = captures.run(conn, cfg)
    assert [x["source_id"] for x in r["scope_recheck"]["out"]] == [f"r{A}"] and state(conn, A)[3] == "out_of_scope"


def test_a_listing_in_no_search_of_the_owner_is_set_aside_on_its_own_facts_a_member_never(conn, cfg):
    declare(cfg)
    put(cfg, search_doc([A], "2026-11-16T09:00:00Z"))                                # member of the owner's search
    put(cfg, search_doc([B], "2026-11-16T09:01:00Z", url=PONTOISE))                  # foreign search only
    captures.run(conn, cfg)
    for x in (A, B):                                                                 # both now cost more than the scope allows
        d = search_doc([x], "2026-11-16T11:00:00Z", url=SEARCH if x == A else PONTOISE)
        d["capture"]["cards"] = [card(x, price="2.500 €")]
        put(cfg, d)
    cfg.raw["captures"]["scope_recheck_sites"] = []                # switched off: a dry run says what would change
    captures.run(conn, cfg)
    assert row(conn, "pap", f"r{A}")["rent_cc"] == 2500 and row(conn, "pap", f"r{B}")["rent_cc"] == 2500
    dry = captures.scope_recheck(conn, cfg)
    assert [(x["source_id"], x["rule"], x["reason"]) for x in dry["out"]] == [(f"r{B}", "no_membership", "rent>2200")]
    assert not dry["applied"] and state(conn, B)[0] == "active"
    del cfg.raw["captures"]["scope_recheck_sites"]                 # default: pap
    r = captures.run(conn, cfg)
    assert [x["source_id"] for x in r["scope_recheck"]["out"]] == [f"r{B}"]
    assert state(conn, A)[0] == "active" and state(conn, B)[3] == "out_of_scope"
    # it becomes an exact result of the owner's search: a member again, back whatever its rent
    put(cfg, search_doc([B], "2026-11-16T12:00:00Z"))
    r = captures.run(conn, cfg)
    assert [x["source_id"] for x in r["scope_recheck"]["back"]] == [f"r{B}"] and state(conn, B)[0] == "active"


def test_status_counts_the_listings_set_aside_apart_from_the_removed_ones(conn, cfg, capsys, monkeypatch):
    from appart import cli
    declare(cfg)
    put(cfg, search_doc([A, B], "2026-11-16T09:00:00Z", url=PONTOISE))
    put(cfg, pap_ad(A, "2026-11-16T10:00:00Z", furnished="Oui"))
    captures.run(conn, cfg)
    assert state(conn, A)[3] == "out_of_scope" and state(conn, B)[0] == "active"
    conn.commit()
    monkeypatch.setattr(cli, "load_config", lambda path=None: cfg, raising=False)
    monkeypatch.setattr("appart.config.load_config", lambda path=None: cfg)
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "listings   active=1 missing=0 removed=0" in out and "écartées hors critères: 1" in out


def test_the_scope_recheck_leaves_the_other_sites_alone_by_default(conn, cfg):
    upsert_listing(conn, None, "2026-11-16T09:00:00Z", "seloger", "777", {"url": "https://www.seloger.com/annonces/x/777.htm",
                   "rent_cc": 2600.0, "rooms": 3, "surface": 70.0, "city": "Trappes", "postal_code": "78190"}, {}, seen=False)
    conn.commit()
    assert captures.run(conn, cfg)["scope_recheck"]["out"] == []
    assert [x["source"] for x in captures.scope_recheck(conn, cfg)["out"]] == ["seloger"]          # the dry run sees it
    assert row(conn, "seloger", "777")["status"] == "active"
