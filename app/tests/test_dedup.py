import re
"""Duplicate publications: photo fingerprints, the pair rule, the groups, their storage and the read layer."""
import io
import json
import random
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from appart import dedupcmd, readlayer
from appart.cli import main
from appart.features import dedup, photohash
from appart.features.dedup import Params
from conftest import FIXTURES

DESC = ("Au coeur du quartier des Bords de Seine, bel appartement traversant de quatre pièces comprenant une entrée "
        "avec placard, un séjour lumineux ouvrant sur un balcon filant, une cuisine séparée aménagée, trois chambres "
        "dont une avec dressing, une salle de bains avec fenêtre et des toilettes indépendantes. Cave et parking en "
        "sous-sol. Chauffage collectif au gaz, gardien, espaces verts entretenus, écoles et commerces à deux pas.")
OTHER = ("Maison de ville rénovée avec jardin clos exposé plein sud, garage, buanderie, grande pièce de vie avec poêle "
         "à bois, cuisine ouverte équipée, suite parentale sous les toits, deux chambres d'enfants et bureau, proche "
         "de la gare et du marché couvert, libre immédiatement, loyer hors charges, taxe d'ordures en supplément.")


def picture(seed: int, size=(640, 480)) -> Image.Image:
    """A deterministic 'photo': large random blocks, so that the fingerprint carries information."""
    rnd = random.Random(seed)
    im = Image.new("RGB", size, (rnd.randrange(256),) * 3)
    d = ImageDraw.Draw(im)
    for _ in range(40):
        x, y = rnd.randrange(size[0]), rnd.randrange(size[1])
        d.rectangle([x, y, x + rnd.randrange(40, 260), y + rnd.randrange(40, 200)], fill=tuple(rnd.randrange(256) for _ in range(3)))
    return im


def jpeg(im: Image.Image, quality=85) -> io.BytesIO:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    buf.seek(0)
    return buf


H = {n: photohash.dhash(jpeg(picture(n))) for n in range(1, 13)}        # 12 distinct pictures


def L(i, source="bienici", **kw):
    base = {"id": i, "source": source, "source_id": f"s{i}", "origin": None, "origin_id": None, "postal_code": "78190",
            "insee": "78621", "surface": 70.0, "rooms": 3, "floor": None, "rent_cc": 1500.0, "rent_hc": None,
            "charges": None, "reference": None, "agency_name": None, "description": None,
            "photos": [f"https://img.invalid/{i}/{n}.jpg" for n in range(8)], "lat": None, "lon": None,
            "geo_precision_m": None, "status": "active"}
    base.update(kw)
    return base


def groups(rows, hashes=None, **params):
    return dedup.compute(rows, hashes, Params(**params))


# ---- fingerprints -----------------------------------------------------------------------------
def test_fingerprint_survives_resize_reencoding_and_a_watermark():
    im = picture(1)
    marked = im.copy()
    ImageDraw.Draw(marked).rectangle([500, 440, 630, 470], fill=(255, 255, 255))        # agency logo in a corner
    variants = [jpeg(im, 35), jpeg(im.resize((320, 240))), jpeg(im.resize((1280, 960)), 60), jpeg(marked)]
    png = io.BytesIO()
    im.save(png, "PNG")
    png.seek(0)
    for v in variants + [png]:
        assert photohash.hamming(H[1], photohash.dhash(v)) <= Params().photo_max_hamming
    others = [photohash.hamming(H[1], H[n]) for n in range(2, 13)]
    assert min(others) > 2 * Params().photo_max_hamming            # unrelated pictures are far apart
    assert photohash.hamming(0b1011, 0b0001) == 2 and photohash.to_hex(255) == "00000000000000ff"


def test_unreadable_and_blank_pictures_give_no_fingerprint(tmp_path):
    (tmp_path / "x.jpg").write_bytes(b"not an image")
    assert photohash.dhash(tmp_path / "x.jpg") is None
    blank = photohash.dhash(jpeg(Image.new("RGB", (300, 200), (255, 255, 255))))
    assert photohash.is_flat(blank) and not photohash.is_flat(H[1])


def test_photo_matches_counts_distinct_pictures():
    assert dedup.photo_matches([H[1], H[2], H[3]], [H[3], H[9], H[1]], 6) == 2
    assert dedup.photo_matches([H[1], H[1], H[1]], [H[1], H[1]], 6) == 1          # one picture repeated: one match
    assert dedup.photo_matches([H[1] ^ 0b111], [H[1]], 6) == 1 and dedup.photo_matches([H[1]], [H[2]], 6) == 0


