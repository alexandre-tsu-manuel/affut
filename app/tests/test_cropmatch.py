"""One picture framed differently (features/cropmatch.py) and what the merged gallery does with the verdicts."""
import random

import pytest
from PIL import Image, ImageDraw, ImageFilter

from appart.features import cropmatch, gallery
from test_gallery import M, U, row, urls


def scene(seed: int, size=(960, 720)) -> Image.Image:
    """A textured 'photo': many shapes of many sizes, so that keypoints exist everywhere."""
    rnd = random.Random(seed)
    im = Image.new("RGB", size, tuple(rnd.randrange(120, 220) for _ in range(3)))
    d = ImageDraw.Draw(im)
    for _ in range(260):
        x, y = rnd.randrange(size[0]), rnd.randrange(size[1])
        w, h = rnd.randrange(12, 160), rnd.randrange(12, 120)
        col = tuple(rnd.randrange(256) for _ in range(3))
        (d.rectangle if rnd.random() < 0.6 else d.ellipse)([x, y, x + w, y + h], fill=col, outline=(0, 0, 0))
    return im.filter(ImageFilter.GaussianBlur(0.6))


def plan(seed: int, size=(1000, 720), rooms=7) -> Image.Image:
    """A drawing like a floor plan: white page, black walls, small labels, a title block shared by every plan."""
    rnd = random.Random(seed)
    im = Image.new("RGB", size, (255, 255, 255))
    d = ImageDraw.Draw(im)
    d.rectangle([60, 60, 700, 660], outline=(0, 0, 0), width=7)
    for _ in range(rooms):
        if rnd.random() < 0.5:
            x = rnd.randrange(120, 640)
            d.line([x, rnd.randrange(60, 300), x, rnd.randrange(360, 660)], fill=(0, 0, 0), width=5)
        else:
            y = rnd.randrange(120, 600)
            d.line([rnd.randrange(60, 300), y, rnd.randrange(400, 700), y], fill=(0, 0, 0), width=5)
    for k in range(rooms + 3):
        d.text((rnd.randrange(90, 620), rnd.randrange(90, 620)), f"Chambre {k} {rnd.randrange(8, 30)},{rnd.randrange(10, 99)} m2", fill=(0, 0, 0))
    d.rectangle([740, 60, 960, 660], outline=(0, 0, 0), width=2)            # the title block: the same on every plan
    for k in range(14):
        d.text((752, 80 + 38 * k), f"LEGENDE ligne {k} RESIDENCE DU PARC", fill=(0, 0, 0))
    return im


@pytest.fixture
def feat(tmp_path):
    def make(name, im, quality=88):
        path = tmp_path / name
        im.save(path, "JPEG", quality=quality)
        return cropmatch.features(path)
    return make


def test_a_crop_a_rescaled_crop_and_added_margins_are_the_same_picture(feat):
    full = scene(1)
    a = feat("full.jpg", full)
    crop = feat("crop.jpg", full.crop((0, 60, 960, 660)))                                    # a strip cut off top and bottom
    v = cropmatch.compare(a, crop)
    assert v["same"] and v["fov"] > 1.15 and 0.95 < v["scale"] < 1.05                       # a shows more, same sharpness
    small = feat("small.jpg", full.crop((200, 0, 760, 720)).resize((420, 540)), quality=70)   # a portrait cut, smaller, recompressed
    v = cropmatch.compare(a, small)
    assert v["same"] and v["fov"] > 1.6 and 0.7 < v["scale"] < 0.8
    assert cropmatch.compare(small, a)["fov"] < 0.65                                         # the other way round: a shows less
    framed = Image.new("RGB", (1200, 900), (255, 255, 255))
    framed.paste(full.resize((800, 600)), (200, 150))
    b = feat("framed.jpg", framed)
    assert b["trimmed"] and (b["w"], b["h"]) != (640, 480) and abs(b["w"] / b["h"] - 4 / 3) < 0.02     # the margins are not the picture
    v = cropmatch.compare(a, b)
    assert v["same"] and 0.95 < v["fov"] < 1.05                                              # the white frame shows nothing more


