"""The lean list (api/listings?v=4, dash/adapter.py "lean list"): shape, parts, split, and the size budget of the
first payload. The page's side is in tests/lean.test.js; tests/lean_check.mjs checks both sides against each other."""
import gzip
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tests"))

import fixture  # noqa: E402
from dash import adapter, userdb  # noqa: E402
from dash.app import create_app  # noqa: E402

# ---- size budget of the first payload (gzipped, as it travels). What belongs in the list: adapter.py, "lean list".
FIRST_TOTAL = 1_000_000          # the whole first answer: what a phone on mobile data waits for before anything is drawn
PER_LISTING = 420                # ... and per listing in it (344 on 17/11/2026): a growing base does not move it, a fat field does
PER_LISTING_REST = 450           # the second part (370 on 17/11/2026): asked after the first paint
PER_LISTING_SLIM = 720           # the slim list without `v` (640): only pages loaded before the lean list still read it

CUTS = {"rent": {"on": True, "max": 2000}, "surface": {"on": True, "min": 65}, "rooms": {"on": True, "min": 3}, "furnished": {"on": True},
        "drive": {"on": True, "max": 45, "margin": 5}}
FORMULA = {"version": 4, "weights": {"drive": 17}, "cuts": CUTS}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    return tmp_path


def gz(o) -> int:
    return len(gzip.compress(json.dumps(o, ensure_ascii=False, separators=(",", ":")).encode(), 6))


def parts(c) -> dict:
    first = c.get("/api/listings", params={"v": adapter.LEAN_VERSION}).json()
    rest = c.get("/api/listings", params={"v": adapter.LEAN_VERSION, "part": "rest", "tag": first["rest"]["tag"]}).json()["listings"] if first.get("rest") else []
    return {"legacy": c.get("/api/listings").json()["listings"], "first": first, "rest": rest,
            "hubs": c.get("/api/listings", params={"v": adapter.LEAN_VERSION, "part": "hubs"}).json()["hubs"]}


def node_check(tmp_path, payload: dict) -> dict:
    """The page's own code (store.js, scoring.js) on these answers: tests/lean_check.mjs."""
    if not shutil.which("node"):
        pytest.skip("node not installed")
    f = tmp_path / "lean.json"
    f.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    r = subprocess.run(["node", str(WEB / "tests" / "lean_check.mjs"), str(f)], capture_output=True, text=True, timeout=120)
    assert r.stdout.strip(), r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["ok"], "\n".join(out["errors"])
    return out


def no_null(o, path="") -> list[str]:
    """Paths of the null values of a lean listing (`paris` is sent as it is)."""
    out = []
    for k, v in o.items():
        if v is None:
            out.append(f"{path}{k}")
        elif isinstance(v, dict) and not (path == "" and k in adapter.LEAN_OPAQUE):
            out += no_null(v, f"{path}{k}.")
    return out


def test_lean_version_4_and_an_older_page_gets_the_slim_list(env):
    """Lot K: LEAN_VERSION 4 (no taste field). A page that still asks for ?v=3 gets the slim list (every listing in
    full, no `shape`), never a lean list of another shape than it expects."""
    assert adapter.LEAN_VERSION == 4
    fixture.build(env / "appart.db")
    c = TestClient(create_app())
    first = c.get("/api/listings", params={"v": 4}).json()
    assert first["v"] == 4 and "shape" in first
    older = c.get("/api/listings", params={"v": 3}).json()
    assert "shape" not in older and older["listings"] == c.get("/api/listings").json()["listings"]
    for l in first["listings"] + older["listings"]:
        assert not {"aesthetic", "surface_eff"} & set(l)


# ---- one listing
def test_lean_listing_drops_what_the_list_never_reads():
    full = adapter.adapt({"source": "bienici", "source_id": "b1", "status": "active", "rent_cc": 1500, "surface": 70, "rooms": 3, "thumbnail_url": "https://x/t.jpg",
                          "photos": [f"https://x/{i}.jpg" for i in range(12)], "layout": {"living_m2": 24, "wc_separate": True},
                          "ai": {"summary_fr": "Un trois pièces."}})
    s = adapter.slim(full)
    l = adapter.lean(s)
    assert "key" not in l and "slim" not in l
    assert l["photos"] == s["photos"][:3] and len(l["photos"]) == adapter.LEAN_PHOTOS and l["photo_count"] == 12      # the count stays the real one
    assert l["thumbnail_url"] is None                                   # the listing has photos and the thumbnail is not one of them
    assert l["layout"]["living_m2"] == 24 and l["layout"]["wc_separate"] is True                     # facts stay as they are
    assert l["ai"] == {"summary": "Un trois pièces."} and adapter.lean(s, summary=False)["ai"] is None
    assert s["photos"] == full["photos"][:8]                                                                        # the slim listing itself is not touched
    # kept when the list reads it: the only picture, the picture that is also the first photo
    assert adapter.lean({**s, "photos": []})["thumbnail_url"] == "https://x/t.jpg"
    assert adapter.lean({**s, "thumbnail_url": s["photos"][1]})["thumbnail_url"] == s["photos"][1]
    # the driving time keeps its three figures, not how it was computed
    d = adapter.lean({**s, "drive": {"mid": 20.0, "lo": 19.0, "hi": 21.0, "method": "valhalla", "loc_basis": "exact", "estimate": True}})["drive"]
    assert d == {"mid": 20.0, "lo": 19.0, "hi": 21.0, "estimate": True}


