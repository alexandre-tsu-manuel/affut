"""api/dups/*: the queue of duplicate pairs to review and the decisions (dash/dups.py over appart.dupreview).
`build_cases` is also the fixture of the browser check (tests/browser_check_dups.py)."""
import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tests"))

import fixture  # noqa: E402
from dash.app import create_app  # noqa: E402

DESC_D = ("Au cœur du quartier des Blanches, appartement traversant de trois pièces au deuxième étage avec ascenseur : entrée avec "
          "placard, séjour lumineux ouvrant sur un balcon filant, cuisine séparée aménagée, deux chambres dont une avec dressing, "
          "salle de bains avec fenêtre et toilettes indépendantes. Cave en sous-sol, local à vélos, gardien sur place.")
DESC_D2 = DESC_D + " Visite <b>virtuelle</b> possible & <script>alert('x')</script> sur demande."
DESC_G = ("Résidence récente proche de la gare, bel appartement de quatre pièces en étage élevé : vaste pièce de vie exposée sud avec "
          "loggia, cuisine ouverte équipée, trois chambres avec rangements, salle d'eau et salle de bains, deux places de stationnement "
          "en sous-sol. Chauffage collectif, fibre, espaces verts entretenus, écoles et commerces à deux pas.")
DESC_G3 = DESC_G + " Libre de suite."
OTHER = ("Maison de ville rénovée avec jardin clos exposé plein sud, garage, buanderie, grande pièce de vie avec poêle à bois, cuisine "
         "ouverte équipée, suite parentale sous les toits, deux chambres d'enfants et bureau, proche du marché couvert.")
HASHES = ["0f0f0f0f0f0f0f0f", "f0f0f0f00f0f0f0f", "00ff00ff00ff00ff", "ffff0000ffff0000", "aaaa5555aaaa5555", "123456789abcdef0",
          "fedcba9876543210", "0123456776543210", "c3c3c3c33c3c3c3c", "55aa55aa33cc33cc"]
PICS = ("icon-512.png", "icon-maskable-512.png", "icon-192.png", "apple-touch-icon-180.png")