def test_generic_pictures_are_ignored():
    """An agency logo / 'photo à venir' placeholder shown by listings of several communes proves nothing."""
    logo, placeholder = H[11], H[12]
    rows = [L(1, description=None), L(2, source="jinka"),
            L(3, insee="92025", postal_code="92700", surface=95.0), L(4, insee="95018", postal_code="95100", surface=120.0)]
    hashes = {1: [logo, placeholder, H[1]], 2: [logo, placeholder ^ 1, H[2]], 3: [logo, placeholder], 4: [logo, placeholder]}
    res = groups(rows, hashes)
    assert res.groups == {1: None, 2: None, 3: None, 4: None}
    c = dedup.Corpus(rows, hashes)
    assert c.is_generic(logo) and c.is_generic(placeholder ^ 1) and not c.is_generic(H[1]) and c.hashes[1] == [H[1]]
    # the same two pictures only on listings of ONE commune are evidence
    assert groups(rows[:2], {1: [logo, placeholder], 2: [logo, placeholder]}).groups == {1: 1, 2: 1}


# ---- the pair rule ------------------------------------------------------------------------------
def test_same_flat_at_two_prices_is_one_group_whatever_the_price():
    rows = [L(1, rent_cc=1580.0), L(2, source="jinka", rent_cc=1650.0, surface=71.2),      # other site, +70 EUR
            L(3, rent_cc=2400.0, agency_name="Agence B", reference="B-1"),                 # same site, far higher price
            L(4, rent_cc=1580.0)]                                                          # same price, nothing in common
    rows[0].update(agency_name="Agence A", reference="A-9")
    res = groups(rows, {1: [H[1], H[2], H[3]], 2: [H[2], H[3], H[9]], 3: [H[1], H[3]], 4: [H[5], H[6]]})
    assert res.groups == {1: 1, 2: 1, 3: 1, 4: None} and res.kinds == {1: "same"}
    assert res.evidence[2]["basis"] == "photos" and res.evidence[2]["n_photos"] == 2 and res.evidence[2]["rent_gap"] == 70.0


def test_candidates_need_the_same_commune_surface_and_rooms():
    hs = [H[1], H[2], H[3]]
    for change in ({"surface": 72.0}, {"rooms": 4}, {"insee": "78297", "postal_code": "78280"}, {"surface": None}):
        assert groups([L(1), L(2, **change)], {1: hs, 2: hs}).groups == {1: None, 2: None}, change
    assert groups([L(1), L(2, surface=71.5, rooms=None)], {1: hs, 2: hs}).groups == {1: 1, 2: 1}
    assert groups([L(1, surface=120.0), L(2, surface=122.3)], {1: hs, 2: hs}).groups == {1: 1, 2: 1}      # 2 %
    # two communes, but positions within 1 km (stated blurs are optimistic) or within their blur: the same place
    near = [L(1, lat=48.9000, lon=2.2000, geo_precision_m=50.0), L(2, insee="92025", lat=48.9060, lon=2.2010, geo_precision_m=50.0)]
    assert groups(near, {1: hs, 2: hs}).groups == {1: 1, 2: 1}
    near[1].update(lat=48.9150)
    assert groups(near, {1: hs, 2: hs}).groups == {1: None, 2: None}            # 1.7 km
    near[1].update(geo_precision_m=2000.0)
    assert groups(near, {1: hs, 2: hs}).groups == {1: 1, 2: 1}
    # one commune, exact positions 1.5 km apart: two addresses
    far = [L(1, lat=48.9000, lon=2.2000, geo_precision_m=0.0), L(2, lat=48.9135, lon=2.2000, geo_precision_m=0.0)]
    assert groups(far, {1: hs, 2: hs}).groups == {1: None, 2: None}


def test_one_common_picture_needs_few_photos_and_a_similar_description():
    hashes = {1: [H[1], H[2]], 2: [H[1], H[7]]}
    few = dict(photos=["https://img.invalid/a.jpg", "https://img.invalid/b.jpg"])
    assert groups([L(1, description=DESC, **few), L(2, description=DESC + " Disponible de suite.")], hashes).groups == {1: 1, 2: 1}
    assert groups([L(1, description=DESC, **few), L(2, description=OTHER)], hashes).groups == {1: None, 2: None}
    assert groups([L(1, description=DESC), L(2, description=DESC)], hashes).groups == {1: None, 2: None}     # 8 photos each
    res = groups([L(1, description=DESC), L(2, description=DESC)], hashes)
    assert [(e["a"], e["b"], e["n_photos"]) for e in res.weak] == [(1, 2, 1)]                                # kept as a near miss


