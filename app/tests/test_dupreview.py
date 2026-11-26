"""Review of the duplicate detection: confidence classes of the pairs, the decisions of the owners (authoritative,
kept across recomputation), their conflicts, the queue and the report."""
import json
import re
from pathlib import Path

import pytest

from appart import dupreview, readlayer
from appart.cli import main
from appart.features import dedup
from appart.features.dedup import Params
from test_dedup import DESC, OTHER, H, L, insert, set_hashes

KEY = "40086215-d207-448d-8d91-0e74d62651c7"
PIC = "https://cdn.invalid/4/0/0/8/{}.jpg?seal=1"


def run(rows, hashes=None, decisions=None, **params):
    return dedup.compute(rows, hashes, Params(**params), decisions=decisions)


def cands(res):
    return {(e["a"], e["b"]): (e["cls"], e["rule"], e["merged"]) for e in res.candidates}


def D(n, a, b, decision, at=None):
    return {"id": n, "a": a, "b": b, "decision": decision, "decided_at": at or f"2026-11-12T10:{n:02d}:00Z"}


# ---- classes ----------------------------------------------------------------------------------------------------------
def test_strong_evidence_is_sure_and_never_queued():
    six = [H[n] for n in range(1, 7)]
    res = run([L(1), L(2, source="jinka"), L(3, reference="LOT-123456", rent_cc=1700.0), L(4, source="inli", reference="LOT-123456", surface=70.3, rent_cc=1700.0),
               L(5, source_id="x9", surface=90.0), L(6, source="jinka", origin="bienici", origin_id="x9", surface=91.0)],
              {1: six, 2: six})
    assert res.groups == {1: 1, 2: 1, 3: 3, 4: 3, 5: 5, 6: 5} and res.candidates == []
    # two pictures in common are sure only with a similar text
    two = {1: [H[1], H[2], H[3]], 2: [H[1], H[2], H[9]]}
    assert cands(run([L(1), L(2, source="jinka")], two)) == {(1, 2): ("probable", "photos:few", "same")}
    assert cands(run([L(1, description=DESC), L(2, source="jinka", description=DESC)], two)) == {}


def test_weak_evidence_that_merges_is_uncertain_or_probable():
    few = dict(photos=["https://img.invalid/a.jpg", "https://img.invalid/b.jpg"])
    res = run([L(1, description=DESC, **few), L(2, source="jinka", description=DESC, **few)], {1: [H[1], H[2]], 2: [H[1], H[7]]})
    assert res.groups == {1: 1, 2: 1} and cands(res) == {(1, 2): ("uncertain", "photo+text", "same")}
    # description only: identical is probable, merely very similar is uncertain
    res = run([L(1, description=DESC), L(2, source="seloger", photos=[], description=DESC)], {1: [H[1], H[2]]})
    assert cands(res) == {(1, 2): ("probable", "description:identical", "same")}
    close = DESC + " Visites sur rendez-vous uniquement."
    res = run([L(1, description=DESC), L(2, source="seloger", photos=[], description=close, rent_cc=1580.0)], {1: [H[1], H[2]]})
    sim = res.candidates[0]["desc_sim"]
    assert 0.85 <= sim < 0.97 and cands(res) == {(1, 2): ("uncertain", "description", "same")}
    # ... unless the two also state the same rent, surface and floor: probable, no question
    res = run([L(1, description=DESC), L(2, source="seloger", photos=[], description=close)], {1: [H[1], H[2]]})
    assert cands(res) == {(1, 2): ("probable", "description:facts", "same")}
    # same advertiser, new reference, same floor
    hs = [H[1], H[2], H[3], H[4]]
    again = [L(1, floor=1, reference="267", agency_name="l'Adresse"), L(2, floor=1, reference="278", agency_name="l'Adresse")]
    assert cands(run(again, {1: hs, 2: hs})) == {(1, 2): ("uncertain", "new-reference", "same")}
    # two communes, positions close
    near = [L(1, lat=48.9000, lon=2.2000, geo_precision_m=50.0), L(2, insee="92025", lat=48.9060, lon=2.2010, geo_precision_m=50.0)]
    assert cands(run(near, {1: hs, 2: hs})) == {(1, 2): ("uncertain", "cross-commune", "same")}


def test_a_listing_tied_by_a_sure_pair_is_not_a_question():
    """1 and 2 share six pictures; 3 (an e-mail row) has the text of 1 almost word for word: one question, 3 with the
    flat, and none about 1 and 2."""
    six = [H[n] for n in range(1, 7)]
    close = DESC + " Visites sur rendez-vous uniquement."
    res = run([L(1, description=DESC), L(2, source="jinka", description=DESC), L(3, source="seloger", photos=[], description=close, rent_cc=1580.0)],
              {1: six, 2: six})
    assert res.groups == {1: 1, 2: 1, 3: 1}
    assert len(res.candidates) == 1 and res.candidates[0]["cls"] == "uncertain" and res.candidates[0]["b"] == 3