def build_cases(path, photos_base: str | None = None) -> dict:
    """The usual fixture plus hand-made pairs, grouped by the real backend rule. Returns {name: "source:source_id"}.
    - d1 / d2: grouped on a very similar description only (uncertain)
    - n1 / n2: same commune, surface, floor and rent, nothing else in common (near miss, two cards)
    - p1 / p2: two photos in common of three (probable)
    - g1 = g2 (same reference, sure) and g3 tied to them by its description (uncertain, a group of three)
    - m1 / m2: two e-mail placeholders of one flat (near miss)"""
    fixture.build(path, photos_base=photos_base)
    from appart.db import connect
    from appart.features import dedup
    conn = connect(path)
    base = photos_base or "https://img.example.org/"
    keys = {}

    def add(name, source, sid, city, cp, insee, rent, surface, rooms, *, floor=None, desc=None, photos=(), hashes=(), title=None, **extra):
        rec = dict(source=source, source_id=sid, url=f"https://example.org/{source}/{sid}", title=title or f"Appartement {rooms} pièces {surface:.0f} m²",
                   rent_cc=rent, surface=surface, rooms=rooms, city=city, postal_code=cp, insee=insee, floor=floor, description=desc,
                   photos=json.dumps([base + p for p in photos]), status="active", first_seen_at="2026-11-10T08:00:00Z",
                   last_seen_at="2026-11-12T08:00:00Z", updated_at="2026-11-10T08:00:00Z", lat=48.93, lon=2.17, geo_precision_m=300, **extra)
        cur = conn.execute(f"INSERT INTO listings({', '.join(rec)}) VALUES ({', '.join('?' * len(rec))})", list(rec.values()))
        lid = cur.lastrowid
        feat = fixture.features(48.93, 2.17, 300, "blurred", 0.6, 1.2, 12)
        conn.execute("INSERT INTO features(listing_id, computed_at, rules_version, data) VALUES (?, '2026-11-12T08:00:00Z', 1, ?)",
                     (lid, json.dumps(feat, ensure_ascii=False)))
        conn.executemany("INSERT INTO photo_hashes(listing_id, idx, url, phash, hashed_at) VALUES (?,?,?,?,'2026-11-12T08:00:00Z')",
                         [(lid, n, base + p, hx) for n, (p, hx) in enumerate(zip(photos, hashes))])
        keys[name] = f"{source}:{sid}"
        return lid

    H = HASHES
    add("d1", "bienici", "d1", "Trappes", "78190", "78621", 1480, 68, 3, floor=2, desc=DESC_D, photos=PICS[:3], hashes=H[:3],
        agency_name="Agence du Parc", reference="LOC-4471")
    add("d2", "seloger", "d2", "Trappes", "78190", "78621", 1495, 68.2, 3, floor=2, desc=DESC_D2, agency_name="Agence du Parc",
        thumbnail_url=base + PICS[2])
    add("n1", "bienici", "n1", "Guyancourt", "78280", "78297", 1510, 71, 3, floor=1, desc=OTHER, photos=PICS[1:3], hashes=H[3:5],
        title="Appartement témoin Seine 3 pièces")
    add("n2", "leboncoin", "n2", "Guyancourt", "78280", "78297", 1510, 71.2, 3, desc="Particulier loue trois pièces refait à neuf.",
        thumbnail_url=base + PICS[0], title="Trois pièces témoin Seine")
    add("p1", "inli", "p1", "Argenteuil", "95100", "95018", 1300, 90, 4, photos=PICS[:3], hashes=[H[5], H[6], H[7]])
    add("p2", "jinka", "p2", "Argenteuil", "95100", "95018", 1350, 90, 4, photos=(PICS[3], PICS[1], PICS[0]), hashes=[H[8], H[6], H[5]])
    add("g1", "bienici", "g1", "Bezons", "95870", "95063", 1620, 84, 4, floor=5, desc=DESC_G, photos=PICS[:2], hashes=[H[8], H[9]], reference="PRG-778899")
    add("g2", "jinka", "g2", "Bezons", "95870", "95063", 1650, 84, 4, reference="PRG-778899")
    add("g3", "seloger", "g3", "Bezons", "95870", "95063", 1650, 84.3, 4, floor=5, desc=DESC_G3)
    add("m1", "seloger", "img-40086215-d207-448d-8d91-0e74d62651c7", "Le Vésinet", "78110", "78650", 2070, 95.4, 4, thumbnail_url=base + PICS[1])
    add("m2", "seloger", "img-82e2396e-e188-49da-8ae5-b77cc498fa10", "Le Vésinet", "78110", "78650", 2070, 95.4, 4, thumbnail_url=base + PICS[3])
    conn.commit()
    dedup._EVIDENCE.update(key=None, evidence=None)
    dedup.regroup(conn, {"dedup": {"enabled": True, "group_twin_lots": True}}, "2026-11-12T09:00:00Z")
    conn.close()
    return keys


