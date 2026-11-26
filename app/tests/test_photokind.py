"""What a photo is (features/photokind.py), where floor plans go in a gallery, and what the model is given."""
import json
import random

import pytest
from PIL import Image, ImageDraw

from appart import enrich, readlayer
from appart.features import dedup, gallery, photohash, photokind
from test_cropmatch import scene
from test_dedup import DESC, H, insert
from test_gallery import M, U, group, row, urls


def drawing(seed: int, size=(1200, 900)) -> Image.Image:
    """A floor plan as architects draw them: white sheet, black walls at right angles, door openings, room labels."""
    rnd = random.Random(seed)
    im = Image.new("RGB", size, (255, 255, 255))
    d = ImageDraw.Draw(im)
    xs = sorted(rnd.sample(range(120, 1080, 60), 6))
    ys = sorted(rnd.sample(range(100, 800, 50), 5))
    d.rectangle([xs[0], ys[0], xs[-1], ys[-1]], outline=(0, 0, 0), width=8)
    for x in xs[1:-1]:
        y0, y1 = rnd.choice(ys[:-1]), ys[-1]
        d.line([x, y0, x, y1], fill=(0, 0, 0), width=5)
        d.line([x, y0 + 30, x, y0 + 70], fill=(255, 255, 255), width=7)             # a door
    for y in ys[1:-1]:
        x0 = rnd.choice(xs[:-1])
        d.line([x0, y, xs[-1], y], fill=(0, 0, 0), width=5)
    for k in range(9):
        d.text((rnd.choice(xs[:-1]) + 15, rnd.choice(ys[:-1]) + 20), f"Chambre {k}  {rnd.randrange(8, 30)},{rnd.randrange(10, 99)} m2", fill=(0, 0, 0))
    for k in range(14):                                                               # dimension ticks
        x = rnd.randrange(xs[0], xs[-1])
        d.line([x, ys[0] - 30, x + rnd.randrange(60, 200), ys[0] - 30], fill=(0, 0, 0), width=1)
        y = rnd.randrange(ys[0], ys[-1])
        d.line([xs[0] - 40, y, xs[0] - 40, y + rnd.randrange(60, 180)], fill=(0, 0, 0), width=1)
    return im


def page_of_text(seed: int) -> Image.Image:
    rnd = random.Random(seed)
    im = Image.new("RGB", (900, 1200), (255, 255, 255))
    d = ImageDraw.Draw(im)
    for k in range(60):
        d.text((60, 40 + 19 * k), " ".join("".join(rnd.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(rnd.randrange(3, 10))) for _ in range(14)), fill=(20, 20, 20))
    return im


def logo() -> Image.Image:
    im = Image.new("RGB", (800, 500), (255, 255, 255))
    d = ImageDraw.Draw(im)
    d.rectangle([150, 120, 650, 380], fill=(200, 30, 40))
    d.ellipse([330, 180, 470, 320], fill=(255, 255, 255))
    return im


def bright_room() -> Image.Image:
    """A photo of an empty white room: light, soft gradients, no drawing."""
    im = Image.new("RGB", (1000, 750))
    px = im.load()
    for y in range(750):
        for x in range(0, 1000):
            v = 205 + int(40 * x / 1000) - int(25 * y / 750)
            px[x, y] = (v, v - 3, v - 8) if y < 520 else (150 + (x * 7 + y * 3) % 23, 110 + (x * 5) % 17, 70)
    return im


@pytest.fixture
def m(tmp_path):
    def measure(name, im):
        path = tmp_path / name
        im.save(path, "JPEG", quality=88)
        return photokind.measures(path)
    return measure


def test_statistics_name_ordinary_photos_and_clear_plans_and_leave_the_rest(m, tmp_path):
    assert photokind.by_rule(m("photo.jpg", scene(3))) == "photo"
    assert photokind.by_rule(m("room.jpg", bright_room())) == "photo"                # white, but neither paper nor strokes
    plans = [m(f"plan{k}.jpg", drawing(k)) for k in range(4)]
    assert all(photokind.candidate(p) for p in plans) and all(p["white"] > 0.7 and p["colour"] < 0.03 for p in plans)
    assert all(photokind.by_rule(p) in ("plan", None) for p in plans)             # a plan for sure, or a candidate: never a photo
    assert photokind.sure_plan({**plans[0], "axis": 90, "small": 120, "spread": 0.9})
    text, sign = m("text.jpg", page_of_text(1)), m("logo.jpg", logo())
    assert photokind.candidate(text) and photokind.candidate(sign)                   # not ordinary photos ...
    assert photokind.by_rule(text) is None and photokind.by_rule(sign) is None       # ... and never called plans: the model decides
    (tmp_path / "x.jpg").write_bytes(b"nothing")
    assert photokind.measures(tmp_path / "x.jpg") is None and photokind.by_rule(None) is None