def test_description_alone_only_when_one_side_has_no_picture():
    rows = [L(1, description=DESC), L(2, source="jinka", description=DESC, photos=[])]
    assert groups(rows, {1: [H[1], H[2]]}).groups == {1: 1, 2: 1}
    assert groups(rows, {1: [H[1], H[2]]}).evidence[2]["basis"] == "description"
    # both have pictures and none is common: the same text is an agency template, not a proof
    assert groups(rows, {1: [H[1], H[2]], 2: [H[5], H[6]]}).groups == {1: None, 2: None}
    assert groups([L(1, description=DESC), L(2, description=OTHER, photos=[])], {1: [H[1]]}).groups == {1: None, 2: None}


def test_description_similarity_ignores_numbers_prices_and_boilerplate():
    a = DESC + " Loyer 1 450 EUR charges comprises, 78,5 m². Honoraires de location : 12 EUR/m². Dépôt de garantie 1 300 EUR."
    b = DESC + " Loyer 1 520 EUR charges comprises, 79 m². Honoraires charge locataire 980 EUR. Dépôt de garantie 1 400 EUR."
    c = dedup.Corpus([L(1, description=a), L(2, description=b), L(3, description=OTHER)])
    assert c.description_similarity(c.listings[1], c.listings[2]) >= 0.9
    assert c.description_similarity(c.listings[1], c.listings[3]) < 0.1
    assert c.description_similarity(c.listings[1], L(4, description="Bel appartement.")) is None     # too short to say
    assert "1" not in " ".join(dedup.tokens(a)) and "honoraires" not in dedup.tokens(a)
    # a description cut by an aggregator is compared to the start of the full one
    cut = dedup.Corpus([L(1, description=DESC), L(2, description=DESC[:200])])
    assert cut.description_similarity(cut.listings[1], cut.listings[2]) >= 0.85
    # sentences an agency repeats in several communes are not evidence
    tmpl = [L(i, description=DESC, insee=insee, postal_code=insee) for i, insee in enumerate(("78621", "92025", "95018"), 1)]
    assert dedup.Corpus(tmpl).description_similarity(tmpl[0], tmpl[1]) is None


def test_listings_known_from_alert_emails_are_grouped_only_on_strong_evidence():
    mail = dict(photos=[], description="Appartement 3 pièces 70 m²")
    rows = [L(1, description=DESC), L(2, source="leboncoin", **mail), L(3, source="seloger", **mail)]
    assert groups(rows, {1: [H[1], H[2]]}).groups == {1: None, 2: None, 3: None}
    rows[1]["description"] = DESC                                  # the e-mail carried the whole text: strong
    assert groups(rows, {1: [H[1], H[2]]}).groups == {1: 1, 2: 1, 3: None}


# ---- new-build programmes: twin lots are not duplicates --------------------------------------------
def test_twin_lots_of_one_programme_stay_apart():
    """Lots of one residence share the building pictures and the text; another floor, another lot number or
    two entries of the landlord's own site mean two dwellings."""
    hs = [H[1], H[2], H[3], H[4]]
    cases = {
        "floor": [L(1, floor=1, description=DESC), L(2, floor=2, description=DESC)],
        "lot reference": [L(1, reference="SNI_0000_389690"), L(2, source="cdchabitat", reference="A810-389695")],
        "reference": [L(1, reference="1865", agency_name="Nexity", floor=5), L(2, reference="1861", agency_name="Nexity")],
        "two entries of the landlord's own site": [L(1, source="inli"), L(2, source="inli")],
    }
    for why, rows in cases.items():
        res = groups(rows, {1: hs, 2: hs})
        assert res.groups == {1: None, 2: None}, why
        assert [(e["verdict"], e["why"], e["n_photos"]) for e in res.twins] == [("twin", why, 4)], why
    # a different surface is not even a candidate
    assert groups([L(1, source="inli", surface=66.0), L(2, source="inli", surface=70.0)], {1: hs, 2: hs}).twins == []
    # one advertiser publishing the flat again under a new reference, same floor: one flat (real case: Bien'ici
    # ads of 3 and 12 November, references 267 and 278, same 6 pictures, same text, same price)
    again = [L(1, floor=1, reference="267", agency_name="l'Adresse"), L(2, floor=1, reference="278", agency_name="l'Adresse")]
    assert groups(again, {1: hs, 2: hs}).groups == {1: 1, 2: 1}
    # ... also with 5-digit ad counters (real case: references 25862 and 25868, same floor, same text): not lot numbers
    again = [L(1, floor=2, reference="25862", agency_name="Laforêt", description=DESC), L(2, floor=2, reference="25868", agency_name="Laforêt", description=DESC)]
    assert groups(again, {1: hs, 2: hs}).groups == {1: 1, 2: 1} and groups(again, {1: hs}).evidence[2]["basis"] == "description"
    assert dedup.ref_tail("25862") is None and dedup.ref_tail("A810-389736") == "389736" == dedup.ref_tail("SNI_0000_389736")
    assert dedup.ref_tail("14686277_267") is None and dedup.ref_tail(None) is None
    # same floor, other agency on the same site (two agencies marketing one flat): one flat
    two_agencies = [L(1, floor=2, reference="1865", agency_name="Nexity"), L(2, floor=2, reference="LOC-77", agency_name="Orpi")]
    assert groups(two_agencies, {1: hs, 2: hs}).groups == {1: 1, 2: 1}