def build_many(path, n: int = 110, photos_base: str | None = None) -> list[tuple[str, str]]:
    """A queue of n near misses (same facts, nothing else in common), each pair in a commune of its own, for the
    speed check. Side A of each pair has three pictures in the photo cache next to the database (`photos/<id>/`),
    as the collector leaves them. Returns the pairs of listing keys."""
    import shutil
    from appart.db import connect
    from appart.features import dedup
    path = Path(path)
    for suffix in ("", "-wal", "-shm"):
        Path(str(path) + suffix).unlink(missing_ok=True)
    conn = connect(path)
    base = photos_base or "https://img.example.org/"
    icons = WEB / "static" / "brand" / "icons"
    pairs = []
    for i in range(n):
        insee, rent, surface = f"9{i:04d}", 1200 + (i * 7) % 600, 60 + (i * 3) % 30
        ids = []
        for side, source in (("a", "bienici"), ("b", "leboncoin")):
            sid = f"{side}{i}"
            desc = (DESC_D if side == "a" else OTHER) + f" Référence interne {i}."
            photos = [base + p for p in PICS[:3]] if side == "a" else []
            rec = dict(source=source, source_id=sid, url=f"https://example.org/{source}/{sid}", title=f"Appartement {i} de la file", rent_cc=rent,
                       surface=surface, rooms=3, city=f"Ville {i}", postal_code="78000", insee=insee, floor=i % 6 if side == "a" else None, description=desc,
                       photos=json.dumps(photos), thumbnail_url=None if side == "a" else base + PICS[i % 4], status="active",
                       first_seen_at="2026-11-10T08:00:00Z", last_seen_at="2026-11-12T08:00:00Z", updated_at="2026-11-10T08:00:00Z")
            lid = conn.execute(f"INSERT INTO listings({', '.join(rec)}) VALUES ({', '.join('?' * len(rec))})", list(rec.values())).lastrowid
            conn.execute("INSERT INTO features(listing_id, computed_at, rules_version, data) VALUES (?, '2026-11-12T08:00:00Z', 1, ?)",
                         (lid, json.dumps(fixture.features(48.93, 2.17, 300, "blurred", 0.6, 1.2, 12), ensure_ascii=False)))
            if side == "a":
                folder = path.parent / "photos" / str(lid)
                folder.mkdir(parents=True, exist_ok=True)
                manifest = {}
                for k, pic in enumerate(PICS[:3], 1):
                    shutil.copyfile(icons / pic, folder / f"photo_{k}.jpg")
                    manifest[base + pic] = f"photo_{k}.jpg"
                (folder / "manifest.json").write_text(json.dumps(manifest))
            ids.append(f"{source}:{sid}")
        pairs.append(tuple(ids))
    conn.commit()
    dedup._EVIDENCE.update(key=None, evidence=None)
    dedup.regroup(conn, {"dedup": {"enabled": True, "group_twin_lots": True}}, "2026-11-12T09:00:00Z")
    conn.close()
    return pairs


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APPART_DB", str(tmp_path / "appart.db"))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))
    monkeypatch.setenv("APPART_DEDUP_FORCE", "1")
    return tmp_path


@pytest.fixture
def K(env):
    return build_cases(env / "appart.db")


@pytest.fixture
def client(K):
    return TestClient(create_app())


def pending(client):
    return {(c["a"]["key"], c["b"]["key"]): c for c in client.get("/api/dups/cases?limit=200").json()["cases"]}


def groups(client):
    """key -> dup_group of the listings the page receives."""
    return {l["key"]: l["dup_group"] for l in client.get("/api/listings").json()["listings"]}


def post(client, a, b, decision, profile="p2", note=None):
    return client.post("/api/dups/decisions", json={"a": a, "b": b, "decision": decision, "profile": profile, "note": note})


def test_queue_lists_the_doubtful_pairs_with_their_evidence(client, K):
    r = client.get("/api/dups/cases").json()
    assert r["state"] == "pending" and r["total"] == len(r["cases"]) == 5 and r["offset"] == 0
    assert r["counts"] == {"probable": 1, "uncertain": 2, "near_miss": 2, "to_review": 4, "decided": 0, "conflicts": 0, "archived": 0, "by_claude": 0}
    assert [c["class"] for c in r["cases"]] == ["uncertain", "uncertain", "near_miss", "near_miss", "probable"]
    cases = pending(client)
    d = cases[(K["d1"], K["d2"])]
    assert (d["rule"], d["merged"], d["basis"]) == ("description", "same", "description") and 0.85 <= d["desc_sim"] < 0.97
    assert d["facts"]["rent"] == [1480.0, 1495.0] and d["facts"]["floor"] == [2, 2] and d["facts"]["reference"] == ["LOC-4471", None]
    assert d["a"]["group"]["members"] == [K["d2"]] and d["a"]["status"] == "active"
    n = cases[(K["n1"], K["n2"])]
    assert (n["class"], n["rule"], n["merged"]) == ("near_miss", "facts", "apart") and n["a"]["group"] is None
    m = cases[(K["m1"], K["m2"])]
    assert (m["class"], m["rule"]) == ("near_miss", "placeholder:facts") and m["facts"]["placeholder"] == [True, True]
    p = cases[(K["p1"], K["p2"])]
    assert (p["class"], p["rule"], p["n_photos"]) == ("probable", "photos:few", 2)
    assert sorted(p["facts"]["photo_pairs"]) == [["https://img.example.org/icon-512.png", "https://img.example.org/icon-512.png"],
                                                 ["https://img.example.org/icon-maskable-512.png", "https://img.example.org/icon-maskable-512.png"]]
    g = next(c for k, c in cases.items() if K["g3"] in k)
    other = g["a"] if g["b"]["key"] == K["g3"] else g["b"]
    assert g["class"] == "uncertain" and len(other["group"]["members"]) == 2            # shown with its whole group
    assert client.get("/api/dups/count").json() == r["counts"]
    # pages
    page = client.get("/api/dups/cases?offset=3&limit=2").json()
    assert page["total"] == 5 and [c["class"] for c in page["cases"]] == ["near_miss", "probable"]
    assert client.get("/api/dups/cases?state=decided").json()["cases"] == []
    assert client.get("/api/dups/cases?state=other").status_code == 422