def test_near_misses_are_not_merged_but_queued():
    # same commune, surface, rooms, floor and rent, not one picture in common: the rule does nothing, the owners decide
    # same commune, surface, rooms and rent, a floor unknown, not one picture in common: the rule does nothing, the owners decide
    rows = [L(1, floor=2, rent_cc=1460.27, surface=66.0), L(2, source="seloger", floor=None, rent_cc=1460.27, surface=66.0, photos=[])]
    res = run(rows, {1: [H[1], H[2]]})
    assert res.groups == {1: None, 2: None} and cands(res) == {(1, 2): ("near_miss", "facts", "apart")}
    assert res.weak == []                                             # the old "near misses" keep their meaning
    for change in ({"rent_cc": 1470.0}, {"surface": 66.8}, {"floor": 3}, {"rent_cc": None}):
        assert cands(run([rows[0], {**rows[1], **change}], {1: [H[1], H[2]]})) == {}, change
    assert cands(run([rows[0], {**rows[1], "rent_cc": 1463.0}], {1: [H[1], H[2]]})) == {(1, 2): ("near_miss", "facts", "apart")}
    # similar text, pictures on both sides, none in common
    close = DESC.replace("Cave et parking en sous-sol.", "Une cave. Visites sur rendez-vous.")
    res = run([L(1, description=DESC, rent_cc=1400.0), L(2, source="jinka", description=close)], {1: [H[1], H[2]], 2: [H[5], H[6]]})
    assert res.groups == {1: None, 2: None} and cands(res) == {(1, 2): ("near_miss", "text:similar", "apart")}
    assert len(res.weak) == 1
    # one advertiser, two references on one site, a floor unknown: the veto may be noise
    hs = [H[1], H[2], H[3], H[4]]
    veto = [L(1, reference="1865", agency_name="Nexity", floor=5), L(2, reference="1861", agency_name="Nexity")]
    res = run(veto, {1: hs, 2: hs})
    assert res.groups == {1: None, 2: None} and cands(res) == {(1, 2): ("near_miss", "veto:reference", "apart")}
    res = run(veto, {1: hs, 2: hs}, group_twin_lots=True)
    assert res.kinds == {1: "lots"} and cands(res) == {(1, 2): ("near_miss", "veto:reference", "lots")}
    # two lots of the landlord's own site on one floor
    res = run([L(1, source="inli", floor=2), L(2, source="inli", floor=2)], {1: hs, 2: hs})
    assert cands(res) == {(1, 2): ("near_miss", "lots:same-floor", "apart")}
    # other floors: two dwellings for sure, nothing to review
    assert cands(run([L(1, floor=1), L(2, floor=2)], {1: hs, 2: hs}, group_twin_lots=True)) == {}


def test_one_question_per_pair_of_flats():
    """An e-mail row that looks like a flat published three times is one question, not three."""
    six = [H[n] for n in range(1, 7)]
    rows = [L(1, floor=3, rent_cc=1460.27), L(2, source="jinka", floor=3, rent_cc=1461.0), L(3, source="cdchabitat", rent_cc=1460.27),
            L(4, source="seloger", rent_cc=1460.27, photos=[])]
    res = run(rows, {1: six, 2: six, 3: six})
    assert res.groups == {1: 1, 2: 1, 3: 1, 4: None}
    assert cands(res) == {(1, 4): ("near_miss", "facts", "apart")}          # one member stands for its flat


# ---- e-mail placeholders (`img-<picture key>`) ----------------------------------------------------------------------
def test_placeholder_and_the_real_row_holding_its_picture():
    real = L(1, source="seloger", source_id="262AFLARBZEY", photos=[PIC.format("aaaaaaaa-0000-4000-8000-000000000001"), PIC.format(KEY)])
    ghost = L(2, source="seloger", source_id=f"img-{KEY}", photos=[], thumbnail_url=PIC.format(KEY))
    res = run([real, ghost])
    assert res.groups == {1: 1, 2: 1} and res.evidence[2]["basis"] == "picture"
    assert cands(res) == {(1, 2): ("probable", "placeholder:picture", "same")}
    # the e-mail states another surface: never merged on the picture, but shown
    res = run([real, {**ghost, "surface": 80.0}])
    assert res.groups == {1: None, 2: None} and cands(res) == {(1, 2): ("near_miss", "placeholder:picture", "apart")}
    # the picture of another ad, or a row of another site: nothing
    assert run([real, {**ghost, "source_id": "img-bbbbbbbb-0000-4000-8000-000000000002", "rent_cc": 1900.0}]).candidates == []
    assert run([{**real, "source": "leboncoin"}, {**ghost, "rent_cc": 1900.0}]).candidates == []