def test_lean_paris_keeps_the_hubs_only_without_a_computed_journey():
    hubs = {"Châtelet-les-Halles": {"walk": {"offpeak": {"min": {"mid": 30.0, "lo": 28.0, "hi": 32.0}}, "peak": None}, "bike": {"offpeak": None, "peak": None}}}
    door = {"offpeak": {"min": 31, "via": "5 min à pied, RER A Trappes"}, "peak": None}
    with_door = adapter.lean({"key": "a:1", "paris": {"complete": True, "hubs": hubs, "stations": [], "door": door}})["paris"]
    assert with_door == {"complete": True, "door": door}                                         # nothing of the journey is touched, nulls included
    assert adapter.lean({"key": "a:1", "paris": {"complete": True, "hubs": hubs, "stations": []}})["paris"] == {"complete": True, "hubs": hubs}
    assert adapter.lean({"key": "a:1", "paris": None})["paris"] is None


def test_strip_and_shape_are_inverse_of_each_other():
    ls = [{"a": 1, "b": None, "o": {"x": None, "y": 2, "deep": {"p": None}}, "paris": {"door": None}, "photos": []},
          {"a": None, "b": "t", "o": None, "extra": False, "paris": None, "photos": ["u"]}]
    shape = adapter.lean_shape(ls)
    assert shape == {"": ["a", "b", "o", "paris", "photos", "extra"], "o": ["x", "y", "deep"], "o.deep": ["p"]}
    assert [adapter.lean_strip(l) for l in ls] == [{"a": 1, "o": {"y": 2, "deep": {}}, "paris": {"door": None}, "photos": []}, {"b": "t", "extra": False, "photos": ["u"]}]


# ---- which flats wait for the second part
def L(key, **o):
    return {"key": key, "status": "active", "rent": 1500.0, "rent_cc": 1500.0, "rent_cc_estimate": None, "surface": 70.0, "rooms": 3, "furnished": False,
            "drive": {"mid": 20.0}, "dup_group": None, **o}


def test_surely_cut_reads_the_plain_cuts_like_the_page():
    cut = lambda *members, cuts=CUTS: adapter.surely_cut(list(members), cuts)      # noqa: E731
    assert not cut(L("a:1"))
    assert cut(L("a:1", furnished=True)) and not cut(L("a:1", furnished=None))
    assert cut(L("a:1", rent=2001.0, rent_cc=2001.0)) and not cut(L("a:1", rent=2000.0, rent_cc=2000.0))
    assert not cut(L("a:1", rent=2100.0, rent_cc=None, rent_cc_estimate=1990.0))          # a figure the page may take is under the bound
    assert not cut(L("a:1", rent=None, rent_cc=None))                                    # unknown never cuts
    assert cut(L("a:1", surface=64.9)) and not cut(L("a:1", surface=None)) and cut(L("a:1", rooms=2)) and not cut(L("a:1", rooms=None))
    assert cut(L("a:1", drive={"mid": 50.1})) and not cut(L("a:1", drive={"mid": 50.0}))      # within the margin: "trajet incertain", not a cut
    assert not cut(L("a:1", drive=None)) and not cut(L("a:1", drive={"mid": None}))
    # a flat published twice: the card shows one publication and fills its unknown fields from the other
    assert cut(L("a:1", surface=60.0), L("b:1", surface=None)) and not cut(L("a:1", surface=60.0), L("b:1", surface=66.0))
    assert cut(L("a:1", rent=2100.0, rent_cc=2100.0), L("b:1", rent=2200.0, rent_cc=2200.0)) and not cut(L("a:1", rent=2100.0, rent_cc=2100.0), L("b:1", rent=1900.0, rent_cc=1900.0))
    assert cut(L("a:1", furnished=True), L("b:1", furnished=None)) and not cut(L("a:1", furnished=True), L("b:1", furnished=False))
    assert not cut(L("a:1", drive={"mid": 60.0}), L("b:1", drive={"mid": None}))
    # a cut that is off, absent, or that the server cannot read never defers anything
    for cuts in ({}, {"rent": {"on": False, "max": 1000}}, {"rent": {"on": True}}, {"rent": {"on": 1, "max": 1000}}, {"rent": {"on": True, "max": "1000"}},
                 {"drive": {"on": True, "max": 10}}, {"furnished": True}, None):
        assert not cut(L("a:1", furnished=True), cuts=cuts)