def test_another_picture_another_plan_and_an_unreadable_file_are_not(feat, tmp_path):
    a = feat("a.jpg", scene(1))
    assert not cropmatch.compare(a, feat("b.jpg", scene(2)))["same"]
    # the same picture with something else in a third of it (a door open, a piece of furniture moved): two photos
    changed = scene(1)
    changed.paste(scene(5).crop((0, 0, 320, 720)), (0, 0))
    v = cropmatch.compare(a, feat("changed.jpg", changed))
    assert not v["same"] and v["why"] == "aligned pictures differ" and v["inliers"] > 50     # it does align: the content decides
    # two plans of one programme: same page, same title block, other walls
    p1, p2 = feat("p1.jpg", plan(1)), feat("p2.jpg", plan(2))
    assert not cropmatch.compare(p1, p2)["same"]
    # ... and one plan with its margins cut is the same plan
    v = cropmatch.compare(p1, feat("p1cut.jpg", plan(1).crop((30, 40, 980, 690))))
    assert v["same"] and 0.95 < v["fov"] < 1.06                # white margins show nothing: neither copy "shows more"
    (tmp_path / "x.jpg").write_bytes(b"not an image")
    assert cropmatch.features(tmp_path / "x.jpg") is None
    assert cropmatch.compare(None, a) == {**cropmatch.compare(None, a), "same": False, "why": "unreadable"}
    blank = feat("blank.jpg", Image.new("RGB", (400, 300), (250, 250, 250)))
    assert cropmatch.compare(a, blank)["why"] == "few keypoints"


# ---- in the merged gallery ------------------------------------------------------------------------------------------
def crops_of(*pairs):
    """Verdicts as `gallery.load_crops` gives them: (row a, row b, fov = scene of a / scene of b, scale = b px per a px)."""
    out = {}
    for ra, rb, fov, scale in pairs:
        a, b = gallery.photo_id(ra), gallery.photo_id(rb)
        out[(a, b) if a < b else (b, a)] = (scale, fov) if a < b else (1 / scale, 1 / fov)
    return out


def test_gallery_shows_a_cropped_copy_once_and_keeps_the_one_that_shows_more():
    wide, cut, other = row(0xFFFF0000FFFF0000, 1131, 800), row(0x0F0F0F0F0F0F0F0F, 1131, 737), row(0x00FF00FF00FF00FF)
    a = M(1, [U + "a-plan", U + "a-room"])
    b = M(2, [U + "b-room", U + "b-plan"], source="jinka")
    rows = {1: {U + "a-plan": cut, U + "a-room": other}, 2: {U + "b-room": other, U + "b-plan": wide}}
    plain = gallery.merge([a, b], a, rows)
    assert urls(plain) == [U + "a-plan", U + "a-room", U + "b-plan"] and all(e["variant"] is None for e in plain)   # before: the plan twice
    out = gallery.merge([a, b], a, rows, crops=crops_of((wide, cut, 1.085, 1.0)))
    assert urls(out) == [U + "b-plan", U + "a-room"]               # once, in the primary's place: the copy with its margins
    assert out[0]["variant"] == "crop" and [s["id"] for s in out[0]["sources"]] == [1, 2] and out[1]["variant"] is None
    assert gallery.merge([b, a], a, rows, crops=crops_of((wide, cut, 1.085, 1.0))) == out
    # the wide copy is much coarser (under 60 % of the pixel density): the sharp one is kept
    thumb = row(0x3333CCCC3333CCCC, 525, 394)
    rows[2][U + "b-plan"] = thumb
    out = gallery.merge([a, b], a, rows, crops=crops_of((thumb, cut, 1.5, 2.6)))
    assert urls(out) == [U + "a-plan", U + "a-room"] and out[0]["variant"] == "crop"
    # ... a little coarser only: the wide one still
    out = gallery.merge([a, b], a, rows, crops=crops_of((thumb, cut, 1.5, 1.4)))
    assert urls(out)[0] == U + "b-plan"
    # a resized copy of the wide picture in a third publication joins the cluster through the fingerprints
    c = M(3, [U + "c-plan"], source="inli")
    rows[2][U + "b-plan"] = wide
    rows[3] = {U + "c-plan": row(0xFFFF0000FFFF0000, 2262, 1600)}
    out = gallery.merge([a, b, c], a, rows, crops=crops_of((wide, cut, 1.085, 1.0)))
    assert urls(out) == [U + "c-plan", U + "a-room"] and [s["id"] for s in out[0]["sources"]] == [1, 2, 3]