def test_two_placeholders_of_one_flat_are_a_candidate():
    """Listings 800 and 1160: the same flat of Le Vésinet in two alerts, each with another picture, nothing else known."""
    mail = dict(source="seloger", insee="78650", postal_code="78110", surface=95.4, rooms=4, rent_cc=2070.0, photos=None)
    rows = [L(800, source_id=f"img-{KEY}", **mail), L(1160, source_id="img-82e2396e-e188-49da-8ae5-b77cc498fa10", **mail),
            L(900, insee="78650", postal_code="78110", surface=95.0, rooms=4, rent_cc=2300.0)]
    res = run(rows)
    assert res.groups[800] is None and res.groups[1160] is None
    assert cands(res) == {(800, 1160): ("near_miss", "placeholder:facts", "apart")}
    # a placeholder comes before an ordinary pair with the same facts
    plain = run([L(1, surface=95.0, rent_cc=2070.0), L(2, source="leboncoin", surface=95.0, rent_cc=2070.0)])
    assert res.candidates[0]["score"] > plain.candidates[0]["score"]


# ---- decisions --------------------------------------------------------------------------------------------------------
def test_same_overrides_a_veto_and_missing_evidence():
    hs = [H[1], H[2], H[3]]
    rows = [L(1, floor=1), L(2, floor=2)]                                   # other floors: two dwellings for the rule
    assert run(rows, {1: hs, 2: hs}).groups == {1: None, 2: None}
    res = run(rows, {1: hs, 2: hs}, [D(1, 1, 2, "same")])
    assert res.groups == {1: 1, 2: 1} and res.kinds == {1: "same"} and res.evidence[2]["basis"] == "decision"
    assert res.candidates == [] and [d["id"] for d in res.applied] == [1]
    # nothing in common at all, not even the candidate conditions
    rows = [L(1), L(2, insee="92025", surface=40.0, rooms=2)]
    assert run(rows, None, [D(1, 2, 1, "same")]).groups == {1: 1, 2: 1}
    # a third publication only has to fit one of the two rows the decision declared one flat
    rows = [L(1, floor=1), L(2, floor=2), L(3, source="jinka", floor=2)]
    res = run(rows, {1: hs, 2: hs, 3: hs}, [D(1, 1, 2, "same")])
    assert res.groups == {1: 1, 2: 1, 3: 1}


def test_same_between_two_groups_keeps_every_publication_of_both():
    """"Signaler un doublon" between two cards: the rule had made two groups whose facts differ (surface, commune);
    the decision bridges them and nobody is left out, although 2 and 4 could not be one flat for the rule."""
    six, other = [H[n] for n in range(1, 7)], [H[n] for n in range(7, 12)]
    rows = [L(1), L(2, source="jinka"), L(3, insee="95018", surface=84.0, rooms=4), L(4, source="jinka", insee="95018", surface=84.0, rooms=4)]
    hashes = {1: six, 2: six, 3: other, 4: other}
    assert run(rows, hashes).groups == {1: 1, 2: 1, 3: 3, 4: 3}
    res = run(rows, hashes, [D(1, 1, 3, "same")])
    assert res.groups == {1: 1, 2: 1, 3: 1, 4: 1} and res.kinds == {1: "same"} and res.refused == [] and res.candidates == []
    # ... as twin lots: one card, two flats
    res = run(rows, hashes, [D(1, 1, 3, "lots")])
    assert res.groups == {1: 1, 2: 1, 3: 1, 4: 1} and res.kinds == {1: "lots"}
    # 2 ≠ 4 on top of 1 = 3: the two cannot both hold with the rule's ties; the weakest tie is cut, nothing crashes
    res = run(rows, hashes, [D(1, 1, 3, "same"), D(2, 2, 4, "different")])
    assert len(res.splits) == 1 and res.groups[2] != res.groups[4] and sum(1 for g in res.groups.values() if g is not None) == 3


def test_different_overrides_the_evidence_also_through_a_third_listing():
    six, two = [H[n] for n in range(1, 7)], [H[1], H[2], H[11], H[12]]
    rows = [L(1), L(2, source="jinka"), L(3, source="inli")]
    hashes = {1: six, 2: six, 3: two}                                       # 1-2: six pictures; 3 shares two with each
    assert run(rows, hashes).groups == {1: 1, 2: 1, 3: 1}
    res = run(rows, hashes, [D(1, 1, 2, "different")])                      # the strongest pair is refused
    assert res.groups[1] != res.groups[2] or res.groups[1] is None
    # 3 would tie 1 and 2 together again: it stays with one of them only, the other tie is cut and reported
    assert sorted(len(m) for m in res.members.values()) == [2]
    assert len(res.splits) >= 1 and all(s["decision"]["id"] == 1 for s in res.splits)
    # 1 ≠ 3: the weakest tie of the chain 1-2-3 is the one cut (2-3, two pictures), 1 and 2 stay together
    res = run(rows, hashes, [D(1, 1, 3, "different")])
    assert res.groups == {1: 1, 2: 1, 3: None}
    assert [(s["cut"]["a"], s["cut"]["b"]) for s in res.splits] == [(2, 3)] or [(s["cut"]["a"], s["cut"]["b"]) for s in res.splits] == [(1, 3), (2, 3)]
    assert res.candidates == []                                             # answered: no question about 3 and that flat