def test_deferred_keys_are_whole_flats_nobody_sees_by_default():
    ls = [L("a:1"), L("a:2", status="removed"), L("a:3", furnished=True), L("a:4", rent=2500.0, rent_cc=2500.0),
          L("b:5", status="removed", dup_group="dup-1"), L("c:5", dup_group="dup-1"),                       # one publication still online: stays
          L("b:6", status="removed", dup_group="dup-2"), L("c:6", status="removed", dup_group="dup-2"),
          L("b:7", surface=50.0, dup_group="dup-3"), L("c:7", surface=52.0, dup_group="dup-3"), L("a:8", status="missing")]
    strict, loose = {"cuts": CUTS}, {"cuts": {**CUTS, "rent": {"on": True, "max": 3000}}}
    assert adapter.deferred_keys(ls, [strict, strict]) == {"a:2", "a:3", "a:4", "b:6", "c:6", "b:7", "c:7"}
    assert adapter.deferred_keys(ls, [strict, loose]) == {"a:2", "a:3", "b:6", "c:6", "b:7", "c:7"}        # one profile would see a:4
    assert adapter.deferred_keys(ls, None) == adapter.deferred_keys(ls, []) == {"a:2", "b:6", "c:6"}       # formulas unknown: the withdrawn flats only
    assert adapter.deferred_keys(ls, [strict, {"cuts": None}]) == {"a:2", "b:6", "c:6"}
    # a flat somebody starred, annotated or gave a status is never deferred, whichever publication carries it
    assert adapter.deferred_keys(ls, [strict], pinned={"a:2", "c:7", "a:1"}) == {"a:3", "a:4", "b:6", "c:6"}


def test_stored_formulas_and_stated_keys_read_without_writing(env):
    dash = env / "dashboard.db"
    assert userdb.stored_formulas(dash) is None and userdb.stated_keys(dash) == set() and not dash.exists()      # never creates the database
    userdb.put_settings(dash, FORMULA)
    assert userdb.stored_formulas(dash) == [FORMULA]                    # a profile without its own formula gets a copy of the shared one
    other = {**FORMULA, "cuts": {**CUTS, "rent": {"on": True, "max": 2600}}}
    userdb.put_formula(dash, "p2", other)
    assert userdb.stored_formulas(dash) == [FORMULA, other]
    userdb.set_favourite(dash, "p1", "inli", "i1", True); userdb.put_status(dash, "bienici", "b3", "visite"); userdb.add_note(dash, "p2", "pap", "x:y", "vu")
    assert userdb.stated_keys(dash) == {"inli:i1", "bienici:b3", "pap:x:y"}
    before = dash.stat().st_mtime_ns
    userdb.stored_formulas(dash); userdb.stated_keys(dash)
    assert dash.stat().st_mtime_ns == before