def test_which_plan_is_this_dwelling_s():
    facts = {"surface": 71.0, "reference": "A636-387729"}
    own, other, mute = {"surface": 71.08, "lot": "A401"}, {"surface": 60.4, "lot": "2263"}, None
    assert gallery.plan_match(own, facts) is True and gallery.plan_match(other, facts) is False and gallery.plan_match(mute, facts) is None
    assert gallery.plan_match({"surface": 73.2}, facts) is None                       # 2.2 m2 off: neither
    assert gallery.plan_match({"surface": 40.0, "lot": "Lot 387729"}, facts) is True  # the lot number is the reference's
    assert gallery.plan_roles([mute], facts) == ["plan"] and gallery.plan_roles([own], facts) == ["plan_own"]
    assert gallery.plan_roles([other], facts) == ["plan_unknown"]                     # one plan, another surface: not first, it keeps its place
    # ... unless its room count is the listing's (a surface misread on a small picture, or stated otherwise by the site)
    assert gallery.plan_roles([{"surface": 90.57, "rooms": 5}], {"surface": 98.57, "rooms": 5}) == ["plan"]
    assert gallery.plan_match({"surface": 71.0, "rooms": 2}, {**facts, "rooms": 3}) is None       # same surface, another typology: not told
    # the two levels of a duplex print the same lot: one dwelling, both first (in their order) unless contradicted
    up, down = {"surface": 64.3, "rooms": 3, "lot": "2253", "floor": "R+6"}, {"surface": 64.3, "rooms": 3, "lot": "2253", "floor": "R+5"}
    assert gallery.plan_roles([up, down], {"surface": 66.0, "rooms": 3}) == ["plan", "plan"]
    assert gallery.plan_roles([up, down], {"surface": 64.0, "rooms": 3}) == ["plan_own", "plan_own"]
    assert gallery.plan_roles([up, down], {"surface": 90.0, "rooms": 4}) == ["plan_unknown", "plan_unknown"]
    assert gallery.plan_roles([other, own, mute], facts) == ["plan_other", "plan_own", "plan_unknown"]      # a plan that prints nothing keeps its place
    assert gallery.plan_match({"lot": "A1-52"}, {"surface": 68.0, "reference": "COLOMBESA152_PPZ"}) is True
    assert gallery.plan_roles([other, mute], facts) == ["plan_unknown", "plan_unknown"]


def test_gallery_order_plan_first_logos_last_and_only_this_lot_s_plan():
    l = {"id": 1, "source": "cdchabitat", "surface": 71.0, "reference": "A636-387729",
         "photos": [U + "p1", U + "logo", U + "p2", U + "plan-a", U + "dpe", U + "plan-b", U + "p3", U + "3d", U + "new"]}
    have = {U + "p1": row(H[1]), U + "p2": row(H[2]), U + "p3": row(H[3]), U + "logo": row(H[4]), U + "dpe": row(H[5]),
            U + "plan-a": row(H[6]), U + "plan-b": row(H[7]), U + "3d": row(H[8])}
    for u, k in (("p1", "photo"), ("p2", "photo"), ("p3", "photo"), ("logo", "logo"), ("dpe", "dpe"), ("plan-a", "plan"), ("plan-b", "plan"), ("3d", "plan_3d")):
        have[U + u]["kind"] = k
    have[U + "plan-a"]["info"], have[U + "plan-b"]["info"] = {"surface": 60.4}, {"surface": 71.0}
    gallery.arrange(l, have)
    assert l["photos"] == [U + n for n in ("plan-b", "3d", "p1", "p2", "p3", "new", "logo", "plan-a", "dpe")]
    assert l["photos_kinds"] == ["plan_own", "plan_3d", "photo", "photo", "photo", None, "logo", "plan_other", "dpe"]
    assert l["photos_pos"] == [5, 7, 0, 2, 6, 8, 1, 3, 4]
    # no printed surface: the plans of the programme keep their place, none comes first
    for u in ("plan-a", "plan-b"):
        have[U + u]["info"] = None
    l["photos"] = [U + n for n in ("p1", "plan-a", "p2", "plan-b")]
    gallery.arrange(l, have)
    assert l["photos"] == [U + n for n in ("p1", "plan-a", "p2", "plan-b")] and l["photos_kinds"] == ["photo", "plan_unknown", "photo", "plan_unknown"]
    # one plan, nothing printed: first
    l["photos"] = [U + n for n in ("p1", "p2", "plan-a")]
    gallery.arrange(l, have)
    assert l["photos"][0] == U + "plan-a" and l["photos_kinds"][0] == "plan"
    # nothing known about the photos: the listing's order
    l["photos"] = [U + "x", U + "y"]
    gallery.arrange(l, None)
    assert l["photos"] == [U + "x", U + "y"] and l["photos_kinds"] == [None, None] and l["photos_pos"] == [0, 1]


