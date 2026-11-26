"""The capture configuration (dash/capture_config.py, GET api/capture/config) and the site `pap` added through it."""
import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dash import capture, capture_config  # noqa: E402
from dash.app import create_app  # noqa: E402

SHIPPED = Path(capture_config.__file__).with_name("capture_config.json")
PAP_SEARCH = "https://www.pap.fr/annonce/location-appartement-maison-vide-ville-inventee-78-g111g222-a-partir-du-3-pieces-entre-1000-et-2000-euros"
PAP_AD = "https://www.pap.fr/annonces/appartement-ville-inventee-78300-r451234567"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    monkeypatch.setenv("APPART_CAPTURES_DIR", str(tmp_path / "captures"))
    monkeypatch.setattr(capture, "_listings_cache", {"at": 0.0, "key": None, "items": []})
    served = tmp_path / "capture_config.json"
    shutil.copy(SHIPPED, served)
    monkeypatch.setenv("APPART_CAPTURE_CONFIG", str(served))
    monkeypatch.setattr(capture_config, "CHECK_SECONDS", 0.0)
    capture_config.reset()
    yield tmp_path
    capture_config.reset()


@pytest.fixture
def client(env):
    return TestClient(create_app())


def rewrite(env, change):
    """Changes the served file as an editor would (new content, new date)."""
    path = env / "capture_config.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        doc = {}
    out = change(doc)
    path.write_text(out if isinstance(out, str) else json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))       # whatever the clock's resolution
    return doc


def invented(**over):
    site = {"id": "testimmo", "label": "TestImmo", "validated": True, "domain": "annonces-test.example", "hosts": ["www.annonces-test.example"],
            "matches": ["https://www.annonces-test.example/*"], "ad_paths": [{"re": r"^/bien/[a-z0-9-]+-(x\d{4,})/?$", "flags": "i", "group": 1}],
            "search_paths": [{"re": "^/chercher(?:/|$)", "flags": "i"}], "private_paths": [{"re": "^/client/", "flags": "i"}],
            "pagination": {"mode": "scroll", "quiet_steps": 3}, "photos": {"hosts": ["img.annonces-test.example"]}}
    site.update(over)
    return site


def payload(url, page_type="ad", **over):
    p = {"v": 1, "url": url, "title": "Page inventée", "captured_at": "2026-11-16T10:00:00.000Z", "page_type": page_type, "content_hash": "0123456789abcdef",
         "json": [], "text": "Texte inventé", "images": [], "html": "<main></main>", "meta": {}}
    p.update(over)
    return p


def test_shipped_file_is_valid_and_round_trips():
    text = SHIPPED.read_text(encoding="utf-8")
    raw, model = capture_config.parse(text)
    assert list(raw) == ["config_version", "schema", "updated_at", "min_ext", "limits", "defaults", "sites"]
    assert [s.id for s in model.sites] == ["leboncoin", "seloger", "pap"]
    # the model keeps everything the file says: dumping it and parsing it again gives the same document
    dumped = model.model_dump(by_alias=True, exclude_unset=True)
    assert dumped == raw
    again_raw, again = capture_config.parse(json.dumps(dumped))
    assert again == model and again_raw == raw
    assert json.loads(json.dumps(raw, ensure_ascii=False)) == raw and len(text.encode()) < capture_config.MAX_BYTES
    # data only
    assert not any(w in text for w in ("function", "=>", "javascript:", "<script"))
    pap = next(s for s in model.sites if s.id == "pap")
    assert pap.validated is True and pap.pagination.mode == "scroll" and pap.walk.can_complete is True      # validated on the real walk of 2026-11-17
    assert pap.pagination.path_pages.canonical == "/annonce/" and pap.cards.batch.attr == "data-infinite-scroll"
    assert pap.photos.hosts == ["cdn.pap.fr"] and pap.hosts == ["www.pap.fr"] and pap.matches == ["https://www.pap.fr/*"]
    for s in model.sites:
        if s.id != "pap":
            assert s.validated and s.pagination.mode == "param" and s.pagination.param == "page"


def as_served(doc: dict, allowed=()) -> dict:
    """The file as GET api/capture/config serves it: per site, `autopilot.allowed` (docs/ARCHITECTURE.md §11)."""
    doc = json.loads(json.dumps(doc))
    for site in doc["sites"]:
        site["autopilot"] = {**(site.get("autopilot") or {}), "allowed": site["id"] in allowed}
        site["autopilot"].pop("start_search_buy", None)       # served as `start_search` to a household that buys only
    return doc