def test_lots_forces_one_card_of_kind_lots_and_never_one_flat():
    six = [H[n] for n in range(1, 7)]
    rows = [L(1), L(2, source="jinka")]
    assert run(rows, {1: six, 2: six}).kinds == {1: "same"}
    res = run(rows, {1: six, 2: six}, [D(1, 1, 2, "lots")])
    assert res.groups == {1: 1, 2: 1} and res.kinds == {1: "lots"}
    # also when the rule would not group twin lots, and without any evidence
    res = run([L(1), L(2, surface=90.0)], None, [D(1, 1, 2, "lots")], group_twin_lots=False)
    assert res.groups == {1: 1, 2: 1} and res.kinds == {1: "lots"}


def test_conflicting_decisions_never_crash_the_newest_wins():
    rows = [L(1), L(2, source="jinka"), L(3, source="inli")]
    # A = B, B = C, then an older A ≠ C
    res = run(rows, None, [D(3, 1, 2, "same"), D(2, 2, 3, "same"), D(1, 1, 3, "different")])
    assert res.groups == {1: 1, 2: 1, 3: 1}
    assert [(c["ignored"]["id"], sorted(x["id"] for x in c["against"])) for c in res.conflicts] == [(1, [2, 3])]
    # the same three, A ≠ C being the newest: the older decision that closes the chain is the one ignored
    res = run(rows, None, [D(1, 1, 2, "same"), D(2, 2, 3, "same"), D(3, 1, 3, "different")])
    assert res.groups == {1: None, 2: 2, 3: 2}
    assert [(c["ignored"]["id"], sorted(x["id"] for x in c["against"])) for c in res.conflicts] == [(1, [2, 3])]
    # twin lots through a chain of "same": A = B, B twin lot of C, A = C
    res = run(rows, None, [D(3, 1, 2, "same"), D(2, 2, 3, "lots"), D(1, 1, 3, "same")])
    assert res.kinds == {1: "lots"} and [c["ignored"]["id"] for c in res.conflicts] == [1]
    # a decision about a listing that is gone, an unknown word: ignored, reported
    res = run(rows, None, [D(1, 1, 99, "same"), D(2, 1, 2, "maybe")])
    assert res.groups == {1: None, 2: None, 3: None} and [d["id"] for d in res.orphans] == [1] and res.conflicts == []


# ---- storage ----------------------------------------------------------------------------------------------------------
@pytest.fixture
def three(conn):
    """a and b: six pictures in common (sure). c: an e-mail row with the facts of a but for 3 EUR, its floor unknown
    (near miss: at the very same rent it would be folded into the flat without a question, rule `placeholder:unique`)."""
    a = insert(conn, source_id="a", floor=2)
    b = insert(conn, source="jinka", source_id="b", floor=2)
    c = insert(conn, source="seloger", source_id=f"img-{KEY}", rent_cc=1503.0)
    for i in (a, b):
        set_hashes(conn, i, [H[n] for n in range(1, 7)])
    return a, b, c


def groups_of(conn):
    return dict(conn.execute("SELECT listing_id, group_id FROM listing_dups").fetchall())


def test_candidates_are_stored_with_their_evidence(conn, cfg, three):
    a, b, c = three
    dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    rows = [dict(r) for r in conn.execute("SELECT * FROM dup_candidates")]
    assert [(r["a_id"], r["b_id"], r["class"], r["rule"], r["merged"]) for r in rows] == [(a, c, "near_miss", "placeholder:facts", "apart")]
    facts = json.loads(rows[0]["evidence"])
    assert facts["surface"] == [70.0, 70.0] and facts["rent"] == [1500.0, 1503.0] and facts["floor"] == [2, None]
    assert facts["placeholder"] == [False, True] and facts["same_commune"] is True and facts["rent_gap"] == 3.0
    assert facts["groups"] == [a, None] and facts["photo_pairs"] == []
    dedup.regroup(conn, cfg.raw, "2026-11-12T11:00:00Z")                      # unchanged: not rewritten
    assert conn.execute("SELECT created_at, updated_at FROM dup_candidates").fetchone()[:] == ("2026-11-12T10:00:00Z",) * 2
    # matching pictures are named by their addresses
    d = insert(conn, source="inli", source_id="d", surface=90.0)
    e = insert(conn, source="jinka", source_id="e", surface=90.0)
    set_hashes(conn, d, [H[7], H[8], H[9]])
    set_hashes(conn, e, [H[10], H[8], H[7]])
    dedup.regroup(conn, cfg.raw, "2026-11-12T12:00:00Z")
    row = conn.execute("SELECT * FROM dup_candidates WHERE a_id=?", (d,)).fetchone()
    assert (row["class"], row["rule"], row["n_photos"]) == ("probable", "photos:few", 2)
    assert sorted(json.loads(row["evidence"])["photo_pairs"]) == [
        [f"https://img.invalid/{d}/0.jpg", f"https://img.invalid/{e}/2.jpg"], [f"https://img.invalid/{d}/1.jpg", f"https://img.invalid/{e}/1.jpg"]]