def test_merged_gallery_one_plan_once_first_then_photos_then_logos_then_unverified():
    plan_cut, plan_wide = dict(row(0xFFFF0000FFFF0000, 1131, 737), kind="plan"), dict(row(0x0F0F0F0F0F0F0F0F, 1131, 800), kind="plan")
    a = M(1, [U + "a1", U + "a-plan", U + "a-logo"], surface=70.0)
    b = M(2, [U + "b1", U + "b2", U + "b-plan"], source="jinka")
    s = M(3, ["https://mms.seloger.com/x/11111111-2222-3333-4444-555555555555.jpg"], source="seloger", photos_origin="remote")
    rows = {1: {U + "a1": dict(row(H[1]), kind="photo"), U + "a-plan": plan_cut, U + "a-logo": dict(row(H[4]), kind="logo")},
            2: {U + "b1": dict(row(H[1]), kind="photo"), U + "b2": dict(row(H[2]), kind="photo"), U + "b-plan": plan_wide}}
    ida, idb = gallery.photo_id(plan_cut), gallery.photo_id(plan_wide)
    crops = {((ida, idb) if ida < idb else (idb, ida)): (1.0, 1 / 1.085 if ida < idb else 1.085)}
    out = gallery.merge([a, b, s], a, rows, crops=crops)
    assert urls(out) == [U + "b-plan", U + "a1", U + "b2", U + "a-logo", s["photos"][0]]
    assert [e["kind"] for e in out] == ["plan", None if False else "photo", "photo", "logo", None]
    assert out[0]["variant"] == "crop" and [x["id"] for x in out[0]["sources"]] == [1, 2] and out[-1]["verified"] is False
    # two distinct plans, one printing the flat's surface: it comes first, the other after the photos
    rows[2][U + "b-plan"] = dict(row(0x3333CCCC3333CCCC), kind="plan", info={"surface": 55.0})
    rows[1][U + "a-plan"] = dict(plan_cut, info={"surface": 70.4})
    out = gallery.merge([a, b, s], a, rows, crops=crops)
    assert [e["kind"] for e in out] == ["plan_own", "photo", "photo", "plan_other", "logo", None]
    assert urls(out)[0] == U + "a-plan" and urls(out)[3] == U + "b-plan"