def test_config_endpoint_serves_the_file(client):
    r = client.get("/api/capture/config")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store" and r.headers["content-type"].startswith("application/json")
    assert r.json() == as_served(json.loads(SHIPPED.read_text(encoding="utf-8")))
    s = client.get("/api/capture/status").json()
    assert s["config"] == {"config_version": r.json()["config_version"], "updated_at": r.json()["updated_at"], "min_ext": "0.5.0", "source": "file", "error": None}
    assert s["sites"] == ["leboncoin.fr", "pap.fr", "seloger.com"]


def test_hot_reload_a_site_added_to_the_file_is_served_and_accepted_without_restart(client, env):
    url = "https://www.annonces-test.example/bien/maison-x12345"
    assert client.post("/api/capture", json=payload(url)).status_code == 422
    assert client.get("/api/capture/todo?site=testimmo").status_code == 422

    def add(doc):
        doc["config_version"] += 1
        doc["sites"].append(invented())
    doc = rewrite(env, add)
    served = client.get("/api/capture/config").json()
    assert served == as_served(doc) and served["sites"][-1]["id"] == "testimmo"
    r = client.post("/api/capture", json=payload(url))
    assert r.status_code == 200 and r.json()["ok"]
    (row,) = capture.pending()
    assert (row["site"], row["page_type"], row["external_id"]) == ("testimmo", "ad", "x12345")
    assert client.post("/api/capture", json=payload("https://www.annonces-test.example/client/dossier", "search")).status_code == 422   # its own private path
    assert client.get("/api/capture/todo?site=testimmo").status_code == 200
    assert "testimmo" in client.get("/api/capture/walks").json()["sites"]
    # a rule corrected in the file applies at once
    rewrite(env, lambda d: d["sites"][-1].update(ad_paths=[{"re": r"^/logement/(\d{5,})$", "group": 1}]))
    client.post("/api/capture", json=payload("https://www.annonces-test.example/logement/778899", content_hash="b" * 16))
    assert {r_["external_id"] for r_ in capture.pending()} == {"x12345", "778899"}
    # the site removed again: refused again
    rewrite(env, lambda d: d["sites"].pop())
    assert client.post("/api/capture", json=payload(url, content_hash="c" * 16)).status_code == 422


@pytest.mark.parametrize("change", [
    lambda d: "{ not json",
    lambda d: d.update(schema=2),
    lambda d: d["sites"][0]["ad_paths"][0].update(re="("),
    lambda d: d["sites"][0]["ad_paths"][0].update(re=r"(a)\1"),
    lambda d: d["sites"][0]["ad_paths"][0].update(flags="g"),
    lambda d: d["sites"][2].update(hosts=["www.autre.example"]),
    lambda d: d["sites"][2].update(matches=["https://*/*"]),
    lambda d: d["sites"].append(dict(d["sites"][2], id="pap2")),
    lambda d: d["limits"].update(payload=10**9),
    lambda d: d["sites"][2]["pagination"].update(mode="click"),
    lambda d: d["sites"][0]["pagination"].update(param=None),
    lambda d: d["sites"][2].update(surprise=1),
    lambda d: d["defaults"]["autopilot"].update(intervalS=1),
    lambda d: d["sites"][2]["photos"].update(max_per_ad=31),
])
def test_an_invalid_file_is_not_served_the_last_valid_one_stays(client, env, change):
    before = client.get("/api/capture/config").json()
    rewrite(env, change)
    assert client.get("/api/capture/config").json() == before
    s = client.get("/api/capture/status").json()["config"]
    assert s["error"] and s["error"].startswith("capture_config.json: ") and s["config_version"] == before["config_version"]
    assert client.post("/api/capture", json=payload(PAP_AD)).status_code == 200                # the sites in force are still accepted
    rewrite(env, lambda d: SHIPPED.read_text(encoding="utf-8"))
    assert client.get("/api/capture/status").json()["config"]["error"] is None