def test_each_lot_pairs_with_its_own_copy_on_the_other_sites():
    """Three twin lots on the landlord's site, on Bien'ici and one of them on an aggregator without floor nor
    reference: every copy joins its own lot (reference first; the rent only orders equal candidates)."""
    hs = [H[1], H[2], H[3]]
    rows = [L(1, source="cdchabitat", floor=3, reference="A810-389690", rent_cc=1468.34),
            L(2, source="cdchabitat", floor=4, reference="A810-389695", rent_cc=1476.53),
            L(3, source="cdchabitat", floor=5, reference="A810-389700", rent_cc=1490.10),
            L(4, floor=3, reference="SNI_0000_389690", rent_cc=1468.34), L(5, reference="SNI_0000_389695", rent_cc=1476.53),
            L(6, source="jinka", rent_cc=1490.0)]
    res = groups(rows, {i: hs for i in range(1, 7)})
    assert res.groups == {1: 1, 4: 1, 2: 2, 5: 2, 3: 3, 6: 3}
    assert res.evidence[4]["basis"] == "reference" and res.evidence[6]["basis"] == "photos"
    assert len(res.refused) >= 1                     # the aggregator copy also resembles lots 1 and 2: refused


def test_no_chaining_every_member_fits_every_other():
    hs = [H[1], H[2]]
    rows = [L(1, surface=70.0), L(2, source="jinka", surface=71.4), L(3, source="inli", surface=72.8)]
    res = groups(rows, {1: hs, 2: hs, 3: hs})
    assert res.groups[1] == res.groups[2] == 1 and res.groups[3] is None       # 70.0 and 72.8 cannot be one flat
    assert [(e["a"], e["b"]) for e in res.refused] == [(2, 3)]


def test_aggregator_pointer_and_shared_reference():
    rows = [L(1, source_id="exemple-5001", surface=112.0, rooms=6, rent_cc=1950.0),
            L(2, source="jinka", origin="bienici", origin_id="exemple-5001", surface=110.0, rooms=5, rent_cc=1900.0),
            L(3, source="cdchabitat", reference="Z062-900201", insee="95018", surface=90.0),
            L(4, reference="z062 900201", insee="95018", surface=90.4, rent_cc=900.0),
            L(5, reference="Z062-900201", insee="95018", surface=55.0)]              # same reference, other surface: no
    res = groups(rows)
    assert res.groups == {1: 1, 2: 1, 3: 3, 4: 3, 5: None}
    assert res.evidence[2]["basis"] == "origin" and res.evidence[4]["basis"] == "reference"


# ---- twin lots of one programme (the case of an owner's report, rebuilt with synthetic data) --------------
def owner_pair():
    data = json.loads((FIXTURES / "dedup_owner_pair.json").read_text(encoding="utf-8"))
    return data["listings"], {int(k): [int(h, 16) for h in v] for k, v in data["hashes"].items()}