def test_decisions_are_applied_at_once_and_survive_a_full_recompute(conn, cfg, three):
    a, b, c = three
    dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    assert groups_of(conn) == {a: a, b: a}
    d = dupreview.decide(conn, c, a, "same", "p2", "même annonce, vue dans deux alertes", "2026-11-12T10:05:00Z")
    assert (d["a_id"], d["b_id"], d["class_at"], d["rule_at"], d["decided_by"]) == (a, c, "near_miss", "placeholder:facts", "p2")
    assert json.loads(d["evidence"])["facts"]["rent"] == [1500.0, 1503.0]
    res = dupreview.apply(conn, cfg.raw, "2026-11-12T10:05:01Z")
    assert groups_of(conn) == {a: a, b: a, c: a} and dupreview.outcome(res, d)["applied"] is True
    assert conn.execute("SELECT COUNT(*) FROM dup_candidates").fetchone()[0] == 0          # decided: out of the queue
    assert conn.execute("SELECT basis FROM listing_dups WHERE listing_id=?", (c,)).fetchone()[0] == "decision"
    # a full pass from scratch (another process: nothing kept in memory), then a listing change: still there
    dedup._EVIDENCE.update(key=None, evidence=None)
    dedup.regroup(conn, cfg.raw, "2026-11-12T11:00:00Z")
    conn.execute("UPDATE listings SET rent_cc=1900.0, floor=5 WHERE id=?", (c,))
    conn.commit()
    dedup.regroup(conn, cfg.raw, "2026-11-12T12:00:00Z")
    assert groups_of(conn) == {a: a, b: a, c: a}
    # changed to "different": apart at once, and the pair does not come back in the queue
    d2 = dupreview.change(conn, d["id"], "different", "p1", None, "2026-11-12T12:05:00Z")
    assert d2["id"] == d["id"] and d2["note"] == d["note"] and d2["class_at"] == "near_miss" and d2["decided_by"] == "p1"
    dupreview.apply(conn, cfg.raw, "2026-11-12T12:05:01Z")
    assert groups_of(conn) == {a: a, b: a}
    conn.execute("UPDATE listings SET rent_cc=1502.0, floor=NULL WHERE id=?", (c,))
    conn.commit()
    dedup.regroup(conn, cfg.raw, "2026-11-12T12:06:00Z")
    assert conn.execute("SELECT COUNT(*) FROM dup_candidates").fetchone()[0] == 0
    # deleted: the rule decides again, the question is back
    assert dupreview.revoke(conn, d["id"])["decision"] == "different" and dupreview.revoke(conn, d["id"]) is None
    dupreview.apply(conn, cfg.raw, "2026-11-12T12:07:00Z")
    assert conn.execute("SELECT COUNT(*) FROM dup_candidates").fetchone()[0] == 1


def test_a_different_decision_splits_a_group_the_rule_made(conn, cfg, three):
    a, b, c = three
    dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    d = dupreview.decide(conn, a, b, "different", "p1", None, "2026-11-12T10:05:00Z")
    assert d["class_at"] is None                                             # a sure pair: not in the queue, decided by hand
    dupreview.apply(conn, cfg.raw, "2026-11-12T10:05:01Z")
    assert groups_of(conn) == {}
    assert set(dict(conn.execute("SELECT listing_id, dup_group FROM features").fetchall()).values()) == {None}
    with pytest.raises(ValueError):
        dupreview.decide(conn, a, a, "same", "p1", None, "2026-11-12T10:06:00Z")
    with pytest.raises(ValueError):
        dupreview.decide(conn, a, 9999, "same", "p1", None, "2026-11-12T10:06:00Z")
    with pytest.raises(ValueError):
        dupreview.decide(conn, a, b, "maybe", "p1", None, "2026-11-12T10:06:00Z")


