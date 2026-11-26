"""migrate-formulas: the member formulas of a former installation, carried over to local criteria (migformulas.py)."""
import json
import os
import sqlite3
import stat

from appart import migformulas
from appart.cli import main

# A formula saved by the former page (version 5), with the retired lines, cuts and likes.
FORMER = {"version": 5,
          "weights": {"drive": 20, "cost": 20, "surface": 10, "outdoor": 5, "layout": 10, "summer": 5, "aesthetic": 10,
                      "parking": 20},
          "cuts": {"rent": {"on": True, "max": 1500}, "office": {"on": True}, "wc": {"on": False}},
          "likes": {"cellar": 5, "tiles": -10},
          "surface": {"zero": 50, "full": 70, "curve": None},
          "outdoor": {"balcony": 0.5, "cat_safe": 1},
          "layout": {"bedroom": 0.1, "office": 0.4}}
NEW_PAGE = {"version": 6, "weights": {"cost": 50, "surface": 50}, "cuts": {}, "likes": {"cellar": 0}}

CRITERIA = {
    "esthetique": """schema = 1
label = "Intérieur soigné"
answer = "scale"
state = "active"
[[ask]]
id = "look"
analyzer = "text"
question = "L'intérieur est-il soigné ?"
answer = "scale"
[takes_over]
line = "aesthetic"
""",
    "surface_utile": """schema = 1
label = "Surface utile"
answer = "number"
unit = "m²"
state = "active"
[curve]
zero = 40
full = 80
[[ask]]
id = "s"
analyzer = "field"
path = "surface"
[takes_over]
line = "surface"
""",
    "bureau": """schema = 1
label = "Pièce bureau"
answer = "tri"
cut = true
state = "off"
[[ask]]
id = "wc"
analyzer = "field"
path = "home.wc_separate"
op = "=="
value = true
[takes_over]
cut = "office"
""",
    "sol": """schema = 1
label = "Carrelage"
answer = "tri"
mode = "like"
state = "active"
[[ask]]
id = "wc"
analyzer = "field"
path = "home.wc_separate"
op = "=="
value = true
[takes_over]
like = "tiles"
""",
}