def test_owner_pair_is_two_lots_of_one_programme():
    """Listings 41 and 42: the same 6 pictures and nearly the same text at 1540 and 1547 EUR, but the 1st and the
    2nd floor and two lot references: recognised as twin lots, left apart by default, grouped as kind 'lots' with
    group_twin_lots."""
    rows, hashes = owner_pair()
    res = groups(rows, hashes)
    assert res.groups == {41: None, 42: None}
    (ev,) = res.twins
    assert (ev["a"], ev["b"], ev["verdict"], ev["why"], ev["n_photos"]) == (41, 42, "twin", "floor", 6)
    assert ev["desc_sim"] >= 0.8 and ev["rent_gap"] == pytest.approx(7.06)
    lots = groups(rows, hashes, group_twin_lots=True)
    assert lots.groups == {41: 41, 42: 41} and lots.kinds == {41: "lots"} and lots.twins == []
    # were they really one flat (same floor, same lot), the pictures alone would group them, at any price
    rows[1].update(floor=1, reference=None, source="bienici", rent_cc=1900.0)
    same = groups(rows, hashes)
    assert same.groups == {41: 41, 42: 41} and same.kinds == {41: "same"}


# ---- stable group ids ----------------------------------------------------------------------------------
def test_group_ids_are_stable_over_time():
    hs = {i: [H[1], H[2]] for i in (4, 7, 9)}
    rows = [L(4), L(7, source="jinka"), L(9, source="inli")]
    first = dedup.compute(rows, hs)
    assert first.groups == {4: 4, 7: 4, 9: 4}                                  # new group: its smallest listing id
    # the oldest member leaves (other surface now): the group keeps its id for the others
    rows[0]["surface"] = 90.0
    second = dedup.compute(rows, hs, previous=first.groups)
    assert second.groups == {4: None, 7: 4, 9: 4}
    # an older listing joins an existing group: the id does not move to it
    hs.update({2: [H[1], H[2]], 20: [H[5], H[6]], 21: [H[5], H[6]]})
    rows += [L(2, source="cdchabitat"), L(20, insee="92025"), L(21, source="jinka", insee="92025")]
    third = dedup.compute(rows, hs, previous=second.groups)
    assert third.groups == {2: 4, 4: None, 7: 4, 9: 4, 20: 20, 21: 20}
    assert dedup.compute(rows, hs).groups[2] == 2                              # without memory it would have been 2


# ---- storage, command, read layer ------------------------------------------------------------------------
def insert(conn, **kw):
    rec = {"source": "bienici", "source_id": "x", "surface": 70.0, "rooms": 3, "insee": "78621", "postal_code": "78190",
           "city": "Trappes", "rent_cc": 1500.0, "status": "active", "photos": "[]", "url": "https://example.invalid/x",
           "first_seen_at": "2026-11-01T00:00:00Z", "last_seen_at": "2026-11-12T00:00:00Z", "updated_at": "2026-11-01T00:00:00Z"}
    rec.update(kw)
    cur = conn.execute(f"INSERT INTO listings({', '.join(rec)}) VALUES ({', '.join('?' * len(rec))})", list(rec.values()))
    conn.execute("INSERT INTO features(listing_id, computed_at, rules_version, data) VALUES (?, '2026-11-12T00:00:00Z', 1, '{}')",
                 (cur.lastrowid,))
    conn.commit()
    return cur.lastrowid


def set_hashes(conn, lid, hashes):
    """Fingerprints of a listing, as if its pictures had been downloaded and hashed."""
    conn.execute("UPDATE listings SET photos=? WHERE id=?",
                 (json.dumps([f"https://img.invalid/{lid}/{n}.jpg" for n in range(len(hashes))]), lid))
    conn.execute("DELETE FROM photo_hashes WHERE listing_id=?", (lid,))
    conn.executemany("INSERT INTO photo_hashes(listing_id, idx, url, phash, hashed_at) VALUES (?,?,?,?,'2026-11-12T00:00:00Z')",
                     [(lid, n, f"https://img.invalid/{lid}/{n}.jpg", photohash.to_hex(h)) for n, h in enumerate(hashes)])
    conn.commit()