def test_decisions_follow_a_renamed_or_recreated_listing(conn, cfg, three):
    a, b, c = three
    dupreview.decide(conn, a, c, "same", "p2", None, "2026-11-12T10:05:00Z")
    dupreview.apply(conn, cfg.raw, "2026-11-12T10:05:01Z")
    # the placeholder becomes the real ad (captures._adopt_placeholder): same row, other source_id
    conn.execute("UPDATE listings SET source_id='262AFLARBZEY' WHERE id=?", (c,))
    conn.commit()
    dedup.regroup(conn, cfg.raw, "2026-11-12T11:00:00Z")
    assert groups_of(conn)[c] == a
    assert conn.execute("SELECT b_key FROM dup_decisions").fetchone()[0] == "seloger:262AFLARBZEY"
    # the row is created again under another id (database rebuilt): the decision finds it by source and source_id
    conn.execute("DELETE FROM features WHERE listing_id=?", (c,))
    conn.execute("DELETE FROM listing_dups WHERE listing_id=?", (c,))
    conn.execute("DELETE FROM listings WHERE id=?", (c,))
    c2 = insert(conn, source="seloger", source_id="262AFLARBZEY", floor=7, surface=40.0)
    assert c2 != c
    res = dedup.regroup(conn, cfg.raw, "2026-11-12T12:00:00Z")
    assert groups_of(conn)[c2] == a and res.orphans == []
    assert tuple(conn.execute("SELECT a_id, b_id FROM dup_decisions").fetchone()) == (a, c2)


def test_queue_and_report(conn, cfg, three, tmp_path, capsys):
    a, b, c = three
    e = insert(conn, source="leboncoin", source_id="e")
    dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    q = dupreview.queue(conn)
    assert q["counts"] == {"probable": 0, "uncertain": 0, "near_miss": 3, "to_review": 3, "decided": 0, "conflicts": 0, "archived": 0, "by_claude": 0}
    case = next(p for p in q["pending"] if p["b"]["id"] == c)
    assert case["a"] == {"id": a, "key": "bienici:a", "source": "bienici", "status": "active",
                         "group": {"label": f"dup-{a}", "kind": "same", "members": ["jinka:b"]}}
    assert case["b"]["group"] is None and case["class"] == "near_miss" and case["facts"]["rent"] == [1500.0, 1503.0]
    # a = c, c = e, then (older) a ≠ e: a conflict, reported, nothing crashes
    dupreview.decide(conn, a, e, "different", "p1", None, "2026-11-12T10:01:00Z")
    dupreview.decide(conn, a, c, "same", "p2", "vu sur place", "2026-11-12T10:02:00Z")
    dupreview.decide(conn, c, e, "same", "p2", None, "2026-11-12T10:03:00Z")
    res = dupreview.apply(conn, cfg.raw, "2026-11-12T10:04:00Z")
    assert groups_of(conn) == {a: a, b: a, c: a, e: a} and len(res.conflicts) == 1
    q = dupreview.queue(conn)
    assert q["counts"]["decided"] == 3 and q["counts"]["conflicts"] == 1 and q["counts"]["to_review"] == 0
    assert [(d["decision"], d["state"], d["decided_by"]) for d in q["decided"]] == [
        ("same", "applied", "p2"), ("same", "applied", "p2"), ("different", "conflict", "p1")]
    assert len(q["decided"][2]["against"]) == 2 and q["decided"][1]["note"] == "vu sur place"
    assert dupreview.feedback(conn) == [{"class": "near_miss", "rule": "facts", "same": 0, "different": 1, "lots": 0},
                                         {"class": "near_miss", "rule": "placeholder:facts", "same": 2, "different": 0, "lots": 0}]
    conn.close()
    text = Path(cfg.base / "config.toml").read_text(encoding="utf-8")
    text = re.sub(r"(?m)^(\[dedup\]\n)enabled\s*=\s*\w+", r"\1enabled = true", text)
    conf = tmp_path / "config.toml"
    conf.write_text(re.sub(r'(?m)^db = ".*"', f'db = "{cfg.db_path}"', text), encoding="utf-8")
    assert main(["--config", str(conf), "dedup", "--no-fetch", "--report"]) == 0
    out = capsys.readouterr().out
    assert "3 decisions applied" not in out and "2 decisions applied, 1 decisions with a PROBLEM" in out
    assert "review queue: 0 pairs to review" in out and "decisions: 3 (2 same, 1 different, 0 twin lots)" in out
    assert re.search(rf"PROBLEM    decision #\d+ \(listing #{a} ≠ #{e}\) is ignored: it contradicts the more recent", out)
    assert "note: vu sur place" in out and "[was near_miss / placeholder:facts]" in out
    assert re.search(r"near_miss\s+placeholder:facts\s+2 /\s+0 /\s+0", out)