# ---- the endpoint
def test_first_part_is_lean_and_the_second_part_completes_it(env, tmp_path):
    fixture.build(env / "appart.db")
    userdb.put_settings(env / "dashboard.db", FORMULA)
    c = TestClient(create_app())
    p = parts(c)
    first, rest, legacy = p["first"], p["rest"], p["legacy"]
    assert first["v"] == adapter.LEAN_VERSION and first["count"] == len(legacy) == 48 and first["db"] == {"present": True, "error": None} and first["generated_at"]
    assert first["rest"]["count"] == len(rest) > 0 and len(first["listings"]) + len(rest) == 48
    assert {f"{l['source']}:{l['source_id']}" for l in first["listings"] + rest} == {l["key"] for l in legacy}
    for l in first["listings"] + rest:
        assert not no_null(l), no_null(l)
        assert "key" not in l and "slim" not in l and len(l["photos"]) <= 3 and set(l) <= set(first["shape"][""])
    by = {l["key"]: l for l in legacy}
    late = {f"{l['source']}:{l['source_id']}" for l in rest}
    assert all(by[k]["status"] == "removed" or by[k]["furnished"] is True or (by[k]["rent"] or 0) > 2000 or (by[k]["surface"] or 99) < 65 or (by[k]["rooms"] or 9) < 3
               or ((by[k]["drive"] or {}).get("mid") or 0) > 50 for k in late)
    assert sum(by[k]["status"] == "removed" for k in late) == sum(l["status"] == "removed" for l in legacy)      # every withdrawn flat waits
    assert "bienici:b1" not in late and "inli:i1" not in late                                                    # the duplicate pair stays whole
    out = node_check(tmp_path, {**p, "formulas": userdb.stored_formulas(env / "dashboard.db")})
    assert out["listings"] == 48 and out["rest"] == len(rest) and out["deferred"]["removed"] + out["deferred"]["cut"] > 0
    # compressed once, served as it is
    r = c.get("/api/listings", params={"v": adapter.LEAN_VERSION}, headers={"Accept-Encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and r.json()["rest"] == first["rest"]


def test_second_part_follows_its_first_part_and_says_when_it_is_stale(env, monkeypatch):
    from dash import app as app_module
    fixture.build(env / "appart.db")
    c = TestClient(create_app())
    first = c.get("/api/listings", params={"v": adapter.LEAN_VERSION}).json()
    tag = first["rest"]["tag"]
    assert c.get("/api/listings", params={"v": adapter.LEAN_VERSION, "part": "rest"}).json()["tag"] == tag                # without a tag: the current one
    assert c.get("/api/listings", params={"v": adapter.LEAN_VERSION, "part": "rest", "tag": "nope"}).status_code == 409
    assert c.get("/api/listings", params={"v": adapter.LEAN_VERSION, "part": "rest", "tag": "nope"}).json() == {"stale": True, "tag": tag}
    # the listings change: a new first part, a new tag; the second part of the page that loaded just before is still served
    monkeypatch.setattr(app_module, "CACHE_SECONDS", 0)
    conn = sqlite3.connect(env / "appart.db")
    conn.execute("UPDATE listings SET status='removed', removed_at='2026-11-16T10:00:00Z' WHERE source='bienici' AND source_id='b3'"); conn.commit(); conn.close()
    second = c.get("/api/listings", params={"v": adapter.LEAN_VERSION}).json()
    assert second["rest"]["tag"] != tag and second["rest"]["count"] == first["rest"]["count"] + 1
    old = c.get("/api/listings", params={"v": adapter.LEAN_VERSION, "part": "rest", "tag": tag})
    assert old.status_code == 200 and len(old.json()["listings"]) == first["rest"]["count"]
    # a flat somebody stars comes back to the first part at the next request (no reload of the listings needed)
    monkeypatch.setattr(app_module, "CACHE_SECONDS", 3600)
    userdb.set_favourite(env / "dashboard.db", "p1", "bienici", "b3", True)
    third = c.get("/api/listings", params={"v": adapter.LEAN_VERSION}).json()
    assert third["rest"]["count"] == first["rest"]["count"] and any(l["source_id"] == "b3" for l in third["listings"])
    assert third["generated_at"] == second["generated_at"]


def test_without_v_every_listing_comes_in_the_slim_shape_as_before(env):
    """A page loaded before the lean list (its script is still in the browser) and any other reader."""
    fixture.build(env / "appart.db")
    userdb.put_settings(env / "dashboard.db", FORMULA)
    c = TestClient(create_app())
    d = c.get("/api/listings").json()
    assert d["count"] == len(d["listings"]) == 48 and "v" not in d and "shape" not in d and "rest" not in d
    l = d["listings"][0]
    assert l["slim"] is True and l["key"] == f"{l['source']}:{l['source_id']}" and "removed_at" in l and l["paris"]["stations"] == []
    assert c.get("/api/listings", params={"v": 1}).json()["listings"] == d["listings"]
    assert c.get("/api/listings", headers={"Accept-Encoding": "gzip"}).headers["content-encoding"] == "gzip"


def test_hubs_part_holds_what_the_listings_left_out(env, monkeypatch):
    fixture.build(env / "appart.db")
    hubs = {"Châtelet-les-Halles": {"walk": {"offpeak": {"min": {"mid": 30.0, "lo": 28.0, "hi": 32.0}}, "peak": None}, "bike": {"offpeak": None, "peak": None}}}
    door = {"offpeak": {"min": 31, "via": "5 min à pied, RER A Trappes"}, "peak": None}
    real = adapter.slim

    def slim(d):
        out = real(d)
        if d["key"] == "bienici:b1":
            out["paris"] = {"complete": True, "hubs": hubs, "stations": [], "door": door}
        elif d["key"] == "bienici:b2":
            out["paris"] = {"complete": True, "hubs": hubs, "stations": []}
        return out
    monkeypatch.setattr(adapter, "slim", slim)
    c = TestClient(create_app())
    first = c.get("/api/listings", params={"v": adapter.LEAN_VERSION}).json()
    ls = {f"{l['source']}:{l['source_id']}": l for l in first["listings"]}
    assert first["hubs"] == "lazy" and ls["bienici:b1"]["paris"] == {"complete": True, "door": door} and ls["bienici:b2"]["paris"] == {"complete": True, "hubs": hubs}
    assert c.get("/api/listings", params={"v": adapter.LEAN_VERSION, "part": "hubs"}).json() == {"v": adapter.LEAN_VERSION, "part": "hubs", "hubs": {"bienici:b1": hubs}}


def test_empty_and_absent_databases_answer_the_lean_list_too(env):
    d = TestClient(create_app()).get("/api/listings", params={"v": adapter.LEAN_VERSION}).json()
    assert d["db"] == {"present": False, "error": None} and d["listings"] == [] and d["count"] == 0 and d["rest"] is None and d["hubs"] is None and d["v"] == adapter.LEAN_VERSION
    assert TestClient(create_app()).get("/api/listings", params={"v": adapter.LEAN_VERSION, "part": "rest"}).json()["listings"] == []


# ---- the real database: the budget, and the page's own code on the real answers
def test_real_database_first_payload_stays_small(tmp_path, monkeypatch):
    """The phone must not download the whole base before its first paint: the first answer of the lean list stays under
    FIRST_TOTAL gzipped AND under PER_LISTING per listing, with the formulas stored for the two profiles (a read-only
    copy of the real dashboard database). What belongs in the list: dash/adapter.py, "lean list"."""
    if not adapter.DEFAULT_DB.exists():
        pytest.skip("no real database")
    monkeypatch.delenv("APPART_DB", raising=False)
    dash = tmp_path / "dashboard.db"
    if adapter.DEFAULT_DASH_DB.exists():                     # never opened for writing: copied through a read-only connection
        src = sqlite3.connect(f"file:{adapter.DEFAULT_DASH_DB}?mode=ro", uri=True)
        dst = sqlite3.connect(dash)
        src.backup(dst); dst.close(); src.close()
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(dash))
    c = TestClient(create_app())
    p = parts(c)
    first, rest, legacy = p["first"], p["rest"], p["legacy"]
    if first["db"]["error"] or not legacy:
        pytest.skip("real database not readable right now")
    n, n_rest = len(first["listings"]), len(rest)
    size, size_rest, size_slim, size_hubs = gz(first), gz({"listings": rest}), gz({"listings": legacy}), gz({"hubs": p["hubs"]})
    print(f"\nreal database: {len(legacy)} listings. First payload: {n} listings, {size / 1e6:.3f} MB gzipped, {size / n:.0f} B per listing. "
          f"Second part: {n_rest} listings, {size_rest / 1e6:.3f} MB. Hubs on demand: {size_hubs / 1e6:.3f} MB. Slim list without v: {size_slim / 1e6:.2f} MB, {size_slim / len(legacy):.0f} B per listing.")
    lean_all = [adapter.lean(l) for l in legacy]
    whole = gz([adapter.lean_strip(l) for l in lean_all])
    cost = sorted(((whole - gz([adapter.lean_strip({k: v for k, v in l.items() if k != field}) for l in lean_all]), field) for field in first["shape"][""]), reverse=True)
    print("gzipped bytes per listing, by field (dropping each in turn): " + ", ".join(f"{f} {b / len(legacy):.0f}" for b, f in cost[:14]))
    assert size < FIRST_TOTAL, f"first payload {size} B gzipped"
    assert size / n < PER_LISTING, f"{size / n:.0f} B gzipped per listing in the first payload: which field grew? (see the list printed above)"
    assert not n_rest or size_rest / n_rest < PER_LISTING_REST
    assert size_slim / len(legacy) < PER_LISTING_SLIM
    # without any stored formula only the withdrawn flats wait: the per-listing budget holds all the same
    alone = [adapter.lean_strip(l) for l in lean_all if l["status"] != "removed"]
    assert gz(alone) / max(1, len(alone)) < PER_LISTING
    out = node_check(tmp_path, {**p, "formulas": userdb.stored_formulas(dash)})
    print(f"page check: {out['groups']} flats, second part: {out['deferred']['removed']} withdrawn, {out['deferred']['cut']} excluded by every profile's cuts; trimmed {out['trimmed']}")
    assert out["listings"] == len(legacy)