def test_regroup_writes_the_tables_and_is_idempotent(conn, cfg):
    cfg.raw.setdefault("dedup", {})["enabled"] = True
    a = insert(conn, source_id="a", rent_cc=1650.0)
    b = insert(conn, source="jinka", source_id="b", rent_cc=1580.0)
    c = insert(conn, source_id="c")
    for i, hs in ((a, [H[1], H[2], H[3]]), (b, [H[3], H[2], H[8]]), (c, [H[5]])):
        set_hashes(conn, i, hs)
    res = dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    assert res.groups == {a: a, b: a, c: None}
    assert [tuple(r) for r in conn.execute("SELECT group_id, kind, n_members, created_at FROM dup_groups")] == [
        (a, "same", 2, "2026-11-12T10:00:00Z")]
    rows = {r["listing_id"]: dict(r) for r in conn.execute("SELECT * FROM listing_dups")}
    assert set(rows) == {a, b} and rows[b]["matched_id"] == a and rows[b]["basis"] == "photos" and rows[b]["n_photos"] == 2
    assert json.loads(rows[a]["evidence"])["rent_gap"] == 70.0
    assert dict(conn.execute("SELECT listing_id, dup_group FROM features").fetchall()) == {a: f"dup-{a}", b: f"dup-{a}", c: None}
    dedup.regroup(conn, cfg.raw, "2026-11-12T11:00:00Z")                      # nothing changed: nothing rewritten
    assert conn.execute("SELECT MAX(updated_at) FROM listing_dups").fetchone()[0] == "2026-11-12T10:00:00Z"
    # the pictures of b change: the group dissolves, every trace goes
    set_hashes(conn, b, [H[9]])
    dedup.regroup(conn, cfg.raw, "2026-11-12T12:00:00Z")
    assert conn.execute("SELECT COUNT(*) FROM dup_groups").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM listing_dups").fetchone()[0] == 0
    assert set(dict(conn.execute("SELECT listing_id, dup_group FROM features").fetchall()).values()) == {None}
    assert conn.execute("SELECT COUNT(*) FROM listing_history").fetchone()[0] == 0     # per-publication history untouched


def fake_cache(pictures: dict):
    """Stand-in for enrich.cache_photos: writes the given pictures as if downloaded, and records what was asked."""
    asked = []

    def cache(cfg, listing):
        folder = (cfg.base / cfg.raw["enrich"]["photo_dir"]).resolve() / str(listing["id"])
        folder.mkdir(parents=True, exist_ok=True)
        manifest = {}
        for n, url in enumerate(listing["photos"], 1):
            asked.append(url)
            im = pictures.get(url)
            manifest[url] = f"photo_{n}.jpg" if im is not None else ""
            if im is not None:
                (folder / f"photo_{n}.jpg").write_bytes(jpeg(im).getvalue())
        (folder / "manifest.json").write_text(json.dumps(manifest))
        return []
    cache.asked = asked
    return cache


def test_dedup_run_fingerprints_new_listings_once_and_never_contacts_forbidden_sites(conn, cfg):
    cfg.raw["dedup"].update(enabled=True, fetch_photos=True)
    u = lambda *names: json.dumps([f"https://img.invalid/{n}.jpg" for n in names])
    a = insert(conn, source_id="a", photos=u("p1", "p2", "gone"), rent_cc=1650.0)
    b = insert(conn, source="jinka", source_id="b", photos=u("p2b", "p1b"), rent_cc=1580.0)
    lbc = insert(conn, source="leboncoin", source_id="m1", photos=u("p1", "p2"))                     # alert e-mail
    quoted = insert(conn, source="jinka", source_id="q", photos=json.dumps(["https://img.leboncoin.fr/x.jpg",
                                                                            "https://v.seloger.com/y.jpg"]))
    pics = {"https://img.invalid/p1.jpg": picture(1), "https://img.invalid/p2.jpg": picture(2),
            "https://img.invalid/p1b.jpg": picture(1).resize((320, 240)), "https://img.invalid/p2b.jpg": picture(2)}
    cache = fake_cache(pics)
    stats, res = dedupcmd.run(conn, cfg, cache=cache, sleep=lambda s: None)
    gal = stats.pop("gallery")              # merged galleries (test_gallery.py): the cached files are read, nothing is asked
    assert stats == {"listings": 4, "hashed": 4, "fetched_listings": 2, "left": 0}
    assert (gal["cached"], gal["failed"], gal["fetched"], gal["left"]) == (4, 1, 0, 0)
    assert sorted(cache.asked) == sorted(json.loads(u("p1", "p2", "gone")) + json.loads(u("p2b", "p1b")))
    assert not any("leboncoin" in x or "seloger" in x for x in cache.asked)
    assert res.groups == {a: a, b: a, lbc: None, quoted: None}
    rows = [tuple(r) for r in conn.execute("SELECT listing_id, idx, phash IS NOT NULL FROM photo_hashes ORDER BY 1, 2")]
    # pictures that may not be fetched are recorded as unusable, so that nothing ever asks for them
    assert rows == [(a, 0, 1), (a, 1, 1), (a, 2, 0), (b, 0, 1), (b, 1, 1), (lbc, 0, 0), (lbc, 1, 0), (quoted, 0, 0), (quoted, 1, 0)]
    # second run: nothing is asked again; a changed photo set is fingerprinted again
    cache.asked.clear()
    stats, _ = dedupcmd.run(conn, cfg, cache=cache, sleep=lambda s: None)
    assert cache.asked == [] and stats["fetched_listings"] == 0
    conn.execute("UPDATE listings SET photos=? WHERE id=?", (u("p1"), b))
    conn.commit()
    stats, res = dedupcmd.run(conn, cfg, cache=cache, sleep=lambda s: None, max_fetch_listings=5)
    assert stats["listings"] == 1 and stats["fetched_listings"] == 1
    # its only photo left is in the other's gallery, same surface and rooms: still that flat (evidence `contained`)
    assert res.groups[b] == a and res.evidence[b]["basis"] == "contained"
    assert dedup.regroup(conn, {"dedup": {**cfg.raw["dedup"], "contain_basis": False}}, "2026-11-12T12:00:00Z").groups[b] is None
    # kill switch: fingerprints still kept up to date, groups left as they are
    cfg.raw["dedup"]["enabled"] = False
    assert dedupcmd.run(conn, cfg, cache=cache, sleep=lambda s: None)[1] is None