def test_read_layer_and_slim_export_follow_the_decisions(conn, cfg, three):
    a, b, c = three
    dupreview.decide(conn, a, c, "lots", "p1", None, "2026-11-12T10:05:00Z")
    dupreview.apply(conn, cfg.raw, "2026-11-12T10:05:01Z")
    ls = {l["id"]: l for l in readlayer.load_listings(cfg.db_path, cfg)}
    assert ls[c]["dup"]["kind"] == "lots" and ls[c]["dup"]["n"] == 3 and ls[c]["dup"]["basis"] == "decision"
    assert readlayer.export_slim(cfg.db_path, cfg)["count"] == 3


def test_kill_switch_keeps_the_decision_for_later(conn, cfg, three):
    a, b, c = three
    dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    cfg.raw["dedup"]["enabled"] = False
    d = dupreview.decide(conn, a, c, "same", "p1", None, "2026-11-12T10:05:00Z")
    assert dupreview.apply(conn, cfg.raw, "2026-11-12T10:05:01Z") is None
    assert dupreview.outcome(None, d) == {"applied": False, "reason": "disabled", "conflicts": [], "splits": []}
    assert groups_of(conn) == {a: a, b: a}
    cfg.raw["dedup"]["enabled"] = True
    dedup.regroup(conn, cfg.raw, "2026-11-12T11:00:00Z")
    assert groups_of(conn) == {a: a, b: a, c: a}


def test_review_tables_are_created_on_a_database_that_predates_them(conn, cfg, three):
    conn.execute("DROP TABLE dup_candidates")
    conn.execute("DROP TABLE dup_decisions")
    conn.commit()
    assert readlayer.export_slim(cfg.db_path, cfg)["count"] == 3              # the read layer never needs them
    c2 = dupreview.connect(cfg.db_path)
    assert dupreview.queue(c2)["counts"]["to_review"] == 0
    c2.close()
    dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    assert conn.execute("SELECT COUNT(*) FROM dup_candidates").fetchone()[0] == 1


# ---- an automatic reviewer (decided_by = "claude") and its tooling ---------------------------------------------------
def test_a_human_decision_always_wins_over_claude(conn, cfg, three):
    a, b, c = three
    dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    d = dupreview.decide(conn, a, c, "same", "claude", "mêmes surface, loyer et étage au centime", "2026-11-12T10:01:00Z")
    assert d["decided_by"] == "claude" and d["class_at"] == "near_miss"
    dupreview.apply(conn, cfg.raw, "2026-11-12T10:01:01Z")
    assert groups_of(conn)[c] == a and dupreview.queue(conn)["counts"]["by_claude"] == 1
    # claude may revise its own decision
    assert dupreview.decide(conn, a, c, "lots", "claude", "autre lot", "2026-11-12T10:02:00Z")["decision"] == "lots"
    # an owner overturns it: the decision is his from now on
    d2 = dupreview.change(conn, d["id"], "different", "p2", None, "2026-11-12T10:03:00Z")
    assert (d2["id"], d2["decision"], d2["decided_by"], d2["note"]) == (d["id"], "different", "p2", "autre lot")
    assert dupreview.queue(conn)["counts"]["by_claude"] == 0
    # ... and claude can neither change it back nor delete it
    with pytest.raises(dupreview.Superseded):
        dupreview.decide(conn, c, a, "same", "claude", "encore", "2026-11-12T10:04:00Z")
    with pytest.raises(dupreview.Superseded):
        dupreview.change(conn, d["id"], "same", "claude", None, "2026-11-12T10:04:00Z")
    with pytest.raises(dupreview.Superseded):
        dupreview.revoke(conn, d["id"], by="claude")
    row = dupreview.get(conn, d["id"])
    assert (row["decision"], row["decided_by"]) == ("different", "p2")
    assert dupreview.revoke(conn, d["id"], by="p1")["decided_by"] == "p2"          # an owner may delete any decision


def conf_for(cfg, tmp_path):
    text = Path(cfg.base / "config.toml").read_text(encoding="utf-8")
    text = re.sub(r"(?m)^(\[dedup\]\n)enabled\s*=\s*\w+", r"\1enabled = true", text)
    conf = tmp_path / "config.toml"
    conf.write_text(re.sub(r'(?m)^db = ".*"', f'db = "{cfg.db_path}"', text), encoding="utf-8")
    return str(conf)


