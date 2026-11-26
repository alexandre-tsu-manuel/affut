"""Merged gallery of a flat published several times: the pure rule (`gallery.merge`), the fingerprint step
(`gallery.refresh`: files and downloads, never a blocked host), the read layer and the enrichment input."""
import io
import json
from pathlib import Path

import pytest
from PIL import Image

from appart import dedupcmd, enrich, readlayer
from appart.features import dedup, gallery, photohash
from appart.features.gallery import Rule
from test_dedup import DESC, H, insert, jpeg, picture, set_hashes

U = "https://img.invalid/"


def M(i, photos, source="bienici", status="active", **kw):
    return {"id": i, "source": source, "source_id": f"s{i}", "status": status, "photos": list(photos), **kw}


def row(h, w=800, ht=600, size=None, v=None, generic=False, state="ok"):
    return {"state": state, "h": h, "v": h if v is None else v, "w": w, "ht": ht, "bytes": size or w * ht // 10, "generic": generic}


def urls(merged):
    return [e["url"] for e in merged]


def near(h, bits=2):
    return h ^ ((1 << bits) - 1)


def test_union_keeps_every_different_photo_and_collapses_copies_on_the_larger_one():
    a = M(1, [U + "a1", U + "a2", U + "a3"])
    b = M(2, [U + "b1", U + "b2", U + "b3"], source="jinka")
    rows = {1: {U + "a1": row(H[1]), U + "a2": row(H[2]), U + "a3": row(H[3])},
            2: {U + "b1": row(near(H[1]), 1600, 1200), U + "b2": row(H[5]), U + "b3": row(near(H[3]), 400, 300)}}
    out = gallery.merge([a, b], a, rows)
    # H1: the copy of b is larger; H5 exists in b only and follows the photo it followed there; H3: a's copy is larger
    assert urls(out) == [U + "b1", U + "b2", U + "a2", U + "a3"]
    assert [e["from"] for e in out] == [2, 2, 1, 1]
    assert [[s["id"] for s in e["sources"]] for e in out] == [[1, 2], [2], [1], [1, 2]]
    assert out[0]["sources"] == [{"id": 1, "idx": 0}, {"id": 2, "idx": 0}] and (out[0]["width"], out[0]["height"]) == (1600, 1200)
    assert all(e["verified"] for e in out)
    # the card showed 3 photos (the primary's); the union has 4, and nothing of either publication is lost
    assert gallery.merge([b, a], a, rows) == out                               # whatever the order the members come in


def test_best_copy_resolution_then_file_size_then_local_then_primary():
    a, b = M(1, [U + "a"]), M(2, [U + "b"], source="jinka")
    pick = lambda ra, rb, primary=a: gallery.merge([a, b], primary, {1: {U + "a": ra}, 2: {U + "b": rb}})[0]["url"]
    assert pick(row(H[1], 800, 600), row(H[1], 1024, 768)) == U + "b"                 # resolution
    assert pick(row(H[1], size=90_000), row(H[1], size=50_000)) == U + "a"            # same size: the heavier file (less compressed)
    assert pick(row(H[1]), row(H[1])) == U + "a" and pick(row(H[1]), row(H[1]), primary=b) == U + "b"    # then the primary's
    rel = "api/capture/photo/leboncoin/s3/x.jpg"
    c = M(3, [rel], source="leboncoin", photos_origin="captured")
    out = gallery.merge([a, c], a, {1: {U + "a": row(H[1])}, 3: {rel: row(H[1])}})
    assert urls(out) == [rel]                                                        # equal pictures: the file held here


def test_two_different_rooms_are_never_one_photo():
    a, b = M(1, [U + "a"]), M(2, [U + "b"], source="jinka")
    both = lambda ra, rb: len(gallery.merge([a, b], a, {1: {U + "a": ra}, 2: {U + "b": rb}})) == 2
    rule = Rule()
    assert both(row(H[1]), row(H[1] ^ ((1 << (rule.max_hamming + 1)) - 1)))                 # one bit beyond the threshold
    assert not both(row(H[1]), row(H[1] ^ ((1 << rule.max_hamming) - 1)))
    assert both(row(H[1], v=0), row(H[1], v=(1 << (rule.max_vhamming + 1)) - 1))            # the second fingerprint disagrees
    assert both(row(H[1], 800, 600), row(H[1], 600, 800))                                   # other proportions: not a re-encoded copy
    # no chaining: x ~ y and y ~ z do not make x and z one photo (each is compared with the first of its cluster)
    x, y, z = H[1], H[1] ^ 0b111111, H[1] ^ 0b111111111111
    c = M(3, [U + "c"], source="inli")
    out = gallery.merge([a, b, c], a, {1: {U + "a": row(x)}, 2: {U + "b": row(y)}, 3: {U + "c": row(z)}})
    assert urls(out) == [U + "a", U + "c"]


def test_real_files_a_resized_reencoded_copy_is_the_same_photo_another_picture_is_not(tmp_path):
    def fp(name, im, quality=85):
        (tmp_path / name).write_bytes(jpeg(im, quality).getvalue())
        f = gallery.fingerprint(tmp_path / name)
        return row(int(f["phash"], 16), f["width"], f["height"], f["bytes"], int(f["vhash"], 16))
    big, small, other = fp("a.jpg", picture(1, (1280, 960))), fp("b.jpg", picture(1, (1280, 960)).resize((640, 480)), 60), fp("c.jpg", picture(2))
    assert (big["w"], big["ht"]) == (1280, 960) and big["bytes"] == (tmp_path / "a.jpg").stat().st_size
    a, b = M(1, [U + "small", U + "other"]), M(2, [U + "big"], source="jinka")
    out = gallery.merge([a, b], a, {1: {U + "small": small, U + "other": other}, 2: {U + "big": big}})
    assert urls(out) == [U + "big", U + "other"]
    (tmp_path / "blank.jpg").write_bytes(jpeg(Image.new("RGB", (300, 200), (255, 255, 255))).getvalue())
    assert gallery.fingerprint(tmp_path / "blank.jpg")["state"] == "blank" and gallery.fingerprint(tmp_path / "absent.jpg") is None


def test_removed_publication_keeps_its_unique_photo_and_a_live_copy_is_preferred():
    a = M(1, [U + "a1", U + "a2"])
    gone = M(2, [U + "g1", U + "g-only"], source="inli", status="removed")
    rows = {1: {U + "a1": row(H[1], 800, 600), U + "a2": row(H[2])},
            2: {U + "g1": row(H[1], 1600, 1200), U + "g-only": row(H[7])}}
    out = gallery.merge([a, gone], a, rows)
    assert urls(out) == [U + "a1", U + "g-only", U + "a2"]         # the only copy of g-only is the removed publication's
    assert out[0]["from"] == 1                                     # larger, but its address may be dead: the one online wins
    assert [s["id"] for s in out[1]["sources"]] == [2]


def test_photo_that_cannot_be_checked_is_kept_as_different():
    a = M(1, [U + "a1", U + "failed", U + "a3"])
    sl = M(2, ["https://mms.seloger.com/x/11111111-2222-3333-4444-555555555555.jpg",
               "https://mms.seloger.com/y/aaaaaaaa-2222-3333-4444-555555555555.jpg"], source="seloger", photos_origin="remote")
    rows = {1: {U + "a1": row(H[1]), U + "failed": row(None, state="failed"), U + "a3": row(None, state="blank")}}
    out = gallery.merge([a, sl], a, rows)
    assert urls(out) == a["photos"] + sl["photos"]                 # nothing dropped; the unverifiable ones after the others
    assert [e["verified"] for e in out] == [True, False, False, False, False]
    # the same address, or the same picture key of one site, is one photo even without a fingerprint
    twin = M(3, ["https://v.seloger.com/s/width=1200/visuels/11111111-2222-3333-4444-555555555555.jpg", sl["photos"][1]],
             source="seloger", photos_origin="remote")
    out = gallery.merge([a, sl, twin], a, rows)
    assert len(out) == 5 and [s["id"] for s in out[3]["sources"]] == [2, 3]
    # beyond the cap per listing a photo is never looked at: kept, unverified
    capped = gallery.merge([a, M(4, [U + "b1", U + "b2"], source="jinka")], a,
                           {**rows, 4: {U + "b1": row(H[1])}}, Rule(max_photos=1))
    assert urls(capped) == [U + "a1", U + "b2", U + "failed", U + "a3"]
    # a result-card thumbnail (a small copy of a photo of the ad) adds nothing when real galleries exist
    thumb = M(5, ["https://img.leboncoin.fr/t.jpg"], source="leboncoin", photos_origin="thumbnail")
    assert urls(gallery.merge([a, thumb], a, rows)) == a["photos"]
    assert urls(gallery.merge([thumb, M(6, [], source="jinka")], thumb, {})) == thumb["photos"]


def test_not_merged_while_a_photo_is_still_to_look_at():
    a, b = M(1, [U + "a1"]), M(2, [U + "b1"], source="jinka")
    assert gallery.merge([a, b], a, {1: {U + "a1": row(H[1])}}) is None            # b1 may be fetched and was not yet
    lbc = M(3, ["api/capture/photo/leboncoin/s3/x.jpg"], source="leboncoin")
    assert gallery.merge([a, lbc], a, {1: {U + "a1": row(H[1])}}) is None          # an uploaded file not fingerprinted yet
    blocked = M(4, ["https://img.leboncoin.fr/x.jpg"], source="jinka")             # never requested: nothing to wait for
    assert len(gallery.merge([a, blocked], a, {1: {U + "a1": row(H[1])}})) == 2


def test_order_primary_backbone_extras_after_the_photo_they_followed_and_stable():
    a = M(1, [U + "a1", U + "a2", U + "plan", U + "a4"])
    b = M(2, [U + "b-first", U + "b1", U + "b-x", U + "b-y", U + "b4", U + "b-z"], source="jinka")
    c = M(3, [U + "c2", U + "c-x"], source="inli")
    rows = {1: {U + "a1": row(H[1]), U + "a2": row(H[2]), U + "plan": row(H[3]), U + "a4": row(H[4])},
            2: {U + "b-first": row(H[5]), U + "b1": row(H[1]), U + "b-x": row(H[6]), U + "b-y": row(H[7]), U + "b4": row(H[4]),
                U + "b-z": row(H[8])},
            3: {U + "c2": row(H[2]), U + "c-x": row(H[9])}}
    want = [U + "a1", U + "b-x", U + "b-y", U + "a2", U + "c-x", U + "plan", U + "a4", U + "b-z", U + "b-first"]
    out = gallery.merge([a, b, c], a, rows)
    assert urls(out) == want                                        # the plan stays third of the primary's photos
    assert urls(gallery.merge([c, b, a], a, rows)) == want and urls(gallery.merge([b, a, c], a, rows)) == want
    # another primary: another backbone
    assert urls(gallery.merge([a, b, c], b, rows))[:2] == [U + "b-first", U + "b1"]


def test_generic_pictures_are_never_a_real_photo_and_a_repeated_logo_is_shown_once():
    logo = H[10]
    a = M(1, [U + "a1", U + "logo-a", U + "logo-a2"])
    b = M(2, [U + "b1", U + "logo-b"], source="jinka")
    rows = {1: {U + "a1": row(H[1]), U + "logo-a": row(logo, generic=True), U + "logo-a2": row(logo, generic=True)},
            2: {U + "b1": row(near(logo, 1)), U + "logo-b": row(near(logo, 1), generic=True)}}
    out = gallery.merge([a, b], a, rows)
    # b1 is a real photo that happens to look like the logo: kept; the three logos are one entry
    assert urls(out) == [U + "a1", U + "b1", U + "logo-a"]                # ... after the real photos, and called a logo
    assert [s["id"] for s in out[2]["sources"]] == [1, 2] and [e["kind"] for e in out] == [None, None, "logo"]
    # two generic pictures that merely look alike (two energy labels) stay two
    rows[2][U + "logo-b"] = row(near(logo, 4), generic=True)
    assert len(gallery.merge([a, b], a, rows)) == 4


# ---- the fingerprint step ------------------------------------------------------------------------------------------
class Resp:
    def __init__(self, body=b"", status=200, location=None):
        self.body, self.status_code, self.headers = body, status, ({"Location": location} if location else {})

    def iter_content(self, n):
        for i in range(0, len(self.body), n):
            yield self.body[i:i + n]

    def close(self):
        pass


class Session:
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def get(self, url, **kw):
        self.asked.append(url)
        assert kw.get("allow_redirects") is False and set(kw["headers"]) == {"User-Agent", "Accept"}
        a = self.answers.get(url, Resp(status=404))
        return a if isinstance(a, Resp) else Resp(a)


def jpg(seed, size=(640, 480), quality=85):
    im = picture(seed)
    return jpeg(im if size == im.size else im.resize(size), quality).getvalue()


def group(conn, cfg, *ids):
    for i in ids:
        set_hashes_keep_photos(conn, i, [H[1], H[2]])
    res = dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    assert len({res.groups[i] for i in ids}) == 1 and res.groups[ids[0]] is not None
    return res


def set_hashes_keep_photos(conn, lid, hashes):
    """Fingerprints of the first photos (what groups two listings) without touching `listings.photos`."""
    conn.execute("DELETE FROM photo_hashes WHERE listing_id=?", (lid,))
    conn.executemany("INSERT INTO photo_hashes(listing_id, idx, url, phash, hashed_at) VALUES (?,?,?,?,'2026-11-12T00:00:00Z')",
                     [(lid, n, f"{U}first/{lid}/{n}.jpg", photohash.to_hex(h)) for n, h in enumerate(hashes)])
    conn.commit()


def test_refresh_fetches_once_politely_and_never_a_blocked_host(conn, cfg):
    cfg.raw["dedup"].update(enabled=True, fetch_photos=True)
    pa = [U + "a/1.jpg", U + "a/2.jpg", U + "a/moved.jpg", U + "a/gone.jpg", U + "a/page.html"]
    pb = [U + "b/1.jpg", "https://img.leboncoin.fr/api/v1/x.jpg", "https://mms.seloger.com/y.jpg", "https://to-blocked.invalid/r.jpg"]
    a = insert(conn, source_id="a", photos=json.dumps(pa), rent_cc=1650.0)
    b = insert(conn, source="jinka", source_id="b", photos=json.dumps(pb), rent_cc=1580.0)
    alone = insert(conn, source_id="alone", surface=40.0, rooms=2, photos=json.dumps([U + "alone/1.jpg"]))      # published once, outside the hard cuts
    group(conn, cfg, a, b)
    # the first photo of `a` is already in the photo cache of the enrichment: read there, not asked again
    folder = gallery.photo_folder(cfg, a)
    folder.mkdir(parents=True)
    (folder / "photo_1.jpg").write_bytes(jpg(1))
    (folder / "manifest.json").write_text(json.dumps({pa[0]: "photo_1.jpg"}))
    s = Session({pa[1]: jpg(2), pa[2]: Resp(status=302, location="https://cdn.invalid/moved.jpg"), "https://cdn.invalid/moved.jpg": jpg(3),
                 pa[4]: b"<html>", pb[0]: jpg(1, (320, 240)), pb[3]: Resp(status=301, location="https://img.leboncoin.fr/z.jpg")})
    slept = []
    stats = gallery.refresh(conn, cfg, session=s, sleep=slept.append, pause=0.5, workers=1)
    assert sorted(s.asked) == sorted([pa[1], pa[2], "https://cdn.invalid/moved.jpg", pa[3], pa[4], pb[0], pb[3]])
    assert not any("leboncoin" in u or "seloger" in u for u in s.asked)              # not even through a redirect
    assert (stats["cached"], stats["fetched"], stats["gone"], stats["failed"], stats["never"], stats["left"]) == (1, 3, 1, 2, 2, 0)
    assert slept == [0.5] * 4                              # 5 photos on one host: a pause between two; the other host: one request
    got = {r["url"]: dict(r) for r in conn.execute("SELECT * FROM photo_gallery")}
    assert {u: r["state"] for u, r in got.items()} == {pa[0]: "ok", pa[1]: "ok", pa[2]: "ok", pa[3]: "gone", pa[4]: "failed",
                                                      pb[0]: "ok", pb[3]: "failed"}
    assert (got[pa[1]]["width"], got[pa[1]]["height"]) == (640, 480) and got[pb[0]]["width"] == 320 and got[pa[1]]["bytes"] > 1000
    assert got[pa[0]]["phash"] == photohash.to_hex(photohash.dhash(io.BytesIO(jpg(1)))) and len(got[pa[0]]["vhash"]) == 16
    assert not any(str(alone) == p.name for p in gallery.photo_folder(cfg, a).parent.iterdir())     # a flat published once: nothing fetched
    assert sorted(p.name for p in folder.iterdir() if p.name.startswith("g_")) == sorted(
        gallery._file_stem(u) + ".jpg" for u in (pa[1], pa[2]))
    # second pass: every photo was tried once, nothing is asked again
    s.asked.clear()
    assert gallery.refresh(conn, cfg, session=s, sleep=slept.append)["fetched"] == 0 and s.asked == []
    # the read layer: a's 5 photos and b's 4; the two living rooms are one (a's copy is larger), nothing else is dropped
    ls = {l["id"]: l for l in readlayer.load_listings(cfg.db_path, cfg)}
    merged = ls[a]["photos_merged"]
    assert ls[b]["dup"]["primary"] and merged is ls[b]["photos_merged"] and ls[alone]["photos_merged"] is None
    assert urls(merged) == [pa[0], pa[1], pa[2], pa[3], pa[4], pb[1], pb[2], pb[3]]
    assert [e["verified"] for e in merged] == [True, True, True, False, False, False, False, False]
    assert ls[a]["photos"] == pa and ls[b]["photos"] == pb                           # each publication keeps its own gallery
    assert readlayer.get_listing(a, cfg.db_path, cfg)["photos_merged"] == merged
    slim = readlayer.slim(ls[a])
    assert slim["photo_count_merged"] == 8 and [e["url"] for e in slim["photos_merged"]] == urls(merged[:3]) and slim["photo_count"] == 5


def test_budget_no_fetch_and_the_collect_step(conn, cfg, monkeypatch):
    monkeypatch.setattr("appart.enrich.cache_photos", lambda cfg, listing, **kw: [])     # the first-photos cache: not this test's subject
    cfg.raw["dedup"].update(enabled=True, fetch_photos=True, gallery_fetch_photos_per_run=2)
    pa, pb = [U + f"a/{n}.jpg" for n in range(3)], [U + f"b/{n}.jpg" for n in range(2)]
    a = insert(conn, source_id="a", photos=json.dumps(pa), rent_cc=1650.0)
    b = insert(conn, source="jinka", source_id="b", photos=json.dumps(pb), rent_cc=1580.0)
    group(conn, cfg, a, b)
    s = Session({u: jpg(n + 1) for n, u in enumerate(pa + pb)})
    assert gallery.refresh(conn, cfg, fetch=False, session=s)["left"] == 5 and s.asked == []
    assert readlayer.load_listings(cfg.db_path, cfg)[0]["photos_merged"] is None      # nothing looked at yet: own photos, as before
    st = gallery.refresh(conn, cfg, budget=2, session=s, sleep=lambda x: None)
    assert (st["fetched"], st["left"]) == (2, 3) and len(s.asked) == 2
    st = gallery.refresh(conn, cfg, budget=None, session=s, sleep=lambda x: None)
    assert (st["fetched"], st["left"]) == (3, 0) and len(set(s.asked)) == 5
    assert len(readlayer.load_listings(cfg.db_path, cfg)[0]["photos_merged"]) == 5
    # the dedup command step: no download unless asked (`dedup --photos-all`), and never with fetch_photos = false
    import shutil
    conn.execute("DELETE FROM photo_gallery")
    conn.commit()
    for i in (a, b):
        shutil.rmtree(gallery.photo_folder(cfg, i))
    asked = []
    monkeypatch.setattr(gallery, "download", lambda cfg, lid, url, session=None: (asked.append(url), (None, "failed"))[1])
    monkeypatch.setattr(gallery.time, "sleep", lambda x: None)
    stats, _ = dedupcmd.run(conn, cfg, fetch=False, sleep=lambda x: None)
    assert asked == [] and stats["gallery"]["left"] == 5
    cfg.raw["dedup"]["fetch_photos"] = False
    dedupcmd.run(conn, cfg, gallery_budget=None, sleep=lambda x: None)
    assert asked == []
    cfg.raw["dedup"]["fetch_photos"] = True
    dedupcmd.after_collect(conn, cfg)                                             # the hourly step: its budget only
    assert len(asked) == 2


def test_uploaded_pictures_are_fingerprinted_from_the_files_and_generic_ones_flagged(conn, cfg):
    from test_captures import picture as cap_picture
    cfg.raw["dedup"].update(enabled=True, fetch_photos=True)
    root = Path(cfg.raw["captures"]["dir"]) / "photos" / "leboncoin" / "777"
    root.mkdir(parents=True)
    index = []
    for n, seed in enumerate((1, 2, 3)):
        (root / f"{seed}.jpg").write_bytes(jpg(seed, (800, 600)))
        index.append({"url": f"https://img.leboncoin.fr/api/v1/lbcpb1/images/aa/bb/{seed:040x}.jpg", "file": f"{seed}.jpg", "order": n,
                      "kind": "gallery", "width": 800, "height": 600, "bytes": 1})
    (root / "index.json").write_text(json.dumps(index))
    lbc = insert(conn, source="leboncoin", source_id="777", photos=json.dumps([i["url"] for i in index]), rent_cc=1500.0,
                 detail_fetched_at="2026-11-12T00:00:00Z")
    pb = [U + "b/1.jpg", U + "b/4.jpg", U + "b/logo.jpg"]
    b = insert(conn, source_id="b", photos=json.dumps(pb), rent_cc=1580.0)
    group(conn, cfg, lbc, b)
    # the agency logo is also the first photo of listings of three other communes
    logo = jpg(11)
    for n, insee in enumerate(("92000", "93000", "95000")):
        other = insert(conn, source_id=f"o{n}", insee=insee, postal_code=insee, surface=30.0 + n)
        set_hashes_keep_photos(conn, other, [photohash.dhash(io.BytesIO(logo))])
    s = Session({pb[0]: jpg(1, (640, 480)), pb[1]: jpg(4), pb[2]: logo})
    st = gallery.refresh(conn, cfg, session=s, sleep=lambda x: None)
    assert (st["local"], st["fetched"]) == (3, 3) and not any("leboncoin" in u for u in s.asked)
    rel = [f"api/capture/photo/leboncoin/777/{n}.jpg" for n in (1, 2, 3)]
    got = {r["url"]: dict(r) for r in conn.execute("SELECT * FROM photo_gallery")}
    assert set(got) == set(rel) | set(pb) and got[rel[0]]["width"] == 800 and got[pb[2]]["generic"] == 1 and got[pb[1]]["generic"] == 0
    ls = {l["id"]: l for l in readlayer.load_listings(cfg.db_path, cfg)}
    assert ls[lbc]["photos"] == rel and ls[lbc]["photos_origin"] == "captured"
    merged = ls[lbc]["photos_merged"]
    # the uploaded 800 px copy of photo 1 wins over the 640 px one; photo 4 and the logo exist on the other site only
    assert urls(merged) == [rel[0], pb[1], rel[1], rel[2], pb[2]]                    # the logo last
    assert [e["from"] for e in merged] == [lbc, b, lbc, lbc, b] and merged[-1]["kind"] == "logo"
    assert ls[b]["photos"] == pb and ls[b]["photos_kinds"] == [None, None, "logo"] and ls[b]["photos_pos"] == [0, 1, 2]


# ---- the read layer follows the groups -----------------------------------------------------------------------------
def fill(conn, lid, photos: dict):
    """Photos of a listing with their fingerprints, as `refresh` would have stored them: {name: (hash, width)}."""
    conn.execute("UPDATE listings SET photos=? WHERE id=?", (json.dumps([U + n for n in photos]), lid))
    conn.executemany("INSERT OR REPLACE INTO photo_gallery(listing_id, url, state, phash, vhash, width, height, bytes, generic, checked_at) "
                     "VALUES (?,?,'ok',?,?,?,?,?,0,'x')",
                     [(lid, U + n, photohash.to_hex(h), photohash.to_hex(h), w, w * 3 // 4, w * 100) for n, (h, w) in photos.items()])
    conn.commit()


def test_lots_group_never_mixes_the_photos_of_two_flats(conn, cfg):
    cfg.raw["dedup"].update(enabled=True, group_twin_lots=True)
    kw = dict(description=DESC)
    lot1 = insert(conn, source_id="lot1", floor=1, rent_cc=1500.0, **kw)
    lot1j = insert(conn, source="jinka", source_id="lot1j", floor=1, rent_cc=1500.0, **kw)
    lot2 = insert(conn, source_id="lot2", floor=2, rent_cc=1520.0, **kw)
    for i in (lot1, lot1j, lot2):
        set_hashes_keep_photos(conn, i, [H[1], H[2], H[3]])
    res = dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    assert len({res.groups[i] for i in (lot1, lot1j, lot2)}) == 1 and res.kinds[res.groups[lot1]] == "lots"
    fill(conn, lot1, {"l1-a": (H[1], 800), "l1-b": (H[2], 800)})
    fill(conn, lot1j, {"l1j-a": (H[1], 1200), "l1j-c": (H[5], 800)})
    fill(conn, lot2, {"l2-a": (H[1], 2000), "l2-own": (H[6], 800)})
    ls = {l["id"]: l for l in readlayer.load_listings(cfg.db_path, cfg)}
    assert ls[lot1]["dup"]["n_flats"] == 2 and ls[lot1]["dup"]["flat_id"] == ls[lot1j]["dup"]["flat_id"] != ls[lot2]["dup"]["flat_id"]
    merged = urls(ls[lot1]["photos_merged"])
    assert sorted(merged) == sorted([U + "l1j-a", U + "l1-b", U + "l1j-c"])           # lot 1: its two publications only
    assert ls[lot1j]["photos_merged"] == ls[lot1]["photos_merged"]
    assert ls[lot2]["photos_merged"] is None                                          # lot 2 is published once: its own photos
    assert not any("l2-" in u for u in merged)                                        # not even the larger copy of the shared photo
    assert gallery.targets(conn) and {t["id"] for t in gallery.targets(conn)} == {lot1, lot1j}


def test_merged_gallery_follows_a_decision_at_once(conn, cfg):
    from appart import dupreview
    cfg.raw["dedup"].update(enabled=True)
    a = insert(conn, source_id="a", rent_cc=1650.0, description=DESC)
    b = insert(conn, source="jinka", source_id="b", rent_cc=1580.0, description=DESC)
    group(conn, cfg, a, b)
    fill(conn, a, {"a1": (H[1], 800), "a2": (H[2], 800)})
    fill(conn, b, {"b1": (H[1], 800), "b3": (H[3], 800)})
    one = lambda i: readlayer.get_listing(i, cfg.db_path, cfg)
    assert urls(one(a)["photos_merged"]) == [U + "b1", U + "a2", U + "b3"] and one(a)["dup"]["primary_id"] == b
    dupreview.decide(conn, a, b, "different", "p1", None, "2026-11-12T11:00:00Z")
    dupreview.apply(conn, cfg.raw, "2026-11-12T11:00:00Z")
    assert one(a)["photos_merged"] is None and one(b)["photos_merged"] is None and one(a)["dup"] is None
    assert one(a)["photos"] == [U + "a1", U + "a2"]
    # a database without the table (older): the read layer answers as before
    conn.execute("DROP TABLE photo_gallery")
    conn.commit()
    assert all(l["photos_merged"] is None for l in readlayer.load_listings(cfg.db_path, cfg))


# ---- enrichment input ----------------------------------------------------------------------------------------------
def test_enrichment_is_given_the_merged_first_photos_and_rerun_only_when_the_set_changes(conn, cfg):
    cfg.raw["dedup"].update(enabled=True)
    cfg.raw["enrich"]["max_photos"] = 2
    kw = dict(description=DESC, rooms=3, surface=70.0)
    a = insert(conn, source_id="a", rent_cc=1650.0, **kw)
    b = insert(conn, source="jinka", source_id="b", rent_cc=1580.0, **kw)
    c = insert(conn, source="inli", source_id="c", rent_cc=1700.0, **kw)
    group(conn, cfg, a, b, c)
    # b, the cheapest, is the primary and has one photo; c has a larger copy of it and a second picture; a another one
    fill(conn, b, {"b1": (H[1], 800)})
    fill(conn, c, {"c1": (H[1], 1600), "c2": (H[2], 800)})
    fill(conn, a, {"a9": (H[9], 800), "a1": (H[1], 800)})
    ls = {l["id"]: l for l in readlayer.load_listings(cfg.db_path, cfg)}
    assert ls[b]["dup"]["primary"] and urls(ls[b]["photos_merged"]) == [U + "c1", U + "c2", U + "a9"]
    merged = enrich.merged_inputs(cfg)
    assert set(merged) == {b}                                     # the primary only: the card shows its sheet
    assert [m["url"] for m in merged[b]] == [U + "c1", U + "c2"] and [m["owner"]["id"] for m in merged[b]] == [c, c]
    row_of = lambda i: dict(conn.execute("SELECT * FROM listings WHERE id=?", (i,)).fetchone())
    plain = lambda i: enrich.input_hash({**row_of(i), "_local_photos": []}, 2)
    todo = {l["id"]: l for l in enrich.select_listings(conn, cfg, ids=[a, b, c])}
    assert todo[a]["_hash"] == plain(a) and todo[c]["_hash"] == plain(c) and todo[a]["_merged"] is None
    assert todo[b]["_hash"] != plain(b) and [m["url"] for m in todo[b]["_merged"]] == [U + "c1", U + "c2"]
    # the files: copies of the pictures held for the publication that shows them (photo cache), in b's own folder
    for url, seed in ((U + "c1", 1), (U + "c2", 2)):
        f = gallery.photo_folder(cfg, c)
        f.mkdir(parents=True, exist_ok=True)
        (f / (gallery._file_stem(url) + ".jpg")).write_bytes(jpg(seed))
    files = enrich.cache_photos(cfg, todo[b], session=Session({}), sleep=lambda s: None)
    assert [p.name for p in files] == ["merged_1.jpg", "merged_2.jpg"] and files[0].parent == gallery.photo_folder(cfg, b)
    assert files[0].read_bytes() == jpg(1) and files[1].read_bytes() == jpg(2)
    # the hash names each picture by its oldest publication's copy: a better copy elsewhere does not move it
    before = todo[b]["_hash"]
    fill(conn, a, {"a9": (H[9], 800), "a1": (H[1], 3200)})                           # a now holds the best copy of the first one
    again = {l["id"]: l for l in enrich.select_listings(conn, cfg, ids=[b])}[b]
    assert [m["url"] for m in again["_merged"]] == [U + "a1", U + "c2"] and again["_hash"] == before
    fill(conn, c, {"c1": (H[1], 1600), "c7": (H[7], 800)})                           # another second picture: the set changed
    assert {l["id"]: l for l in enrich.select_listings(conn, cfg, ids=[b])}[b]["_hash"] != before
    # a primary whose own first photos already are those pictures: its input, and its hash, are what they were
    fill(conn, b, {"b1": (H[1], 800), "b7": (H[7], 800)})
    same = {l["id"]: l for l in enrich.select_listings(conn, cfg, ids=[b])}[b]
    assert same["_merged"] is None and same["_hash"] == plain(b)
    # switch off: nobody is given merged photos
    fill(conn, b, {"b1": (H[1], 800)})
    assert set(enrich.merged_inputs(cfg)) == {b}
    cfg.raw["enrich"]["merged_photos"] = False
    assert enrich.merged_inputs(cfg) == {}


def test_unverified_photos_go_last_and_are_collapsed_when_the_verified_gallery_is_as_large(conn, cfg):
    sl = lambda n: f"https://mms.seloger.com/x/{n:08d}-2222-3333-4444-555555555555.jpg"
    # the primary is a SeLoger publication whose pictures the server never received; the other site shows 4 real photos
    s = M(1, [sl(1), sl(2), sl(3)], source="seloger", photos_origin="remote")
    b = M(2, [U + "b1", U + "b2", U + "b3", U + "b4"])
    rows = {2: {U + f"b{n}": row(H[n]) for n in (1, 2, 3, 4)}}
    out = gallery.merge([s, b], s, rows)
    assert urls(out) == b["photos"] + s["photos"]                 # kept, after every verified photo, in their own order
    assert [e["verified"] for e in out] == [True] * 4 + [False] * 3 and [e["collapsed"] for e in out] == [False] * 4 + [True] * 3
    # fewer verified real photos than the unverified publication has (it may be the flat's only real gallery): shown
    out = gallery.merge([s, M(2, [U + "b1", U + "b2"])], s, rows)
    assert urls(out) == [U + "b1", U + "b2"] + s["photos"] and not any(e["collapsed"] for e in out)
    # generic pictures (logo, energy label) do not count as a gallery
    logos = {2: {U + f"b{n}": row(H[n], generic=True) for n in (1, 2, 3, 4)}}
    assert not any(e["collapsed"] for e in gallery.merge([s, b], s, logos))
    # two unverified publications: each judged on its own count; the shown ones before the collapsed ones
    big = M(3, [sl(10 + n) for n in range(6)], source="seloger", photos_origin="remote")
    out = gallery.merge([s, b, big], s, rows)
    assert urls(out) == b["photos"] + big["photos"] + s["photos"]
    assert [e["collapsed"] for e in out] == [False] * 4 + [False] * 6 + [True] * 3
    # nothing verified at all: nothing to repeat, the order is the usual one
    assert urls(gallery.merge([s, big], s, {})) == s["photos"] + big["photos"]
    # once uploaded and fingerprinted, the SeLoger photos are back in the normal flow (here: copies, merged away)
    rel = [f"api/capture/photo/seloger/s1/{n}.jpg" for n in (1, 2, 3)]
    up = M(1, rel, source="seloger", photos_origin="captured")
    out = gallery.merge([up, b], up, {**rows, 1: {rel[0]: row(H[1], 1600, 1200), rel[1]: row(H[2]), rel[2]: row(H[9])}})
    assert urls(out) == [rel[0], rel[1], U + "b3", U + "b4", rel[2]] and all(e["verified"] and not e["collapsed"] for e in out)
    # the model is never given a photo that was not compared
    cfg.raw["dedup"].update(enabled=True)
    cfg.raw["enrich"]["max_photos"] = 3
    p = insert(conn, source="seloger", source_id="p", rent_cc=1500.0, description=DESC, photos=json.dumps([sl(1), sl(2)]))
    q = insert(conn, source_id="q", rent_cc=1600.0, description=DESC)
    group(conn, cfg, p, q)
    fill(conn, q, {"q1": (H[1], 800), "q-broken": (H[2], 800)})
    conn.execute("UPDATE photo_gallery SET state='failed', phash=NULL WHERE url=?", (U + "q-broken",))
    conn.commit()
    merged = enrich.merged_inputs(cfg)
    assert [m["url"] for m in merged[p]] == [U + "q1"]


# ---- default hard cuts: the household's display thresholds -----------------------------------------------------------
def test_eligible_follows_the_household_display_thresholds(conn, cfg, clock):
    from appart import household
    from appart.collect import run_source
    from conftest import FakeClient, FakeSource, record
    src = FakeSource(cfg)
    src.listings = {"ok": record(rent_cc=1500.0, surface=70.0), "dear": record(rent_cc=2100.0, surface=70.0),
                    "small": record(rent_cc=1500.0, surface=62.0), "far": record(rent_cc=1500.0, surface=70.0)}
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    far = conn.execute("SELECT id FROM listings WHERE source_id='far'").fetchone()[0]
    conn.execute("INSERT OR REPLACE INTO features(listing_id, computed_at, rules_version, data) VALUES (?, 't', 1, ?)",
                 (far, json.dumps({"workplace": {"drive_min": 70}})))
    conn.commit()
    h = household.load()
    drive = h.primary("drive")["id"]
    assert gallery.cuts(h) == {"rent_max": 2000, "surface_min": 65, "rooms_min": 3, "drive_max": 45, "furnished": False}
    picked = lambda: sorted(l["source_id"] for l in gallery.eligible(conn, h))   # noqa: E731
    assert picked() == ["ok"]
    h.settings["budget"].update(rent_max=None)                             # a key at None cuts nothing
    assert picked() == ["dear", "ok"]
    h.settings["budget"].update(rent_max=2000, surface_min=None)
    assert picked() == ["ok", "small"]
    next(x for x in h.destinations if x["id"] == drive)["max_minutes"] = None
    assert gallery.cuts(h)["drive_max"] is None and picked() == ["far", "ok", "small"]
    h.settings["budget"].update(surface_min=65)
    next(x for x in h.destinations if x["id"] == drive)["max_minutes"] = 80
    assert picked() == ["far", "ok"]
    assert not hasattr(gallery, "CUTS")