def test_read_layer_gives_one_flat_with_its_publications(conn, cfg):
    cfg.raw.setdefault("dedup", {})["enabled"] = True
    kw = dict(description=DESC, floor=2)
    dear = insert(conn, source_id="dear", rent_cc=1650.0, dpe="C", year_built=1998, **kw)
    cheap = insert(conn, source="jinka", source_id="cheap", rent_cc=1580.0, **kw)
    gone = insert(conn, source="inli", source_id="gone", rent_cc=1500.0, status="removed", removed_at="2026-11-05T00:00:00Z",
                  first_seen_at="2026-10-20T00:00:00Z", **kw)
    alone = insert(conn, source_id="alone", surface=95.0)
    for i in (dear, cheap, gone):
        set_hashes(conn, i, [H[1], H[2]])
    dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    ls = {l["id"]: l for l in readlayer.load_listings(cfg.db_path, cfg)}
    assert ls[alone]["dup"] is None and ls[dear]["dup_group"] == ls[cheap]["dup_group"] == ls[gone]["dup_group"] == f"dup-{dear}"
    d = ls[dear]["dup"]
    assert d["primary_id"] == cheap and d["primary"] is False and ls[cheap]["dup"]["primary"] is True      # cheapest still online
    assert d["n"] == 3 and d["kind"] == "same" and d["basis"] == "photos" and d["n_photos"] == 2
    assert [(p["id"], p["rent"], p["rent_diff"], p["status"], p["primary"]) for p in d["publications"]] == [
        (cheap, 1580.0, 0.0, "active", True), (dear, 1650.0, 70.0, "active", False), (gone, 1500.0, -80.0, "removed", False)]
    # the flat is online as long as one publication is, and known since the first one
    assert d["flat"] == {"status": "active", "first_seen_at": "2026-10-20T00:00:00Z", "removed_at": None}
    # a status filter keeps the group's view; the slim view and the one-listing view carry it too
    act = readlayer.load_listings(cfg.db_path, cfg, statuses=["removed"])
    assert [l["id"] for l in act] == [gone] and act[0]["dup"]["primary_id"] == cheap
    assert readlayer.slim(ls[dear])["dup"] == d and readlayer.get_listing(dear, cfg.db_path, cfg)["dup"] == d
    assert readlayer.get_listing(alone, cfg.db_path, cfg)["dup"] is None
    # every publication removed: the flat is removed at the LAST removal
    conn.execute("UPDATE listings SET status='removed', removed_at='2026-11-10T00:00:00Z' WHERE id=?", (dear,))
    conn.execute("UPDATE listings SET status='removed', removed_at='2026-11-08T00:00:00Z' WHERE id=?", (cheap,))
    conn.commit()
    flat = readlayer.get_listing(gone, cfg.db_path, cfg)["dup"]["flat"]
    assert flat == {"status": "removed", "first_seen_at": "2026-10-20T00:00:00Z", "removed_at": "2026-11-10T00:00:00Z"}