def test_dup_cases_gives_a_reviewer_everything(conn, cfg, three, tmp_path, capsys):
    a, b, c = three
    conn.execute("UPDATE listings SET description=?, title='T3 lumineux', agency_name='Agence A', reference='R-1', address='rue Hoche', "
                 "charges=120, bedrooms=2 WHERE id=?", (DESC, a))
    conn.commit()
    dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    var = Path(cfg.db_path).parent
    (var / "photos" / str(a)).mkdir(parents=True)                      # photo cache of a collected listing
    (var / "photos" / str(a) / "photo_1.jpg").write_bytes(b"x")
    (var / "photos" / str(a) / "manifest.json").write_text(json.dumps({f"https://img.invalid/{a}/0.jpg": "photo_1.jpg",
                                                                        f"https://img.invalid/{a}/1.jpg": "", "x": "../../etc/passwd"}))
    folder = var / "captures" / "photos" / "seloger" / f"img-{KEY}"    # copies uploaded by the owner's browser
    folder.mkdir(parents=True)
    (folder / "aa11.jpg").write_bytes(b"x")
    (folder / "index.json").write_text(json.dumps([{"file": "aa11.jpg", "url": "https://cdn.invalid/p.jpg", "kind": "gallery", "order": 0}]))
    conn.close()
    conf = conf_for(cfg, tmp_path)
    assert main(["--config", conf, "dup-cases", "--pending", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["count"] == 1 and len(out["cases"]) == 1
    case = out["cases"][0]
    assert (case["class"], case["rule"], case["stands"]) == ("near_miss", "placeholder:facts", "apart")
    A, B = case["a"], case["b"]
    assert (A["id"], B["id"]) == (a, c) and A["key"] == "bienici:a" and A["url"] and A["title"] == "T3 lumineux"
    assert A["description"] == DESC and A["rent_cc"] == 1500.0 and A["charges"] == 120 and A["bedrooms"] == 2 and A["floor"] == 2
    assert A["agency_name"] == "Agence A" and A["reference"] == "R-1" and A["address"] == "rue Hoche" and A["city"] == "Trappes"
    assert A["first_seen_at"] and "total_cost_month" in A and "lat" in A and "geo_precision_m" in A
    assert A["local_photos"] == [str(var / "photos" / str(a) / "photo_1.jpg")] and len(A["photo_urls"]) == 6
    assert B["local_photos"] == [str(folder / "aa11.jpg")]
    assert A["group"]["kind"] == "same" and [(m["id"], m["key"]) for m in A["group"]["other_members"]] == [(b, "jinka:b")] and B["group"] is None
    ev = case["evidence"]
    assert ev["photos_in_common"] == 0 and ev["rent_gap"] == 3.0 and ev["same_commune"] is True and ev["placeholder"] == [False, True]
    # filters, and the plain listing
    assert main(["--config", conf, "dup-cases", "--class", "uncertain", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"count": 0, "cases": []}
    assert main(["--config", conf, "dup-cases", "--class", "near_miss", "--limit", "1"]) == 0
    text = capsys.readouterr().out
    assert f"#{a}" in text and f"#{c}" in text and "1 pending cases" in text


def test_dup_decide_goes_through_the_same_path_as_the_dashboard(conn, cfg, three, tmp_path, capsys):
    a, b, c = three
    dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    conf = conf_for(cfg, tmp_path)
    assert main(["--config", conf, "dup-decide", str(c), str(a), "same", "--by", "claude", "--note", "même annonce", "--dry-run"]) == 0
    assert "dry run" in capsys.readouterr().out and conn.execute("SELECT COUNT(*) FROM dup_decisions").fetchone()[0] == 0
    assert groups_of(conn) == {a: a, b: a}
    assert main(["--config", conf, "dup-decide", str(c), str(a), "same", "--by", "claude", "--note", "même annonce"]) == 0
    out = capsys.readouterr().out
    assert "recorded" in out and out.rstrip().endswith("applied")
    row = dict(conn.execute("SELECT * FROM dup_decisions").fetchone())
    assert (row["a_id"], row["b_id"], row["decision"], row["decided_by"], row["note"], row["rule_at"]) == (a, c, "same", "claude", "même annonce", "placeholder:facts")
    assert groups_of(conn) == {a: a, b: a, c: a}                              # grouped at once
    assert main(["--config", conf, "dup-cases", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["count"] == 0                   # no longer pending
    # an owner decides otherwise; claude is then refused, dry run included, and nothing changes
    assert main(["--config", conf, "dup-decide", str(a), str(c), "different", "--by", "p2"]) == 0
    assert "replaces same by claude" in capsys.readouterr().out and groups_of(conn) == {a: a, b: a}
    for extra in ([], ["--dry-run"]):
        assert main(["--config", conf, "dup-decide", str(a), str(c), "same", "--by", "claude", *extra]) == 1
        assert "never replaces a human one" in capsys.readouterr().out
    assert conn.execute("SELECT decision, decided_by FROM dup_decisions").fetchone()[:] == ("different", "p2")
    # wrong arguments
    assert main(["--config", conf, "dup-decide", str(a), "9999", "same", "--by", "claude"]) == 1
    assert main(["--config", conf, "dup-decide", str(a), str(a), "same", "--by", "claude"]) == 1
    assert main(["--config", conf, "dup-decide", str(a), str(b), "same", "--by", "bob"]) == 2
    capsys.readouterr()
    with pytest.raises(SystemExit):
        main(["--config", conf, "dup-decide", str(a), str(b), "maybe", "--by", "claude"])