# ---- the dedup step --------------------------------------------------------------------------------------------------
def test_refresh_kinds_asks_the_model_once_per_file_and_keeps_an_unsure_plan_a_photo(conn, cfg, tmp_path):
    cfg.raw["dedup"].update(enabled=True)
    a = insert(conn, source_id="a", rent_cc=1650.0, description=DESC)
    b = insert(conn, source="jinka", source_id="b", rent_cc=1580.0, description=DESC)
    group(conn, cfg, a, b)
    pics = {"photo": scene(4), "plan": drawing(1), "text": page_of_text(2), "logo": logo()}
    for lid in (a, b):
        folder = gallery.photo_folder(cfg, lid)
        folder.mkdir(parents=True, exist_ok=True)
        names = list(pics) if lid == a else ["plan", "logo"]
        photos = [f"{U}{lid}/{n}.jpg" for n in names]
        conn.execute("UPDATE listings SET photos=? WHERE id=?", (json.dumps(photos), lid))
        for n, u in zip(names, photos):
            pics[n].save(folder / (gallery._file_stem(u) + ".jpg"), "JPEG", quality=88)
    conn.commit()
    gallery.refresh(conn, cfg, fetch=False)
    asked = []

    def ask(cfg, path):
        asked.append(path)
        m = photokind.measures(path)
        if m["colour"] > 0.1:
            return {"kind": "logo", "sure": True, "model": "fake", "info": {"surface": None, "rooms": None, "lot": None, "floor": None}}
        if m["axis"] < 100:
            return {"kind": "plan", "sure": True, "model": "fake", "info": {"surface": 70.2, "rooms": 3, "lot": None, "floor": "R+2"}}
        return {"kind": "plan", "sure": False, "model": "fake", "info": {"surface": None, "rooms": None, "lot": None, "floor": None}}   # the page of text
    st = gallery.refresh_kinds(conn, cfg, ai_budget=0, ask=ask)
    kinds = lambda: {(r["listing_id"], r["url"].rsplit("/", 1)[1]): (r["kind"], r["kind_by"], r["kind_version"]) for r in conn.execute("SELECT * FROM photo_gallery")}
    assert asked == [] and st["left"] == 3 and kinds()[(a, "photo.jpg")] == ("photo", "rule", photokind.VERSION)
    assert kinds()[(a, "text.jpg")] == (None, None, None)                             # not named: it keeps its place
    st = gallery.refresh_kinds(conn, cfg, ai_budget=None, ask=ask, workers=1)
    assert len(asked) == 3 and st["asked"] == 3 and st["left"] == 0                   # the plan and the logo of b are a's files: asked once
    k = kinds()
    assert k[(a, "plan.jpg")][:2] == ("plan", "ai") and k[(b, "plan.jpg")][:2] == ("plan", "ai") and k[(b, "logo.jpg")][:2] == ("logo", "ai")
    assert k[(a, "text.jpg")][:2] == ("photo", "ai-unsure")                           # "plan, not sure": never shown first
    assert json.loads(conn.execute("SELECT kind_info FROM photo_gallery WHERE url LIKE '%plan.jpg' LIMIT 1").fetchone()[0])["surface"] == 70.2
    asked.clear()
    assert gallery.refresh_kinds(conn, cfg, ai_budget=None, ask=ask)["photos"] == 0 and asked == []
    # the read layer: the plan first on each publication and on the card (once), the logo last
    ls = {l["id"]: l for l in readlayer.load_listings(cfg.db_path, cfg)}
    assert [u.rsplit("/", 1)[1] for u in ls[a]["photos"]] == ["plan.jpg", "photo.jpg", "text.jpg", "logo.jpg"]
    assert ls[a]["photos_kinds"] == ["plan_own", "photo", "photo", "logo"] and ls[a]["photos_pos"] == [1, 0, 2, 3]
    merged = ls[a]["photos_merged"]
    assert [e["kind"] for e in merged] == ["plan_own", "photo", "photo", "logo"] and "photos_kinds" not in readlayer.slim(ls[a])
    assert all("kind" not in e and "variant" not in e for e in readlayer.slim(ls[a])["photos_merged"])      # the slim list: no kinds
    assert readlayer.get_listing(a, cfg.db_path, cfg)["photos"] == ls[a]["photos"]