def test_primary_choice_ties():
    m = lambda i, **kw: dict({"id": i, "source": "bienici", "status": "active", "rent_cc": 1500.0, "photos": []}, **kw)
    pick = lambda *ms: readlayer.choose_primary(list(ms))["id"]
    assert pick(m(1, rent_cc=1600.0), m(2, rent_cc=1590.0)) == 2
    assert pick(m(1, rent_cc=1376.15), m(2, source="jinka", rent_cc=1376.0)) == 1          # a rounding is not a price: direct site
    assert pick(m(1), m(2, dpe="C", floor=2)) == 2                                         # same price: best documented
    assert pick(m(1, status="removed", rent_cc=1000.0), m(2, status="missing", rent_cc=1200.0), m(3, rent_cc=1700.0)) == 3
    assert pick(m(1, rent_cc=None, rent_hc=1400.0, charges=150.0), m(2, rent_cc=1540.0)) == 2
    # complete totals (rent + energy) are compared when every candidate has one; else the rents
    assert pick(m(1, rent_cc=1500.0, total_cost_month=1640, total_cost_complete=True),
                m(2, rent_cc=1510.0, total_cost_month=1600, total_cost_complete=True)) == 2
    assert pick(m(1, rent_cc=1500.0, total_cost_month=1640, total_cost_complete=True),
                m(2, rent_cc=1510.0, total_cost_month=1510, total_cost_complete=False)) == 1


def test_read_layer_tolerates_a_database_without_the_new_tables(conn, cfg):
    a = insert(conn, source_id="a")
    b = insert(conn, source="inli", source_id="b", rent_cc=1400.0)
    conn.execute("UPDATE features SET dup_group='dup-1'")
    for t in ("listing_dups", "dup_groups", "photo_hashes"):
        conn.execute(f"DROP TABLE {t}")
    conn.commit()
    ls = {l["id"]: l for l in readlayer.load_listings(cfg.db_path, cfg)}
    assert ls[a]["dup"]["primary_id"] == b and ls[a]["dup"]["basis"] is None and ls[a]["dup"]["kind"] == "same"
    assert readlayer.export_slim(cfg.db_path, cfg)["count"] == 2


def test_dedup_command_and_report(conn, cfg, tmp_path, capsys):
    a = insert(conn, source_id="a", rent_cc=1650.0, floor=1)
    b = insert(conn, source="jinka", source_id="b", rent_cc=1580.0, floor=1)
    c = insert(conn, source="inli", source_id="c", floor=1)
    d = insert(conn, source="inli", source_id="d", floor=3)
    for i in (a, b, c, d):
        set_hashes(conn, i, [H[1], H[2]] if i in (a, b) else [H[5], H[6]])
    conn.close()
    text = Path(cfg.base / "config.toml").read_text(encoding="utf-8")
    assert re.search(r'(?m)^db = ".*"', text) and "\n[dedup]\n" in text
    # the test fixes the settings it depends on, whatever the live config says
    text = re.sub(r"(?m)^group_twin_lots\s*=\s*\w+", "group_twin_lots = false", text)
    text = re.sub(r"(?m)^(\[dedup\]\n)enabled\s*=\s*\w+", r"\1enabled = true", text)
    conf = tmp_path / "config.toml"
    conf.write_text(re.sub(r'(?m)^db = ".*"', f'db = "{cfg.db_path}"', text)
                    .replace("\n[dedup]\n", "\n[dedup]\nenabled = true\n#"), encoding="utf-8")
    assert main(["--config", str(conf), "dedup", "--no-fetch", "--report"]) == 0
    out = capsys.readouterr().out
    assert "dedup: 1 groups, 2 listings in a group, 1 twin-lot pairs left apart" in out
    assert f"group dup-{a} (same, 2 publications, rents 1580..1650 EUR)" in out
    assert "2 photos in common" in out and "rent gap 70 EUR" in out and "[floor]" in out


def test_collect_refreshes_the_groups_at_its_end_unless_switched_off(conn, cfg, monkeypatch):
    a = insert(conn, source_id="a", reference="LOT-123456")
    b = insert(conn, source="jinka", source_id="b", reference="LOT-123456", photos='["https://img.invalid/b.jpg"]')
    asked = []
    monkeypatch.setattr("appart.enrich.cache_photos", lambda cfg, listing, **kw: asked.append(listing["id"]) or [])
    cfg.raw["dedup"]["enabled"] = False
    dedupcmd.after_collect(conn, cfg)
    assert conn.execute("SELECT COUNT(*) FROM listing_dups").fetchone()[0] == 0 and asked == []
    cfg.raw["dedup"].update(enabled=True, fetch_photos=True, max_photo_fetch_listings_per_run=1)
    dedupcmd.after_collect(conn, cfg)
    assert asked == [b]                                             # one listing has pictures to fetch
    assert {r[0] for r in conn.execute("SELECT listing_id FROM listing_dups")} == {a, b}
    assert conn.execute("SELECT dup_group FROM features WHERE listing_id=?", (b,)).fetchone()[0] == f"dup-{a}"