def test_no_valid_file_at_all_the_shipped_copy_is_used(client, env):
    (env / "capture_config.json").write_text("nope")
    capture_config.reset()
    assert client.get("/api/capture/config").json() == as_served(json.loads(SHIPPED.read_text(encoding="utf-8")))
    assert client.get("/api/capture/status").json()["config"]["source"] == "shipped"


def test_autopilot_allowed_follows_the_household_autopilot_sites(client, authkit):
    """§11: `autopilot.allowed` is true only for the sites of the household's `capture.autopilot_sites`."""
    authkit.configure(extra='[household.capture]\nautopilot_sites = ["pap"]\n')
    served = client.get("/api/capture/config").json()
    assert {s["id"]: s["autopilot"]["allowed"] for s in served["sites"]} == {"leboncoin": False, "pap": True, "seloger": False}
    assert served == as_served(json.loads(SHIPPED.read_text(encoding="utf-8")), {"pap"})


def test_pap_is_accepted_everywhere_captures_photos_walks_gone_todo(client, env):
    r = client.post("/api/capture", json=payload(PAP_AD + "?utm_source=x"))
    assert r.status_code == 200
    s = client.post("/api/capture", json=payload(PAP_SEARCH, "search", content_hash="a" * 16, cards=[{"id": "r451234567", "href": PAP_AD, "text": "x", "images": []}]))
    assert s.status_code == 200
    got = {(r_["site"], r_["page_type"], r_["external_id"]) for r_ in capture.pending()}
    assert got == {("pap", "ad", "r451234567"), ("pap", "search", None)}
    for private in ("/mon-compte", "/espace-proprietaire/x", "/utilisateur/alertes", "/messagerie/1", "/annonceur/x"):
        assert client.post("/api/capture", json=payload("https://www.pap.fr" + private)).status_code == 422, private
    assert client.post("/api/capture", json=payload("http://www.pap.fr/annonces/a-r451234567")).status_code == 422
    assert client.post("/api/capture", json=payload("https://www.pap.fr.evil.example/annonces/a-r451234567")).status_code == 422
    # photos: known-check and upload under photos/pap/r<digits>/
    assert client.post("/api/capture/photos/known", json={"site": "pap", "items": [{"external_id": "r451234567", "url": "https://cdn.pap.fr/photos/a/1.jpg"}]}).json()["known"] == [False]
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (10, 120, 200)).save(buf, "JPEG")
    up = client.post("/api/capture/photo", params={"site": "pap", "external_id": "r451234567", "url": "https://cdn.pap.fr/photos/a/1.jpg", "order": "0", "kind": "gallery"},
                     content=buf.getvalue(), headers={"content-type": "image/jpeg"})
    assert up.status_code == 200 and (env / "captures" / "photos" / "pap" / "r451234567" / "index.json").exists()
    # gone, todo, walks, status
    g = client.post("/api/capture/gone", json={"site": "pap", "external_id": "r451234567", "path": "/annonces/appartement-ville-inventee-78300-r451234567",
                                               "state": "gone", "evidence": "http-404", "status": 404, "title": "x", "at": "2026-11-16T10:00:00.000Z", "by": "user"})
    assert g.status_code == 200, g.text
    assert client.get("/api/capture/todo?site=pap").status_code == 200
    assert client.get("/api/capture/walks?site=pap").json()["sites"]["pap"]["walks"] == []
    assert client.post("/api/capture/event", json={"site": "pap", "kind": "unmatched-page", "path": "/x"}).status_code == 200


def scroll_walk(client, url, site, sig, ads=("x1001", "x1002", "x1003"), **over):
    """A scroll walk as the extension reports it: ONE page view, its last cumulative capture, the ads seen."""
    first = client.post("/api/capture", json=payload(url, "search", content_hash="1" * 16, seq=0)).json()["id"]
    last = client.post("/api/capture", json=payload(url, "search", content_hash="2" * 16, seq=1, supersedes=first)).json()["id"]
    w = {"id": "w2abcdef-00112233", "site": site, "signature": sig, "url": url, "started_at": "2026-11-16T10:00:00.000Z", "ended_at": "2026-11-16T10:02:00.000Z",
         "first_page": 1, "end": "end", "complete": True, "why": None, "site_total": None, "mode": "scroll", "scroll": {"end": "quiet", "steps": 9, "cards": len(ads)},
         "pages": [{"page": 1, "capture_id": last, "ads": list(ads)}], "extension_version": "0.5.0"}
    w.update(over)
    return w, first, last


