"""Duplicate groups and programmes as a criterion module sees them (critapi.Listing `flat`, `group`, `programme`;
customcrit.load_listings, critrun.to_listing, `consolidate`; docs/CUSTOMIZE.md "The Python module"). No network."""
import json

from appart import critrun, customcrit
from appart.features import programme

from test_customcrit import listing

T0 = "2026-11-20T10:00:00Z"

GROUP_TOML = """label = "Publications"
answer = "number"
[curve]
zero = 0
full = 50
[value]
module = "evaluate.py"
"""
# evaluate: 0 everywhere; consolidate: 10 x the listings of the group it sees + the publications of its flat
GROUP_MODULE = """from appart.critapi import Result


def evaluate(listing, answers, params):
    return Result.number(0, evidence="alone")


def consolidate(results, listings, params):
    out = {}
    for i in results:
        mine = listings[i]
        if mine.group is None:
            continue
        same = [j for j, l in listings.items() if l.group is not None and l.group["id"] == mine.group["id"]]
        flat = [j for j, l in listings.items() if l.flat == mine.flat]
        out[i] = Result.number(10 * len(same) + len(flat), evidence=mine.group["kind"] + " " + mine.flat)
    return out
"""


def group(conn, flats, kind="same"):
    """A duplicate group as features/dedup.py writes it: `flats` = one list of listing ids per flat."""
    gid = min(i for f in flats for i in f)
    conn.execute("INSERT INTO dup_groups(group_id, kind, n_members, created_at, updated_at) VALUES (?,?,?,?,?)",
                 (gid, kind, sum(len(f) for f in flats), T0, T0))
    for f in flats:
        for i in f:
            conn.execute("INSERT INTO listing_dups(listing_id, group_id, updated_at, flat_id) VALUES (?,?,?,?)",
                         (i, gid, T0, min(f)))
            conn.execute("INSERT OR REPLACE INTO features(listing_id, computed_at, rules_version, dup_group, data) "
                         "VALUES (?,?,1,?,'{}')", (i, T0, f"dup-{gid}"))
    conn.commit()
    return gid


def in_programme(conn, ids, lots):
    conn.executescript(programme.DDL)
    pid = f"prg-{min(ids)}"
    row = {"id": pid, "version": programme.VERSION, "lots": lots, "listings": len(ids)}
    conn.executemany("INSERT INTO programmes(listing_id, programme_id, data, updated_at) VALUES (?,?,?,?)",
                     [(i, pid, json.dumps(row), T0) for i in ids])
    conn.commit()
    return pid


def removed(conn, lid):
    conn.execute("UPDATE listings SET status = 'removed', removed_at = ? WHERE id = ?", (T0, lid))
    conn.commit()


def stock(conn):
    """Two publications of one flat (one removed), a programme of three lots (lot 1 published twice, lot 3
    removed), one listing published once."""
    ids = {k: listing(conn, k, n=n) for n, k in enumerate(("a1", "a2", "b1", "b2", "b3", "b4", "c"))}
    group(conn, [[ids["a1"], ids["a2"]]])
    group(conn, [[ids["b1"], ids["b2"]], [ids["b3"]], [ids["b4"]]], kind="lots")
    removed(conn, ids["a2"])
    removed(conn, ids["b4"])
    in_programme(conn, [ids["b1"], ids["b2"], ids["b3"]], lots=2)
    return ids


def test_load_listings_reads_the_group_the_flat_and_the_programme(conn):
    ids = stock(conn)
    by = {l["id"]: l for l in customcrit.load_listings(conn)}
    assert set(by) == {ids[k] for k in ("a1", "b1", "b2", "b3", "c")}           # active only
    a, b1, b3 = ids["a1"], ids["b1"], ids["b3"]
    assert by[a]["_dup"] == {"group": f"dup-{a}", "kind": "same", "flat": f"flat-{a}"}
    assert by[ids["b2"]]["_dup"] == {"group": f"dup-{b1}", "kind": "lots", "flat": f"flat-{b1}"}
    assert by[b3]["_dup"] == {"group": f"dup-{b1}", "kind": "lots", "flat": f"flat-{b3}"}
    assert by[ids["c"]]["_dup"] is None and by[ids["c"]]["_programme"] is None and by[a]["_programme"] is None
    assert by[b3]["_programme"] == {"id": f"prg-{b1}", "lots": 2, "listings": 3}
    gone = customcrit.load_listings(conn, ids=[ids["a2"]])[0]                     # any status when asked by id
    assert gone["_dup"] == by[a]["_dup"]

    view = critrun.to_listing(by[b3])
    assert view.flat == f"flat-{b3}" and dict(view.group) == {"id": f"dup-{b1}", "kind": "lots"}
    assert dict(view.programme) == {"id": f"prg-{b1}", "lots": 2, "listings": 3}
    assert "_dup" not in view.fields and "_programme" not in view.fields
    single = critrun.to_listing(by[ids["c"]])
    assert single.flat is None and single.group is None and single.programme is None