def test_same_groups_two_cards_at_once_and_delete_undoes_it(client, K):
    before = groups(client)
    assert before[K["n1"]] is None and before[K["n2"]] is None
    r = post(client, K["n2"], K["n1"], "same", "p1", "  même cuisine sur les photos  ")
    assert r.status_code == 200, r.text
    body = r.json()
    d = body["decisions"][0]
    assert (d["decision"], d["decided_by"], d["note"], d["class_at"], d["rule_at"]) == ("same", "p1", "même cuisine sur les photos", "near_miss", "facts")
    assert body["outcome"] == {"applied": True, "reason": None, "conflicts": [], "splits": []} and body["counts"]["to_review"] == 3
    # the answer names the new group of each listing it touched: the page regroups its cards without a reload
    assert sorted(c["key"] for c in body["changed"]) == sorted([K["n1"], K["n2"]])
    assert len({c["dup_group"] for c in body["changed"]}) == 1 and all(c["dup"]["n"] == 2 and c["dup"]["kind"] == "same" for c in body["changed"])
    assert sum(c["dup"]["primary"] for c in body["changed"]) == 1
    now = groups(client)                                    # no waiting for the server's cache
    assert {c["key"]: c["dup_group"] for c in body["changed"]} == {k: now[k] for k in (K["n1"], K["n2"])}
    assert now[K["n1"]] == now[K["n2"]] and now[K["n1"]] is not None
    listing = client.get(f"/api/listing?key={K['n2']}").json()
    assert listing["dup"]["n"] == 2 and listing["dup"]["kind"] == "same"
    assert (K["n1"], K["n2"]) not in pending(client)
    dec = client.get("/api/dups/cases?state=decided").json()["cases"]
    assert [(x["id"], x["decision"], x["decided_by"], x["state"], x["note"]) for x in dec] == [(d["id"], "same", "p1", "applied", "même cuisine sur les photos")]
    assert dec[0]["facts"]["rent"] == [1510.0, 1510.0] and dec[0]["a"]["key"] == K["n1"]
    # undo
    r = client.delete(f"/api/dups/decisions/{d['id']}?profile=p1")
    assert r.status_code == 200 and r.json()["deleted"]["id"] == d["id"] and r.json()["counts"]["to_review"] == 4
    assert sorted((c["key"], c["dup_group"], c["dup"]) for c in r.json()["changed"]) == sorted([(K["n1"], None, None), (K["n2"], None, None)])
    assert groups(client) == before and (K["n1"], K["n2"]) in pending(client)
    assert client.delete(f"/api/dups/decisions/{d['id']}?profile=p1").status_code == 404


def test_different_splits_a_group_and_put_changes_the_decision(client, K):
    g = groups(client)
    assert g[K["d1"]] == g[K["d2"]] is not None
    d = post(client, K["d1"], K["d2"], "different").json()["decisions"][0]
    g = groups(client)
    assert g[K["d1"]] is None and g[K["d2"]] is None
    r = client.put(f"/api/dups/decisions/{d['id']}", json={"decision": "lots", "profile": "p1", "note": "même résidence"})
    assert r.status_code == 200 and r.json()["decisions"][0]["id"] == d["id"] and r.json()["decisions"][0]["decided_by"] == "p1"
    g = groups(client)
    assert g[K["d1"]] == g[K["d2"]] is not None
    assert client.get(f"/api/listing?key={K['d1']}").json()["dup"]["kind"] == "lots"
    dec = client.get("/api/dups/cases?state=decided").json()["cases"]
    assert [(x["decision"], x["decided_by"], x["note"], x["class_at"]) for x in dec] == [("lots", "p1", "même résidence", "uncertain")]
    assert client.put("/api/dups/decisions/9999", json={"decision": "same", "profile": "p1"}).status_code == 404