def make_db(path, formulas, shared=None):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE formulas (profile TEXT PRIMARY KEY, settings TEXT NOT NULL, base TEXT, state TEXT NOT NULL,
                               updated_at TEXT NOT NULL);
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE members (id TEXT PRIMARY KEY, display_name TEXT);
        INSERT INTO members VALUES ('p1', 'Alice'), ('p2', 'Bruno');""")
    for profile, (settings, base) in formulas.items():
        conn.execute("INSERT INTO formulas VALUES (?, ?, ?, 'settled', '2026-01-01T00:00:00Z')",
                     (profile, json.dumps(settings), json.dumps(base) if base is not None else None))
    if shared is not None:
        conn.execute("INSERT INTO settings VALUES ('scoring', ?)", (json.dumps(shared),))
    conn.commit()
    conn.close()


def make_criteria(root, which=CRITERIA):
    root.mkdir(mode=0o755, exist_ok=True)
    os.chmod(root, 0o755)
    for slug, text in which.items():
        f = root / slug
        f.mkdir(mode=0o755)
        (f / "criterion.toml").write_text(text, encoding="utf-8")
        os.chmod(f, 0o755)
        os.chmod(f / "criterion.toml", 0o644)
    return root


def stored(path, profile):
    conn = sqlite3.connect(path)
    try:
        if profile == "shared":
            return json.loads(conn.execute("SELECT value FROM settings WHERE key = 'scoring'").fetchone()[0])
        r = conn.execute("SELECT settings, base FROM formulas WHERE profile = ?", (profile,)).fetchone()
        return json.loads(r[0]), json.loads(r[1]) if r[1] else None
    finally:
        conn.close()


def actions(report, profile):
    f = next(f for f in report["formulas"] if f["profile"] == profile)
    return {(i["action"], i["kind"], i["key"]): i for i in f["items"]}


def test_without_local_criteria_everything_is_listed_nothing_written(tmp_path):
    db = tmp_path / "dashboard.db"
    make_db(db, {"p1": (FORMER, None), "p2": (NEW_PAGE, None)})
    before = db.read_bytes()
    r = migformulas.run(db, tmp_path / "criteria", tmp_path / "backup", apply=False)
    got = actions(r, "p1")
    assert set(got) == {("dropped", "line", "layout"), ("dropped", "line", "summer"), ("dropped", "line", "aesthetic"),
                        ("changed", "line", "surface"), ("dropped", "scale", "outdoor.cat_safe"),
                        ("dropped", "cut", "office"), ("dropped", "like", "tiles")}
    assert got[("dropped", "line", "layout")]["hint"].startswith(
        "python -m appart criteria new <slug> --from examples/criteria/chambre_principale")
    assert 'then [takes_over] like = "tiles"' in got[("dropped", "like", "tiles")]["hint"]
    p1 = next(f for f in r["formulas"] if f["profile"] == "p1")
    assert (p1["lost"], p1["total"]) == (25, 100)                    # layout + summer + aesthetic of 100
    assert actions(r, "p2") == {}                                    # saved by the new page: nothing to say
    assert db.read_bytes() == before and not (tmp_path / "backup").exists()


def test_apply_moves_to_the_declared_criteria_after_a_backup(tmp_path):
    db = tmp_path / "dashboard.db"
    make_db(db, {"p1": (FORMER, FORMER)}, shared=FORMER)
    cdir = make_criteria(tmp_path / "criteria")
    dry = migformulas.run(db, cdir, tmp_path / "backup")
    assert not dry["applied"] and stored(db, "p1")[0] == FORMER
    assert {(t["kind"], t["key"], t["to"]) for t in dry["takeovers"]} == {
        ("line", "aesthetic", "x_esthetique"), ("line", "surface", "x_surface_utile"), ("cut", "office", "x_bureau"),
        ("like", "tiles", "x_sol")}
    r = migformulas.run(db, cdir, tmp_path / "backup", apply=True)
    assert r["applied"] and r["problems"] == []
    backup = tmp_path / "backup" / os.path.basename(r["backup"])
    assert backup.name.endswith("-formulas.db") and stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert stored(backup, "p1")[0] == FORMER                         # the copy holds the formulas before the move
    settings, base = stored(db, "p1")
    assert settings["weights"]["x_esthetique"] == 10 and settings["weights"]["aesthetic"] == 10   # former key kept
    assert settings["weights"]["x_surface_utile"] == 10 and settings["weights"]["surface"] == 0   # counted once
    assert settings["x_surface_utile"] == {"zero": 50, "full": 70, "curve": None}                 # the member's scale
    assert settings["cuts"]["x_bureau"] == {"on": True} and settings["likes"]["x_sol"] == -10
    assert base == settings and stored(db, "shared") == settings
    got = actions(r, "p1")
    assert ("dropped", "line", "layout") in got and ("dropped", "line", "summer") in got   # no criterion for them
    assert ("changed", "line", "surface") not in got


def test_apply_twice_changes_nothing_and_never_overwrites_a_member_value(tmp_path):
    db = tmp_path / "dashboard.db"
    mine = json.loads(json.dumps(FORMER))
    mine["weights"]["x_esthetique"] = 3                               # the member set it already
    make_db(db, {"p1": (FORMER, None), "p2": (mine, None)})
    cdir = make_criteria(tmp_path / "criteria")
    first = migformulas.run(db, cdir, tmp_path / "backup", apply=True)
    assert stored(db, "p2")[0]["weights"]["x_esthetique"] == 3
    assert ("kept", "line", "aesthetic") in actions(first, "p2")
    after = {p: stored(db, p) for p in ("p1", "p2")}
    second = migformulas.run(db, cdir, tmp_path / "backup", apply=True)
    assert second["backup"] is None                                   # nothing to write: no copy either
    assert {p: stored(db, p) for p in ("p1", "p2")} == after
    assert all(i["action"] != "moved" for f in second["formulas"] for i in f["items"])


def test_two_criteria_taking_over_the_same_line_are_both_refused(tmp_path):
    db = tmp_path / "dashboard.db"
    make_db(db, {"p1": (FORMER, None)})
    cdir = make_criteria(tmp_path / "criteria", {"esthetique": CRITERIA["esthetique"],
                                                 "joli": CRITERIA["esthetique"].replace("Intérieur", "Joli")})
    r = migformulas.run(db, cdir, tmp_path / "backup", apply=True)
    assert any("both x_esthetique and x_joli" in p for p in r["problems"])
    assert ("dropped", "line", "aesthetic") in actions(r, "p1") and stored(db, "p1")[0] == FORMER


def test_command_line(tmp_path, capsys):
    db = tmp_path / "var" / "dashboard.db"
    db.parent.mkdir()
    make_db(db, {"p1": (FORMER, None)})
    make_criteria(tmp_path / "criteria")
    cfg = tmp_path / "affut.toml"
    cfg.write_text('schema = 1\n[paths]\nvar_dir = "var"\n', encoding="utf-8")
    assert main(["--config", str(cfg), "migrate-formulas"]) == 0
    out = capsys.readouterr().out
    assert "formula of p1 (Alice):" in out and "MOVE " in out and "DROPPED   weight 10 of line layout" in out
    assert "dry run: 4 value(s) would be moved" in out and stored(db, "p1")[0] == FORMER
    assert "frozen legacy data: cat_safe, office_room, surface_eff" in out and "listing.legacy" in out
    assert main(["--config", str(cfg), "migrate-formulas", "--apply", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["applied"] and doc["backup"].startswith(str(tmp_path / "var" / "backup"))
    assert stored(db, "p1")[0]["weights"]["x_esthetique"] == 10


def test_a_line_turned_off_moves_as_zero_never_as_the_criterion_default(tmp_path):
    """A member who set a retired line to 0 keeps it off: the criterion taking it over gets weight 0, not its own."""
    off = json.loads(json.dumps(FORMER))
    off["weights"].update({"aesthetic": 0, "summer": 0})
    db = tmp_path / "dashboard.db"
    make_db(db, {"p1": (off, None)})
    cdir = make_criteria(tmp_path / "criteria")
    dry = actions(migformulas.run(db, cdir, tmp_path / "backup"), "p1")
    assert dry[("moved", "line", "aesthetic")]["value"] == 0
    assert "(turned off)" in dry[("moved", "line", "aesthetic")]["text"]
    assert ("off", "line", "summer") in dry and ("dropped", "line", "summer") not in dry   # nothing lost, said
    r = migformulas.run(db, cdir, tmp_path / "backup", apply=True)
    assert r["applied"] and stored(db, "p1")[0]["weights"]["x_esthetique"] == 0
    p1 = next(f for f in r["formulas"] if f["profile"] == "p1")
    assert p1["lost"] == 10                                           # layout only