def walk_row(env):
    conn = capture.connect(env / "dashboard.db")
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM capture_walks ORDER BY rowid")]
    finally:
        conn.close()


def test_scroll_walk_complete_only_on_a_validated_scroll_site_with_its_last_capture(client, env):
    rewrite(env, lambda d: d["sites"].append(invented()))
    url, sig = "https://www.annonces-test.example/chercher/location?ville=a", "testimmo /chercher/location?ville=a"
    w, first, last = scroll_walk(client, url, "testimmo", sig)
    r = client.post("/api/capture/walk", json=w).json()
    assert (r["complete"], r["why"]) == (True, None)
    (row,) = walk_row(env)
    assert (row["mode"], row["complete"], row["n_pages"], row["n_ads"], row["ended_by"]) == ("scroll", 1, 1, 3, "end")
    assert client.get("/api/capture/walks?site=testimmo").json()["sites"]["testimmo"]["last_complete"]["mode"] == "scroll"
    # naming a superseded (not the last cumulative) capture: refused as complete
    w2 = dict(w, id="w3abcdef-00112233", pages=[{"page": 1, "capture_id": first, "ads": ["x1001"]}])
    assert client.post("/api/capture/walk", json=w2).json() == {"ok": True, "id": "w3abcdef-00112233", "complete": False, "why": "serveur : une page sans capture reçue par ce serveur",
                                                               "duplicate": False, "replaced": False}
    # more than one view, a cut scroll, an unknown mode
    w3 = dict(w, id="w4abcdef-00112233", pages=w["pages"] + [{"page": 2, "capture_id": last, "ads": ["x1009"]}])
    assert client.post("/api/capture/walk", json=w3).json()["why"] == "serveur : parcours par défilement : une seule vue attendue"
    w4 = dict(w, id="w5abcdef-00112233", end="scroll-cap", complete=False, why="stopped:scroll-cap")
    assert client.post("/api/capture/walk", json=w4).json()["complete"] is False
    assert client.post("/api/capture/walk", json=dict(w, id="w6abcdef-00112233", mode="click")).status_code == 422
    # a "param" walk claimed on a scroll site (or the reverse) is not complete
    w5 = dict(w, id="w7abcdef-00112233", mode="param")
    assert client.post("/api/capture/walk", json=w5).json()["why"] == "serveur : mode de parcours inattendu pour ce site"
    rewrite(env, lambda d: d["sites"][-1].update(pagination={"mode": "param", "param": "p"}))
    w6 = dict(w, id="w8abcdef-00112233")
    assert client.post("/api/capture/walk", json=w6).json()["why"] == "serveur : mode de parcours inattendu pour ce site"


def paged_walk(client, n_pages=3, **over):
    """A walk of pap's search as extension 0.5.1 makes it: page after page through the page's own links."""
    pages = []
    for n in range(1, n_pages + 1):
        url = PAP_SEARCH + (f"-{n}" if n > 1 else "")
        cid = client.post("/api/capture", json=payload(url, "search", content_hash=f"{n:016x}")).json()["id"]
        pages.append({"page": n, "capture_id": cid, "ads": [f"r45123456{n}", f"r45123457{n}"]})
    w = {"id": "w2abcdef-00112233", "site": "pap", "signature": "pap " + PAP_SEARCH.split("pap.fr", 1)[1] + "?", "url": PAP_SEARCH,
         "started_at": "2026-11-17T10:00:00.000Z", "ended_at": "2026-11-17T10:03:00.000Z", "first_page": 1, "end": "end", "complete": True, "why": None,
         "site_total": None, "pages": pages, "extension_version": "0.5.1"}
    w.update(over)
    return w