def test_a_pair_never_proposed_can_be_reported_by_hand(client, K):
    r = post(client, "bienici:b2", K["g2"], "same", "p2", "signalé depuis la carte")
    assert r.status_code == 200 and r.json()["decisions"][0]["class_at"] is None and r.json()["outcome"]["applied"] is True
    g = groups(client)
    assert g["bienici:b2"] == g[K["g2"]] == g[K["g1"]] == g[K["g3"]]            # joins the whole group of three
    dec = client.get("/api/dups/cases?state=decided").json()["cases"][0]
    assert dec["facts"]["surface"] == [72.0, 84.0] and dec["facts"]["same_commune"] is False     # compared as stored, no evidence kept


def test_separate_takes_one_publication_out_of_its_group(client, K):
    g = groups(client)
    assert g[K["g1"]] == g[K["g2"]] == g[K["g3"]] is not None
    r = client.post("/api/dups/separate", json={"key": K["g2"], "profile": "p1"})
    assert r.status_code == 200 and len(r.json()["decisions"]) == 2 and {d["decision"] for d in r.json()["decisions"]} == {"different"}
    assert {c["key"]: (c["dup"] or {}).get("n") for c in r.json()["changed"]} == {K["g1"]: 2, K["g2"]: None, K["g3"]: 2}      # the whole old group
    assert r.json()["previous"] == []
    g = groups(client)
    assert g[K["g2"]] is None and g[K["g1"]] == g[K["g3"]] is not None
    assert client.post("/api/dups/separate", json={"key": K["g2"], "profile": "p1"}).status_code == 409       # alone now
    assert client.post("/api/dups/separate", json={"key": "bienici:nope", "profile": "p1"}).status_code == 404


def test_conflicting_decisions_are_reported_not_fatal(client, K):
    assert post(client, K["n1"], K["m1"], "different").json()["outcome"]["applied"] is True
    assert post(client, K["n1"], K["n2"], "same").json()["outcome"]["applied"] is True
    r = post(client, K["n2"], K["m1"], "same").json()                      # n1 = n2, n2 = m1, but n1 ≠ m1 (older)
    assert r["outcome"]["applied"] is True and len(r["outcome"]["conflicts"]) == 1 and r["counts"]["conflicts"] == 1
    states = {(x["a"]["key"], x["b"]["key"]): x["state"] for x in client.get("/api/dups/cases?state=decided").json()["cases"]}
    assert states[(K["n1"], K["m1"])] == "conflict" and list(states.values()).count("applied") == 2
    g = groups(client)
    assert g[K["n1"]] == g[K["n2"]] == g[K["m1"]] is not None
    assert client.get("/api/listings").json()["db"]["error"] is None


def test_input_is_checked(client, K):
    assert post(client, K["n1"], K["n2"], "maybe").status_code == 422
    assert post(client, K["n1"], K["n2"], "same", profile="p9").status_code == 422
    assert post(client, K["n1"], K["n1"], "same").status_code == 422
    assert post(client, K["n1"], "bienici:nope", "same").status_code == 404
    assert client.post("/api/dups/decisions", json={"a": K["n1"], "b": K["n2"], "decision": "same", "profile": "p1", "note": "x" * 501}).status_code == 422
    assert client.delete("/api/dups/decisions/1?profile=p9").status_code == 422
    assert pending(client) and client.get("/api/dups/cases?state=decided").json()["cases"] == []


def test_decisions_survive_a_full_recompute_by_the_collector(client, K, env):
    post(client, K["n1"], K["n2"], "same")
    post(client, K["d1"], K["d2"], "different")
    from appart.db import connect
    from appart.features import dedup
    conn = connect(env / "appart.db")
    dedup._EVIDENCE.update(key=None, evidence=None)
    dedup.regroup(conn, {"dedup": {"enabled": True, "group_twin_lots": True}}, "2026-11-12T12:00:00Z")
    conn.close()
    client.app = None                                             # a new server: nothing cached
    g = groups(TestClient(create_app()))
    assert g[K["n1"]] == g[K["n2"]] is not None and g[K["d1"]] is None and g[K["d2"]] is None