def test_crop_verdicts_never_join_two_photos_of_one_listing_nor_a_generic_picture():
    x, y = row(0xFFFF0000FFFF0000, 800, 600), row(0x0F0F0F0F0F0F0F0F, 800, 500)
    a = M(1, [U + "a1", U + "a2"])
    b = M(2, [U + "b1"], source="jinka")
    rows = {1: {U + "a1": x, U + "a2": y}, 2: {U + "b1": row(0x5555AAAA5555AAAA)}}
    assert len(gallery.merge([a, b], a, rows, crops=crops_of((x, y, 1.2, 1.0)))) == 3
    logo = row(0x0F0F0F0F0F0F0F0F, 800, 500, generic=True)
    one = M(1, [U + "a1"])
    rows = {1: {U + "a1": x}, 2: {U + "b1": logo}}
    assert len(gallery.merge([one, b], one, rows, crops=crops_of((x, logo, 1.2, 1.0)))) == 2
    plain = row(0x0F0F0F0F0F0F0F0F, 800, 500)
    assert len(gallery.merge([one, b], one, {1: {U + "a1": x}, 2: {U + "b1": plain}}, crops=crops_of((x, plain, 1.2, 1.0)))) == 1


def test_each_pair_of_a_flat_is_compared_once_within_the_budget_and_stale_rows_are_pruned(conn, cfg, monkeypatch):
    import json
    from test_dedup import insert
    from test_gallery import group
    pa, pb = [U + "a/1.jpg", U + "a/2.jpg"], [U + "b/1.jpg", U + "b/2.jpg"]
    a = insert(conn, source_id="a", photos=json.dumps(pa), rent_cc=1650.0)
    b = insert(conn, source="jinka", source_id="b", photos=json.dumps(pb), rent_cc=1580.0)
    group(conn, cfg, a, b)
    full, other = scene(11), scene(12)
    for lid, url, im in ((a, pa[0], full), (a, pa[1], other), (b, pb[0], full.crop((0, 60, 960, 660))), (b, pb[1], scene(13))):
        folder = gallery.photo_folder(cfg, lid)
        folder.mkdir(parents=True, exist_ok=True)
        im.save(folder / (gallery._file_stem(url) + ".jpg"), "JPEG", quality=88)
    assert gallery.refresh(conn, cfg, fetch=False)["cached"] == 4
    st = gallery.refresh_crops(conn, cfg, budget=3)
    assert (st["pairs"], st["same"], st["left"]) == (3, 1, 1)           # 2 x 2 pairs of two publications; never two photos of one
    st = gallery.refresh_crops(conn, cfg, budget=3)
    assert (st["pairs"], st["left"]) == (1, 0)
    calls = []
    monkeypatch.setattr(cropmatch, "compare", lambda *a, **k: calls.append(1))
    assert gallery.refresh_crops(conn, cfg)["pairs"] == 0 and calls == []                # every verdict is stored: nothing is redone
    assert conn.execute("SELECT COUNT(*), SUM(same), MIN(version) FROM photo_crop_pairs").fetchone()[:] == (4, 1, cropmatch.VERSION)
    from appart import readlayer
    merged = readlayer.get_listing(a, cfg.db_path, cfg)["photos_merged"]
    assert len(merged) == 3 and merged[0]["variant"] == "crop" and merged[0]["url"] == pa[0]   # the uncut copy
    # the listing replaces a photo: its old row is ignored at once and deleted at the next pass, the verdicts stay
    conn.execute("UPDATE listings SET photos=? WHERE id=?", (json.dumps([pb[1]]), b))
    conn.commit()
    assert [e["url"] for e in readlayer.get_listing(a, cfg.db_path, cfg)["photos_merged"]] == [pb[1], pa[0], pa[1]]   # b, the cheaper one, leads
    assert gallery.stale_rows(conn, cfg) == [(b, pb[0])]
    assert gallery.refresh(conn, cfg, fetch=False)["pruned"] == 1
    assert conn.execute("SELECT COUNT(*) FROM photo_gallery").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM photo_crop_pairs").fetchone()[0] == 4