def test_a_plan_beyond_doubt_is_not_shown_to_the_model_unless_its_gallery_holds_several_plans(conn, cfg, monkeypatch):
    a = insert(conn, source_id="a", rent_cc=1650.0, surface=70.0, rooms=3, description=DESC)
    pics = {"photo": scene(4), "plan1": drawing(1), "plan2": drawing(2)}
    folder = gallery.photo_folder(cfg, a)
    folder.mkdir(parents=True, exist_ok=True)

    def show(names):
        photos = [f"{U}{a}/{n}.jpg" for n in names]
        conn.execute("UPDATE listings SET photos=? WHERE id=?", (json.dumps(photos), a))
        conn.commit()
        for n, u in zip(names, photos):
            pics[n].save(folder / (gallery._file_stem(u) + ".jpg"), "JPEG", quality=88)
        gallery.refresh(conn, cfg, fetch=False)
    real = photokind.by_rule
    monkeypatch.setattr(photokind, "by_rule", lambda m: "plan" if real(m) != "photo" else "photo")   # both drawings: plans beyond doubt
    asked = []

    def ask(cfg, path):
        asked.append(path)
        own = len(asked) == 1
        return {"kind": "plan", "sure": True, "model": "fake", "info": {"surface": 70.4 if own else 48.0, "rooms": 3 if own else 2, "lot": None, "floor": None}}
    show(["photo", "plan1"])
    st = gallery.refresh_kinds(conn, cfg, ai_budget=None, ask=ask)
    assert asked == [] and st["rule"] == 2 and st["left"] == 0                        # one plan: named by the statistics, final
    got = lambda: {r["url"].rsplit("/", 1)[1]: (r["kind"], r["kind_by"], r["kind_version"]) for r in conn.execute("SELECT * FROM photo_gallery")}
    assert got()["plan1.jpg"] == ("plan", "rule", photokind.VERSION)
    assert readlayer.get_listing(a, cfg.db_path, cfg)["photos_kinds"] == ["plan", "photo"]
    show(["photo", "plan1", "plan2"])                                               # a second, different plan appears
    assert gallery.refresh_kinds(conn, cfg, ai_budget=0, ask=ask)["left"] == 2 and asked == []
    assert readlayer.get_listing(a, cfg.db_path, cfg)["photos_kinds"] == ["photo", "plan_unknown", "plan_unknown"]   # not told apart yet: in place
    st = gallery.refresh_kinds(conn, cfg, ai_budget=None, ask=ask, workers=1)
    assert len(asked) == 2 and st["asked"] == 2 and got()["plan2.jpg"][:2] == ("plan", "ai")
    l = readlayer.get_listing(a, cfg.db_path, cfg)
    assert l["photos_kinds"] == ["plan_own", "photo", "plan_other"] and l["photos"][0].endswith("plan1.jpg")
    asked.clear()
    assert gallery.refresh_kinds(conn, cfg, ai_budget=None, ask=ask)["asked"] == 0 and asked == []


def test_model_input_at_most_one_plan_then_real_photos(conn, cfg):
    cfg.raw["enrich"]["max_photos"] = 3
    names = ["p1", "p2", "p3", "p4", "plan-a", "plan-b", "logo"]
    one = insert(conn, source_id="one", rent_cc=1500.0, description=DESC, rooms=3, surface=70.0, photos=json.dumps([U + n for n in names]))
    plain = insert(conn, source_id="plain", rent_cc=1500.0, description=DESC, rooms=3, surface=95.0, photos=json.dumps([U + "q1", U + "q2"]))
    kinds = {"plan-a": ("plan", {"surface": 70.3}), "plan-b": ("plan", {"surface": 50.0}), "logo": ("logo", None)}
    for lid, ns in ((one, names), (plain, ["q1", "q2"])):
        for k, n in enumerate(ns):
            kind, info = kinds.get(n, ("photo", None))
            conn.execute("INSERT INTO photo_gallery(listing_id, url, state, phash, vhash, width, height, bytes, generic, checked_at, kind, kind_by, "
                         "kind_version, kind_info) VALUES (?,?,'ok',?,?,800,600,1000,0,'x',?,'ai',?,?)",
                         (lid, U + n, photohash.to_hex(H[k + 1]), photohash.to_hex(H[k + 1]), kind, photokind.VERSION, json.dumps(info) if info else None))
    conn.commit()
    merged = enrich.merged_inputs(cfg)
    assert set(merged) == {one}                                   # no plan: the first photos, as always (same hash)
    assert [x["url"] for x in merged[one]] == [U + "plan-a", U + "p1", U + "p2"]      # this lot's plan, then real photos: never the other plan nor the logo
    todo = {l["id"]: l for l in enrich.select_listings(conn, cfg, ids=[one, plain])}
    assert todo[plain]["_merged"] is None and todo[one]["_hash"] != enrich.input_hash({**todo[one], "_merged": None}, 3)
    # the plan already among the listing's own first photos: nothing changes
    conn.execute("UPDATE listings SET photos=? WHERE id=?", (json.dumps([U + n for n in ("p1", "plan-a", "p2", "p3")]), one))
    conn.commit()
    assert enrich.merged_inputs(cfg) == {}