def test_without_a_database_the_endpoints_say_so(env):
    c = TestClient(create_app())
    assert c.get("/api/dups/count").json() == {"probable": 0, "uncertain": 0, "near_miss": 0, "to_review": 0, "decided": 0, "conflicts": 0, "archived": 0, "by_claude": 0, "db": False}
    assert c.get("/api/dups/cases").status_code == 503
    assert c.get("/api/listings").json()["listings"] == []
    (env / "appart.db").write_text("not a database")
    assert c.get("/api/dups/count").json()["db"] is False and c.get("/api/dups/cases").status_code == 503


def test_the_kill_switch_keeps_the_decision_without_grouping(client, K, monkeypatch):
    from dash import dups
    monkeypatch.setattr(dups, "dedup_config", lambda: {"dedup": {"enabled": False}})
    r = post(client, K["n1"], K["n2"], "same").json()
    assert r["outcome"] == {"applied": False, "reason": "disabled", "conflicts": [], "splits": []}
    assert groups(client)[K["n1"]] is None and len(client.get("/api/dups/cases?state=decided").json()["cases"]) == 1


# ---- speed: complete cases, preloading, local thumbnails ---------------------------------------------------------------
def test_complete_cases_come_by_pages_without_reading_the_whole_list(env, monkeypatch):
    pairs = build_many(env / "appart.db", n=24)
    from dash import adapter
    monkeypatch.setattr(adapter, "load", lambda: (_ for _ in ()).throw(AssertionError("the whole list was read")))
    c = TestClient(create_app())
    r = c.get("/api/dups/cases?full=1&limit=10").json()
    assert r["total"] == 24 and len(r["cases"]) == 10 and r["counts"]["near_miss"] == 24
    case = r["cases"][0]
    A, B = case["a"]["listing"], case["b"]["listing"]
    assert A["key"] == case["a"]["key"] and A["source"] == "bienici" and A["description"].startswith("Au cœur") and A["rent"] and A["surface"] and A["url"]
    assert {"title", "floor", "city", "agency", "status", "first_seen", "loc_basis", "total_cost_month", "photos"} <= set(A)
    assert [p["thumb"] for p in A["photos"]] == [f"api/dups/thumb/{case['a']['id']}/{n}" for n in range(3)]      # small local copies
    assert A["photos"][0]["src"].startswith("https://img.example.org/") and A["photos"][0]["match"] == A["photos"][0]["src"]
    assert B["photos"] == [{"src": B["thumbnail_url"], "thumb": None, "match": B["thumbnail_url"]}]                  # e-mail thumbnail only
    assert "listing" not in c.get("/api/dups/cases?limit=10").json()["cases"][0]["a"]                                 # the light list stays light
    # what the page preloads for the next cases, in its own order
    keys = [pairs[3][0], pairs[3][1], "bienici:nope"]
    sides = c.get("/api/dups/sides", params={"keys": "|".join(keys)}).json()["sides"]
    assert sides[keys[0]]["key"] == keys[0] and sides[keys[1]]["source"] == "leboncoin" and sides[keys[2]] is None
    # a listing that changes is read again
    import sqlite3 as sq
    db = sq.connect(env / "appart.db")
    db.execute("UPDATE listings SET rent_cc=999, updated_at='2026-11-12T12:00:00Z' WHERE source='bienici' AND source_id='a3'")
    db.commit(); db.close()
    assert c.get("/api/dups/sides", params={"keys": keys[0]}).json()["sides"][keys[0]]["rent"] == 999