def test_an_older_database_without_flat_id(conn):
    a, b = listing(conn, "a"), listing(conn, "b", n=1)
    conn.execute("INSERT INTO dup_groups(group_id, kind, n_members, created_at, updated_at) VALUES (?,?,?,?,?)",
                 (a, "same", 2, T0, T0))
    for i in (a, b):
        conn.execute("INSERT INTO listing_dups(listing_id, group_id, updated_at) VALUES (?,?,?)", (i, a, T0))
    conn.commit()
    rows = customcrit.group_rows(conn)
    assert rows[a] == rows[b] == {"group": f"dup-{a}", "kind": "same", "flat": f"flat-{a}"}   # same: group = flat


def test_relatives_any_status_through_groups_and_programmes(conn):
    ids = stock(conn)
    other = listing(conn, "d", n=8)                      # same programme, in no duplicate group
    conn.execute("UPDATE programmes SET listing_id = ? WHERE listing_id = ?", (other, ids["b2"]))
    conn.commit()
    assert customcrit.relatives(conn, [ids["a1"]]) == [ids["a2"]]
    assert customcrit.relatives(conn, [ids["b3"]]) == sorted([ids["b1"], ids["b2"], ids["b4"], other])
    assert customcrit.relatives(conn, [ids["c"]]) == []


def test_consolidate_sees_every_publication_and_lot_of_a_group(cfg, conn, tmp_path):
    from test_critlocal import setup_dirs, write
    cfg.raw["enrich"]["enabled"] = False                 # a module without a question: no model needed
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, slug="publications", toml=GROUP_TOML, module=GROUP_MODULE)
    ids = stock(conn)
    out = critrun.run(cfg)
    assert out["errors"] == {} and out["evaluated"] == 5
    rows = {r["listing_id"]: (r["num"], r["evidence"]) for r in conn.execute("SELECT * FROM criteria_evals")}
    a, b1, b3 = ids["a1"], ids["b1"], ids["b3"]
    assert rows == {a: (22.0, f"same flat-{a}"),                 # sees its removed publication
                    b1: (42.0, f"lots flat-{b1}"), ids["b2"]: (42.0, f"lots flat-{b1}"),
                    b3: (41.0, f"lots flat-{b3}"),               # 4 listings in the group (one removed), 1 in its flat
                    ids["c"]: (0.0, "alone")}                    # published once: evaluate's value
    assert critrun.run(cfg)["evaluated"] == 0                     # unchanged: nothing rewritten


LEGACY_TOML = """label = "Surface utile d'avant"
answer = "number"
[curve]
zero = 0
full = 100
[value]
module = "evaluate.py"
"""
LEGACY_MODULE = """from appart.critapi import Result


def evaluate(listing, answers, params):
    old = listing.legacy or {}
    if "surface_eff" not in old:
        return Result.unknown("pas de surface d'avant")
    return Result.number(old["surface_eff"], evidence="surface utile figée")
"""


def test_a_local_criterion_reads_the_frozen_legacy_data(cfg, conn, tmp_path):
    """listing.legacy: what the former version computed (legacy_fields, db.migrate_legacy_fields), read-only."""
    from test_critlocal import setup_dirs, write
    cfg.raw["enrich"]["enabled"] = False
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, slug="surface_avant", toml=LEGACY_TOML, module=LEGACY_MODULE)
    ids = stock(conn)
    conn.execute("INSERT INTO legacy_fields VALUES (?, ?, ?)",
                 (ids["c"], json.dumps({"surface_eff": 57.5, "cat_safe": True}), T0))
    conn.commit()
    got = {x["id"]: x["_legacy"] for x in customcrit.load_listings(conn, ids=[ids["c"], ids["a1"]])}
    assert got == {ids["c"]: {"surface_eff": 57.5, "cat_safe": True}, ids["a1"]: None}
    assert critrun.run(cfg)["errors"] == {}
    rows = {r["listing_id"]: (r["status"], r["num"]) for r in conn.execute("SELECT * FROM criteria_evals")}
    assert rows[ids["c"]] == ("ok", 57.5) and rows[ids["a1"]][1] is None