def test_a_walk_of_a_site_whose_rules_are_not_validated_is_never_complete(client, env):
    for n in (2, 7):                                         # the numbered and the widened addresses are searches of pap
        assert client.post("/api/capture", json=payload(PAP_SEARCH.replace("/annonce/", "/proximite/" if n == 7 else "/annonce/") + f"-{n}", "search",
                                                        content_hash=f"{n:x}" * 16)).status_code == 200
    rewrite(env, lambda d: (d["sites"][2].update(validated=False), d["sites"][2]["walk"].update(can_complete=False)))      # as pap was until config v5
    r = client.post("/api/capture/walk", json=paged_walk(client)).json()
    assert (r["complete"], r["why"]) == (False, "serveur : règles du site non validées")
    # what the extension itself sends for such a site: not complete, why "unvalidated"
    unv = paged_walk(client, id="w7abcdef-00112233", complete=False, why="unvalidated")
    assert client.post("/api/capture/walk", json=unv).json()["complete"] is False
    cut = paged_walk(client, id="w6abcdef-00112233", complete=False, why="stopped:challenge", end="challenge")
    client.post("/api/capture/walk", json=cut)
    assert capture.reevaluate_walk("w7abcdef-00112233") == {"ok": True, "complete": False, "changed": False, "why": "serveur : règles du site non validées"}
    row = walk_row(env)[0]
    assert (row["site"], row["mode"], row["complete"], row["n_pages"], row["n_ads"]) == ("pap", None, 0, 3, 6)
    # the day the rules are validated in the file, the next walk counts; a scroll walk claimed on that site does not
    rewrite(env, lambda d: (d["sites"][2].update(validated=True), d["sites"][2]["walk"].update(can_complete=True)))
    assert client.post("/api/capture/walk", json=paged_walk(client, id="w9abcdef-00112233")).json()["complete"] is True
    # the walks made while the rules were not validated can be re-evaluated: complete when everything else holds
    assert capture.reevaluate_walk("w7abcdef-00112233") == {"ok": True, "complete": True, "changed": True}
    assert capture.reevaluate_walk("w2abcdef-00112233") == {"ok": True, "complete": True, "changed": True}
    assert capture.reevaluate_walk("w7abcdef-00112233") == {"ok": True, "complete": True, "changed": False}
    assert capture.reevaluate_walk("w6abcdef-00112233") == {"ok": True, "complete": False, "changed": False, "why": "stopped:challenge"}      # cut for another reason: never
    assert capture.reevaluate_walk("w0000000-00000000") == {"ok": False, "why": "parcours inconnu"}
    rows_ = {r_["id"]: (r_["complete"], r_["why"]) for r_ in walk_row(env)}
    assert rows_["w7abcdef-00112233"] == (1, None) and rows_["w6abcdef-00112233"][0] == 0
    sw, _, _ = scroll_walk(client, PAP_SEARCH + "?a=1", "pap", "pap " + PAP_SEARCH.split("pap.fr", 1)[1] + "?", ads=("r451234567",), id="w8abcdef-00112233")
    assert client.post("/api/capture/walk", json=sw).json()["why"] == "serveur : mode de parcours inattendu pour ce site"
    assert capture_config.get().can_complete == {"leboncoin": True, "seloger": True, "pap": True}
    assert capture_config.get().modes == {"leboncoin": "param", "seloger": "param", "pap": "param"}


# ---- 0.5.2: which search to walk, redirected ads --------------------------------------------------------------------
LBC_SEARCH = "https://www.leboncoin.fr/recherche?category=10&locations=r_12"


def lbc_walk(client, **over):
    pages = []
    for n in (1, 2):
        cid = client.post("/api/capture", json=payload(LBC_SEARCH + (f"&page={n}" if n > 1 else ""), "search", content_hash=f"{n:016x}")).json()["id"]
        pages.append({"page": n, "capture_id": cid, "ads": [f"29000000{n}1"]})
    w = {"id": "w1abcdef-00112233", "site": "leboncoin", "signature": "leboncoin /recherche?category=10&locations=r_12", "url": LBC_SEARCH,
         "started_at": "2026-11-12T10:00:00.000Z", "ended_at": "2026-11-12T10:03:00.000Z", "first_page": 1, "end": "end", "complete": True, "why": None,
         "site_total": 2, "pages": pages, "extension_version": "0.5.2"}
    w.update(over)
    return w