def test_thumbnails_are_small_local_copies(env):
    build_many(env / "appart.db", n=2)
    c = TestClient(create_app())
    case = c.get("/api/dups/cases?full=1").json()["cases"][0]
    r = c.get("/" + case["a"]["listing"]["photos"][0]["thumb"])
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and "max-age" in r.headers["cache-control"]
    from PIL import Image
    import io
    im = Image.open(io.BytesIO(r.content))
    assert im.format == "JPEG" and im.width <= 640 and len(r.content) < 60_000
    assert c.get("/" + case["a"]["listing"]["photos"][0]["thumb"]).content == r.content
    assert c.get(f"/api/dups/thumb/{case['a']['id']}/9").status_code == 404 and c.get("/api/dups/thumb/99999/0").status_code == 404
    assert c.get(f"/api/dups/thumb/{case['b']['id']}/0").status_code == 404                  # nothing held locally for that one


# ---- the automatic reviewer -----------------------------------------------------------------------------------------------
def test_claude_decisions_are_tagged_and_never_override_a_person(client, K, env):
    from appart import dupreview
    conn = dupreview.connect(env / "appart.db")
    ids = {k: conn.execute("SELECT id FROM listings WHERE source=? AND source_id=?", k.split(":", 1)).fetchone()[0] for k in K.values()}
    dupreview.decide(conn, ids[K["n1"]], ids[K["n2"]], "same", "claude", "mêmes surface, étage et loyer", "2026-11-12T10:00:00Z")
    dupreview.apply(conn, {"dedup": {"enabled": True, "group_twin_lots": True}}, "2026-11-12T10:00:01Z")
    conn.close()
    r = client.get("/api/dups/cases?state=decided").json()
    assert r["counts"]["by_claude"] == 1 and r["counts"]["to_review"] == 3
    d = r["cases"][0]
    assert (d["decided_by"], d["note"], d["decision"], d["state"]) == ("claude", "mêmes surface, étage et loyer", "same", "applied")
    assert client.get("/api/dups/count").json()["by_claude"] == 1
    # claude (the reviewer of the command line, never the API since the accounts) decides a free pair, and revises it ...
    conn = dupreview.connect(env / "appart.db")
    with conn:
        dupreview.decide(conn, ids[K["m1"]], ids[K["m2"]], "same", "claude", "deux alertes du même bien", "2026-11-12T10:00:02Z")
        dupreview.decide(conn, ids[K["m1"]], ids[K["m2"]], "lots", "claude", None, "2026-11-12T10:00:03Z")
    conn.close()
    assert post(client, K["m1"], K["m2"], "same", profile="claude").status_code == 422                 # the API: a member decides
    # ... an owner overturns the first one: it becomes his
    assert client.put(f"/api/dups/decisions/{d['id']}", json={"decision": "different", "profile": "p2"}).json()["decisions"][0]["decided_by"] == "p2"
    assert client.get("/api/dups/count").json()["by_claude"] == 1
    # ... and claude can no longer touch that pair, by any route
    conn = dupreview.connect(env / "appart.db")
    with pytest.raises(dupreview.Superseded):
        dupreview.decide(conn, ids[K["n1"]], ids[K["n2"]], "same", "claude", None, "2026-11-12T10:00:04Z")
    conn.close()
    assert post(client, K["n1"], K["n2"], "same", profile="claude").status_code == 422
    assert client.put(f"/api/dups/decisions/{d['id']}", json={"decision": "same", "profile": "claude"}).status_code == 422
    assert client.delete(f"/api/dups/decisions/{d['id']}?profile=claude").status_code == 422
    g = groups(client)
    assert g[K["n1"]] is None and g[K["n2"]] is None
    assert post(client, K["n1"], K["n2"], "same", profile="robot").status_code == 422


def test_pairs_of_long_removed_listings_are_archived_out_of_the_counts(client, K, env):
    import sqlite3 as sq
    db = sq.connect(env / "appart.db")
    db.execute("UPDATE listings SET status='removed', removed_at='2026-10-01T00:00:00Z' WHERE source_id IN ('n1', 'n2')")
    db.commit(); db.close()
    r = client.get("/api/dups/cases?limit=200").json()
    assert r["counts"]["archived"] == 1 and r["counts"]["to_review"] == 3 and r["counts"]["near_miss"] == 1
    assert [c["archived"] for c in r["cases"]] == [False, False, False, False, True] and r["cases"][-1]["a"]["key"] == K["n1"]      # last
    assert post(client, K["n1"], K["n2"], "same").status_code == 200                                    # still decidable
    assert client.get("/api/dups/count").json()["archived"] == 0