def test_the_server_names_the_search_to_walk_per_site(client, env):
    start = client.get("/api/capture/walks").json()["start"]
    assert set(start) == {"leboncoin", "seloger", "pap"}
    assert start["leboncoin"] == {"start_url": None, "origin": None, "pinned_at": None, "last_complete_at": None, "last_complete_pages": None,
                                  "last_complete_ads": None, "due": True, "due_hours": 20.0}
    # pap: the search declared in the configuration (a neutral example in the shipped file), until a walk or a pin says otherwise
    assert start["pap"]["origin"] == "config" and start["pap"]["start_url"].startswith("https://www.pap.fr/annonce/location-") and start["pap"]["due"] is True
    # an incomplete walk changes nothing; a complete one names the search, and is not due for 20 h
    assert client.post("/api/capture/walk", json=lbc_walk(client, id="w0abcdef-00112233", end="run-cap", complete=False, why="stopped:run-cap")).json()["complete"] is False
    assert client.get("/api/capture/walks?site=leboncoin").json()["start"]["leboncoin"]["start_url"] is None
    assert client.post("/api/capture/walk", json=lbc_walk(client)).json()["complete"] is True
    s = client.get("/api/capture/walks?site=leboncoin").json()["start"]
    assert set(s) == {"leboncoin"} and (s["leboncoin"]["start_url"], s["leboncoin"]["origin"], s["leboncoin"]["due"]) == (LBC_SEARCH, "last-complete", False)
    assert (s["leboncoin"]["last_complete_pages"], s["leboncoin"]["last_complete_ads"]) == (2, 2) and s["leboncoin"]["last_complete_at"]
    # ... and due once it is older than the configured delay
    conn = capture.connect(env / "dashboard.db")
    with conn:
        conn.execute("UPDATE capture_walks SET received_at='2026-11-01T00:00:00Z' WHERE complete=1")
    conn.close()
    assert client.get("/api/capture/walks").json()["start"]["leboncoin"]["due"] is True
    rewrite(env, lambda d: d["sites"][0].update(walk={"due_hours": 720}))          # a delay of its own for that site: 30 days
    assert client.get("/api/capture/walks").json()["start"]["leboncoin"] | {"last_complete_at": None} == {
        "start_url": LBC_SEARCH, "origin": "last-complete", "pinned_at": None, "last_complete_at": None, "last_complete_pages": 2, "last_complete_ads": 2,
        "due": False, "due_hours": 720.0}


def test_todo_waits_for_the_backend_once_an_ad_was_reported_gone_or_redirected(client, env):
    import fixture
    import sqlite3 as sq
    fixture.build(env / "appart.db")
    conn = sq.connect(env / "appart.db")
    (lid,) = conn.execute("SELECT id FROM listings WHERE status='active' ORDER BY id LIMIT 1").fetchone()
    conn.execute("UPDATE listings SET source='pap', source_id='r451234567', url=?, detail_fetched_at=NULL WHERE id=?", (PAP_AD, lid))
    conn.commit(); conn.close()
    capture._listings_cache.update(at=0.0, key=None)
    item = lambda: next(it for it in client.get("/api/capture/todo?site=pap").json()["items"] if it["url"] == PAP_AD)
    assert item()["captured_at"] is None
    capture.store_gone(gone_body(to_kind="other"))                       # landed on something that is not a list: nothing is known
    assert item()["captured_at"] is None
    capture.store_gone(gone_body(at="2026-11-17T11:00:00.000Z"), now=capture._now() + __import__("datetime").timedelta(hours=13))
    assert item()["captured_at"] is not None                             # redirected to a list just now: not proposed again for 12 h
    conn = capture.connect(env / "dashboard.db")
    with conn:
        conn.execute("UPDATE capture_gone SET received_at=? WHERE to_kind='search'", (capture._iso(capture._now() - __import__("datetime").timedelta(hours=13)),))
    conn.close()
    assert item()["captured_at"] is None                                 # 13 h later: to open again (a second redirect confirms)
    capture.store_gone({"site": "pap", "external_id": "r451234567", "path": "/annonces/appartement-ville-inventee-78300-r451234567", "state": "gone",
                        "evidence": "http-410", "status": 410, "title": "x", "at": "2026-11-17T12:00:00.000Z", "by": "user"})
    assert item()["captured_at"] is not None                             # gone for sure: dropped from what is to open at once

def test_the_owner_pins_the_search_to_walk(client, env):
    other = "https://www.leboncoin.fr/recherche?category=10&locations=Poissy_78300"
    r = client.post("/api/capture/walk-start", json={"site": "leboncoin", "url": other})
    assert r.status_code == 200 and r.json()["start"]["start_url"] == other and r.json()["start"]["origin"] == "pinned" and r.json()["start"]["pinned_at"]
    client.post("/api/capture/walk", json=lbc_walk(client))                      # a complete walk of ANOTHER search: the pin stays
    s = client.get("/api/capture/walks").json()["start"]["leboncoin"]
    assert (s["start_url"], s["origin"], s["due"]) == (other, "pinned", False)
    for bad in ({"site": "leboncoin", "url": "https://www.leboncoin.fr/ad/locations/2912345678"}, {"site": "leboncoin", "url": "https://www.leboncoin.fr/compte/x"},
                {"site": "leboncoin", "url": "https://www.seloger.com/classified-search"}, {"site": "leboncoin", "url": "http://www.leboncoin.fr/recherche"},
                {"site": "bienici", "url": other}, {"site": "leboncoin", "url": 3}, {"site": "leboncoin", "url": "https://www.leboncoin.fr/"}):
        assert client.post("/api/capture/walk-start", json=bad).status_code == 422, bad
    assert client.post("/api/capture/walk-start", json={"site": "pap", "url": PAP_SEARCH + "-3"}).status_code == 200
    r = client.post("/api/capture/walk-start", json={"site": "leboncoin", "url": None})        # unpinned: back to the last complete walk
    assert r.json()["start"]["origin"] == "last-complete" and r.json()["start"]["start_url"] == LBC_SEARCH


def gone_body(**over):
    g = {"site": "pap", "external_id": "r451234567", "path": "/annonces/appartement-ville-inventee-78300-r451234567", "state": "unknown", "evidence": "redirect",
         "status": 0, "title": "Locations Ville inventée", "to": "/annonce/locations-ville-inventee-95-g43636?x=1", "to_kind": "search", "context": "Liste inventée",
         "at": "2026-11-17T10:00:00.000Z", "by": "user"}
    g.update(over)
    return g


def test_a_redirected_ad_is_stored_with_what_its_landing_page_is_and_asked_again_after_12_hours(client, env):
    from datetime import datetime, timedelta, timezone
    r = client.post("/api/capture/gone", json=gone_body())
    assert r.status_code == 200 and r.json()["duplicate"] is False
    conn = capture.connect(env / "dashboard.db")
    row = dict(conn.execute("SELECT * FROM capture_gone").fetchone())
    conn.close()
    assert (row["state"], row["evidence"], row["to_path"], row["to_kind"], row["context"]) == ("unknown", "redirect", "/annonce/locations-ville-inventee-95-g43636", "search", "Liste inventée")
    assert client.post("/api/capture/gone", json=gone_body()).json()["duplicate"] is True             # the same again at once: not stored twice
    t0 = datetime.now(timezone.utc)
    assert capture.store_gone(gone_body(), now=t0 + timedelta(hours=11))["duplicate"] is True
    assert capture.store_gone(gone_body(), now=t0 + timedelta(hours=12))["duplicate"] is False        # 12 h later: a second piece of evidence
    assert capture.store_gone(gone_body(external_id="r451234568", path="/annonces/a-r451234568", to_kind="evil"))["duplicate"] is False
    conn = capture.connect(env / "dashboard.db")
    assert [r_["to_kind"] for r_ in conn.execute("SELECT to_kind FROM capture_gone ORDER BY id")] == ["search", "search", None]
    conn.close()


def test_the_out_of_criteria_default_is_a_key_the_document_may_carry_053(client, env):
    """extension 0.5.3: `autopilot.outOfCriteria` (defaults and per site) — a boolean, served as written; absent = no."""
    raw = json.loads(SHIPPED.read_text(encoding="utf-8"))
    assert "outOfCriteria" not in raw["defaults"]["autopilot"]              # the shipped file leaves the built-in default (no)
    raw["defaults"]["autopilot"]["outOfCriteria"] = False
    raw["sites"][1].setdefault("autopilot", {})["outOfCriteria"] = True
    raw["config_version"] += 1
    _, model = capture_config.parse(json.dumps(raw))
    assert model.defaults.autopilot.outOfCriteria is False and model.sites[1].autopilot.outOfCriteria is True and model.sites[0].autopilot.outOfCriteria is None
    assert model.model_dump(by_alias=True, exclude_unset=True) == raw
    raw["defaults"]["autopilot"]["outOfCriteria"] = "oui"
    with pytest.raises(ValueError):
        capture_config.parse(json.dumps(raw))
