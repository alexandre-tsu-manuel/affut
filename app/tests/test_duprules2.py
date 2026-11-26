"""Rules of the second review of the duplicate detection (SCHEMA.md, "What the second review taught"): a gallery
contained in another one, the same surface to the cm² on two sites, references that only count inside one advertiser,
the landlord's lot id inside a distributor's reference, e-mail placeholders folded into their only flat, and every
fingerprinted photo of a gallery instead of the first six."""
import json

from appart.features import dedup
from appart.features.dedup import Params
from test_dedup import DESC, H, L, insert, set_hashes
from test_dupreview import D, KEY, cands, run

SIX = [H[n] for n in range(1, 7)]


# ---- a. photo containment ------------------------------------------------------------------------------------------------
def test_a_gallery_inside_another_one_is_the_same_flat_whatever_agency_reference_and_rent():
    a = L(1, agency_name="Agence A", reference="A-77", rent_cc=1500.0)
    b = L(2, source="seloger", agency_name="Agence B", reference="B-12", rent_cc=1650.0, surface=70.6)
    res = run([a, b], {1: SIX, 2: [H[1], H[2]]})                          # 2 of 2
    assert res.groups == {1: 1, 2: 1} and res.candidates == [] and res.evidence[2]["basis"] == "photos"
    assert res.evidence[2]["contained"] == 2
    assert cands(run([a, b], {1: SIX, 2: [H[1], H[2]]}, contain_basis=False)) == {(1, 2): ("probable", "photos:few", "same")}
    # 2 photos in common of 3 and 5: not contained, a question as before
    assert cands(run([a, b], {1: [H[1], H[2], H[3], H[4], H[5]], 2: [H[1], H[2], H[9]]})) == {(1, 2): ("probable", "photos:few", "same")}
    c = dedup.Corpus([a, b], {1: SIX + [H[7], H[8]], 2: [H[1], H[2], H[3], H[4], H[9]]})
    assert c.contained(a, b, 4) == 5 and c.contained(a, b, 3) == 0        # 80 % of the smaller gallery
    assert dedup.distinct_count([H[1], H[1] ^ 1, H[2]], 6) == 2           # the same picture twice counts once


def test_a_single_photo_needs_the_same_surface_and_room_count():
    a, b = L(1, floor=2), L(2, source="seloger", rent_cc=1520.0, reference="X-1")
    res = run([a, b], {1: SIX, 2: [H[3]]})
    assert res.groups == {1: 1, 2: 1} and res.candidates == [] and res.evidence[2]["basis"] == "contained"
    for change in ({"surface": 70.8}, {"rooms": None}):
        res = run([a, {**b, **change}], {1: SIX, 2: [H[3]]})
        assert res.groups == {1: None, 2: None} and cands(res) == {(1, 2): ("near_miss", "photo:one", "apart")}, change
    # another floor: two lots of one programme showing its picture, never one flat
    res = run([a, {**b, "floor": 3}], {1: SIX, 2: [H[3]]})
    assert res.groups == {1: None, 2: None} and res.twins[0]["why"] == "floor"
    # a flat-share room keeps its veto
    room = {**b, "title": "Chambre en colocation à Trappes", "rent_cc": 600.0}
    assert run([a, room], {1: SIX, 2: [H[3]]}).groups == {1: None, 2: None}


def test_one_photo_inside_the_galleries_of_two_lots_proves_nothing():
    """The card of an aggregator shows the programme's picture: it is in the gallery of the lot of the 2nd floor and of
    the lot of the 3rd; the card says no floor."""
    rows = [L(1, floor=2, rent_cc=1500.0), L(2, floor=3, rent_cc=1510.0), L(3, source="jinka", rent_cc=1500.0)]
    res = run(rows, {1: SIX, 2: SIX, 3: [H[1]]})
    assert res.groups == {1: None, 2: None, 3: None}
    assert {k: v[:2] for k, v in cands(res).items()} == {(1, 3): ("near_miss", "photo:one"), (2, 3): ("near_miss", "photo:one")}
    # with one lot only it is that lot
    assert run([rows[0], rows[2]], {1: SIX, 3: [H[1]]}).groups == {1: 1, 3: 1}


# ---- b. exact facts ---------------------------------------------------------------------------------------------------------
def test_the_same_surface_to_the_cm2_on_two_sites_is_sure():
    a = L(1, floor=3, surface=81.42, rent_cc=1557.0, agency_name="Agence A", reference="A-1")
    b = L(2, source="seloger", surface=81.42, rent_cc=1557.0, agency_name="Agence B", reference="B-2", photos=[])
    res = run([a, b], {1: SIX})
    assert res.groups == {1: 1, 2: 1} and res.candidates == [] and res.evidence[2]["basis"] == "facts"     # floor unknown on one side
    assert run([a, {**b, "rent_cc": 1558.0}], {1: SIX}).groups == {1: 1, 2: 1}       # a distributor adds a euro
    both = {1: SIX, 2: [H[7], H[8], H[9]]}                                           # each agency took its own photos
    assert run([a, b], both).groups == {1: 1, 2: 1} and run([a, b], both).candidates == []
    for change in ({"rent_cc": 1560.0}, {"surface": 81.5}, {"rooms": 4}, {"floor": 4}, {"insee": "92025", "postal_code": "92000"}):
        assert run([a, {**b, **change}], {1: SIX}).groups == {1: None, 2: None}, change
    assert run([a, {**b, "rooms": None}], {1: SIX}).groups == {1: None, 2: None}     # room count stated on both sides
    # whole m²: 65 = 65 is weak on its own (the first rule: floors known and equal; a question class)
    whole = [{**a, "surface": 65.0}, {**b, "surface": 65.0, "floor": 3}]
    assert cands(run(whole, {1: SIX})) == {(1, 2): ("probable", "facts:exact", "same")}
    assert run([whole[0], {**whole[1], "floor": None}], {1: SIX}).groups == {1: None, 2: None}
    # never two rows of a landlord's own site, and switched off with the rule
    twins = run([{**a, "source": "inli"}, {**b, "source": "inli", "source_id": "s9"}])
    assert twins.groups == {1: None, 2: None}
    assert run([a, b], {1: SIX}, facts_decimal=False).groups == {1: None, 2: None}


def test_exact_facts_with_a_photo_or_the_text_in_common_are_sure():
    a, b = L(1, floor=3, surface=65.0, description=DESC), L(2, source="seloger", floor=3, surface=65.0, description=DESC)
    hs = {1: SIX, 2: [H[1], H[7], H[8], H[9]]}                      # 1 photo in common of 6 and 4: nothing alone
    res = run([{**a, "description": None}, {**b, "description": None}], hs)
    assert res.groups == {1: 1, 2: 1} and res.candidates == [] and res.evidence[2]["basis"] == "facts"
    assert cands(run([{**a, "description": None}, {**b, "description": None}], hs, supported_sure=False)) == {(1, 2): ("probable", "facts:exact", "same")}
    assert run([a, b], {1: SIX, 2: [H[7], H[8]]}).candidates == []                   # the same text and the exact facts
    two = {1: [H[1], H[2], H[3]], 2: [H[1], H[2], H[8], H[9]]}                        # 2 photos of 3 and 4, no text
    nodesc = [{**a, "description": None}, {**b, "description": None}]
    assert run(nodesc, two).candidates == [] and cands(run([nodesc[0], {**nodesc[1], "floor": None}], two)) == {(1, 2): ("probable", "photos:few", "same")}


# ---- c. references -----------------------------------------------------------------------------------------------------------
def test_the_landlords_lot_id_inside_its_distributors_reference():
    """in'li publishes no reference: its id on its own site is the lot (PRV-341249), and its ads on SeLoger carry it
    inside theirs."""
    a = L(1, source="inli", source_id="PRV-341249", floor=3, surface=67.98, rent_cc=1514.0, agency_name="in'li")
    b = L(2, source="seloger", floor=3, surface=67.98, rent_cc=1530.0, agency_name="IN'LI", reference="LF-PRV 341249-COLOMB", photos=[])
    res = run([a, b], {1: SIX})
    assert res.groups == {1: 1, 2: 1} and res.evidence[2]["basis"] == "reference" and res.candidates == []
    c = L(3, source="inli", source_id="409-40004-3010", surface=66.8)
    d = L(4, source="seloger", surface=66.8, rent_cc=1700.0, reference="DF-409 40004 3010-BO", photos=[])
    assert run([c, d]).groups == {3: 3, 4: 3}
    # another lot of the same landlord: two dwellings, whatever they share
    other = {**b, "reference": "LF-PRV 341250-COLOMB", "rent_cc": 1514.0}
    res = run([a, other], {1: SIX, 2: SIX})
    assert res.groups == {1: None, 2: None} and res.twins[0]["why"] == "lot reference" and res.candidates == []
    assert run([a, b], {1: SIX}, landlord_ids=False).groups == {1: None, 2: None}
    assert dedup.embedded_ref("PRV341249", "LFPRV341249COLOMB") and not dedup.embedded_ref("PRV34124", "LFPRV341249COLOMB")
    assert not dedup.embedded_ref("12345", "X12345Y") and not dedup.embedded_ref("PRV341249", "PRV341249")


def test_two_references_only_tell_two_dwellings_apart_inside_one_advertiser():
    """The owner: "all the cases where only the agency changes (and therefore the reference): it is necessarily the same"."""
    a = L(1, floor=2, agency_name="First Address", reference="FA092029")
    b = L(2, source="seloger", floor=2, agency_name="Agence de la Vallée", reference="LA286512", rent_cc=1540.0)
    res = run([a, b], {1: SIX, 2: SIX})
    assert res.groups == {1: 1, 2: 1} and res.candidates == []                       # two agencies' own numbers: no veto, no doubt
    old = run([a, b], {1: SIX, 2: SIX}, advertiser_refs=False)
    assert old.groups == {1: None, 2: None} and old.twins[0]["why"] == "lot reference"
    # one advertiser on one site, or two numbers of one numbering (they differ by their last digits): two lots
    same_agency = [a, {**b, "source": "bienici", "agency_name": "First Address", "reference": "FA092035"}]
    assert run(same_agency, {1: SIX, 2: SIX}).twins[0]["why"] == "lot reference"
    close = [{**a, "reference": "SNI_0000_389690"}, {**b, "reference": "A810-389722"}]
    assert run(close, {1: SIX, 2: SIX}).twins[0]["why"] == "lot reference"
    # two agencies on one site with two references, same floor: no "new reference" question any more
    site = [L(1, floor=1, reference="939", agency_name="Agence Lorin"), L(2, floor=1, reference="2507", agency_name="Vielmon Immobilier")]
    assert run(site, {1: SIX, 2: SIX}).candidates == []
    assert cands(run([site[0], {**site[1], "agency_name": "Agence Lorin"}], {1: SIX, 2: SIX})) == {(1, 2): ("uncertain", "new-reference", "same")}
    # two rows of an aggregator copied from two sites are not "one site"
    agg = [L(1, source="jinka", origin="bienici", floor=1, reference="0109"), L(2, source="jinka", origin="paruvendu", floor=1, reference="0109-1555")]
    assert run(agg, {1: SIX, 2: SIX}).candidates == [] and dedup.site_of(agg[0]) == "bienici" and dedup.site_of(L(3)) == "bienici"


def test_two_lots_of_a_landlords_own_site_on_one_floor_are_no_question():
    hs = {1: SIX, 2: SIX}
    cdc = [L(1, source="cdchabitat", floor=1, reference="0070-003883", rent_cc=1181.15), L(2, source="cdchabitat", floor=1, reference="0070-003867", rent_cc=1188.5)]
    res = run(cdc, hs, group_twin_lots=True)
    assert res.kinds == {1: "lots"} and res.candidates == []
    assert cands(run(cdc, hs, group_twin_lots=True, landlord_lots_sure=False)) == {(1, 2): ("near_miss", "lots:same-floor", "lots")}
    inli = [L(1, source="inli", source_id="A-1", floor=3, surface=61.18, rent_cc=1216.0), L(2, source="inli", source_id="A-2", floor=3, surface=61.54, rent_cc=1218.0)]
    assert run(inli, hs, group_twin_lots=True).candidates == []
    # the same facts under two ids of the landlord's site may be one lot listed again: still a question
    again = [inli[0], {**inli[0], "id": 2, "source_id": "A-2"}]
    assert cands(run(again, hs, group_twin_lots=True)) == {(1, 2): ("near_miss", "lots:same-floor", "lots")}


# ---- d. e-mail placeholders ----------------------------------------------------------------------------------------------------
MAIL = dict(source="seloger", photos=None, surface=82.68, rent_cc=1500.0)


def test_a_placeholder_is_folded_into_the_only_flat_it_matches():
    flat = [L(1, surface=82.68, floor=1, rent_cc=1500.0), L(2, source="leboncoin", surface=83.0, floor=1, rent_cc=1500.0)]
    ph = L(3, source_id=f"img-{KEY}", **MAIL)
    res = run(flat + [ph], {1: SIX, 2: SIX})
    assert res.groups == {1: 1, 2: 1, 3: 1} and res.candidates == [] and res.kinds == {1: "same"}
    assert res.evidence[3]["basis"] == "placeholder" and res.flats[3] == 1
    off = run(flat + [ph], {1: SIX, 2: SIX}, placeholder_facts=False)
    assert off.groups[3] is None and cands(off) == {(1, 3): ("near_miss", "placeholder:facts", "apart")}
    # the e-mail rounds the rent to the euro; 3 EUR away is another lot: a question
    assert run([{**flat[0], "rent_cc": 1500.4}, ph]).groups == {1: 1, 3: 1}
    res = run([{**flat[0], "rent_cc": 1503.0}, ph])
    assert res.groups == {1: None, 3: None} and cands(res) == {(1, 3): ("near_miss", "placeholder:facts", "apart")}


def test_a_placeholder_matching_two_flats_stays_a_question():
    """Two lots with the same facts (no photo in common, nothing ties them): the e-mail does not say which one."""
    lots = [L(1, surface=82.68, floor=1), L(2, source="leboncoin", surface=82.68, floor=4)]
    ph = L(3, source_id=f"img-{KEY}", **MAIL)
    res = run(lots + [ph], {1: SIX, 2: [H[7], H[8], H[9]]})
    assert res.groups == {1: None, 2: None, 3: None}
    assert cands(res) == {(1, 3): ("near_miss", "placeholder:facts", "apart"), (2, 3): ("near_miss", "placeholder:facts", "apart")}
    # ... also when the second flat only nearly matches (2 EUR away)
    res = run([lots[0], {**lots[1], "rent_cc": 1502.0}, ph], {1: SIX, 2: [H[7], H[8], H[9]]})
    assert res.groups[3] is None
    # the owners said it is not the first one: the other is then its only flat
    res = run(lots + [ph], {1: SIX, 2: [H[7], H[8], H[9]]}, [D(1, 1, 3, "different")])
    assert res.groups == {1: None, 2: 2, 3: 2}
    # a lot of a programme with twin lots (same photos, another floor): the e-mail cannot say which lot it announces
    prog = [L(1, surface=82.68, floor=1), L(2, surface=82.0, floor=4, rent_cc=1510.0)]
    res = run(prog + [ph], {1: SIX, 2: SIX})
    assert res.twins[0]["why"] == "floor" and res.groups[3] is None and cands(res) == {(1, 3): ("near_miss", "placeholder:facts", "apart")}
    assert run(prog + [ph], {1: SIX, 2: SIX}, placeholder_programmes=True).groups[3] == 1
    # two placeholders with the same facts and no real row: a question, as before
    two = [ph, L(4, source_id="img-82e2396e-e188-49da-8ae5-b77cc498fa10", **MAIL)]
    assert run(two).groups == {3: None, 4: None} and cands(run(two)) == {(3, 4): ("near_miss", "placeholder:facts", "apart")}
    # ... both fold into the flat when there is one
    assert run([lots[0]] + two).groups == {1: 1, 3: 1, 4: 1}


# ---- every fingerprinted photo -----------------------------------------------------------------------------------------------------
def test_the_whole_gallery_is_compared_not_the_first_six_photos(conn, cfg):
    from appart.features import gallery
    gallery.ensure_table(conn)
    urls = lambda i, n: [f"https://img.invalid/{i}/{k}.jpg" for k in range(n)]           # the addresses `set_hashes` writes
    a = insert(conn, source_id="a", rent_cc=1500.0)
    b = insert(conn, source="seloger", source_id="b", rent_cc=1650.0, surface=70.9)
    ua, ub = urls(a, 9), urls(b, 3)
    set_hashes(conn, a, SIX)                                      # the first six photos of a
    set_hashes(conn, b, [H[7], H[8], H[11]])                      # b shows the 7th and 8th photos of a, and its agency's logo
    conn.execute("UPDATE listings SET photos=? WHERE id=?", (json.dumps(ua), a))
    conn.execute("UPDATE listings SET photos=? WHERE id=?", (json.dumps(ub), b))
    rows = [(a, ua[6], H[7], 0, "photo"), (a, ua[7], H[8], 0, None), (a, ua[8], H[11], 0, "logo"), (b, ub[2], H[11], 0, "logo"),
            (a, "https://img.invalid/a/old.jpg", H[9], 0, "photo"), (b, ub[0], H[7], 0, "photo")]
    conn.executemany("INSERT INTO photo_gallery(listing_id, url, state, phash, vhash, width, height, bytes, generic, checked_at, kind) "
                     "VALUES (?,?,'ok',?,?,800,600,1000,?,'2026-11-12T00:00:00Z',?)",
                     [(i, u, format(h, "016x"), format(h, "016x"), g, k) for i, u, h, g, k in rows])
    conn.commit()
    full = dedup.load_photos(conn)
    assert [h for _, h in full[a]] == SIX + [H[7], H[8]]          # no logo, no address the listing no longer shows
    assert [h for _, h in full[b]] == [H[7], H[8]]                # the logo among its first photos is left out too
    assert [h for _, h in dedup.load_photos(conn, full=False)[b]] == [H[7], H[8], H[11]]
    res = dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    assert res.groups == {a: a, b: a} and res.evidence[b]["n_photos"] == 2 and res.candidates == []
    cfg.raw["dedup"]["full_gallery"] = False
    assert dedup.regroup(conn, cfg.raw, "2026-11-12T10:01:00Z").groups == {a: None, b: None}


def test_a_decision_taken_from_the_page_leaves_what_a_full_recompute_leaves(conn, cfg):
    """The dashboard regroups right after a decision (`dupreview.apply` with the `[dedup]` table alone, evidence kept in
    memory by its process); `collect` and `dedup` recompute everything in a new process. Same rules, same inputs: the
    queue and the groups must be the same, whatever path wrote them last (18/11/2026: the counter of the page jumped
    between 5 and 80 while a dashboard started before the new rules was still answering)."""
    from appart import dupreview
    flat = [insert(conn, source_id="a", surface=82.68, floor=1), insert(conn, source="leboncoin", source_id="b", surface=83.0, floor=1)]
    for i in flat:
        set_hashes(conn, i, SIX)
    ph = insert(conn, source="seloger", source_id=f"img-{KEY}", surface=82.68)                # folded: `placeholder:unique`
    inli = insert(conn, source="inli", source_id="PRV-341249", surface=67.98, floor=3, rent_cc=1514.0)
    copy = insert(conn, source="seloger", source_id="c", surface=67.98, floor=3, rent_cc=1515.0, reference="LF-PRV 341249-COLOMB")
    q1, q2 = insert(conn, source_id="q1", surface=95.0, rent_cc=2070.0), insert(conn, source="leboncoin", source_id="q2", surface=95.0, rent_cc=2070.0)
    web_config = {"dedup": dict(cfg.raw["dedup"], enabled=True)}                              # what web/dash/dups.py passes

    def state():
        return ([tuple(r) for r in conn.execute("SELECT a_id, b_id, class, rule, merged FROM dup_candidates ORDER BY 1, 2")],
                [tuple(r) for r in conn.execute("SELECT listing_id, group_id, flat_id, basis FROM listing_dups ORDER BY 1")])

    def full():
        dedup._EVIDENCE.update(key=None, evidence=None)                                        # a new process: nothing in memory
        dedup.regroup(conn, cfg.raw | {"dedup": web_config["dedup"]}, "2026-11-18T22:00:00Z")
        return state()

    first = full()
    assert first[0] == [(q1, q2, "near_miss", "facts", "apart")] and {r[0]: r[3] for r in first[1]}[ph] == "placeholder"
    dupreview.decide(conn, q1, q2, "different", "p2", None, "2026-11-18T22:01:00Z")
    dupreview.apply(conn, web_config, "2026-11-18T22:01:01Z")                                  # the page's path
    page = state()
    assert page[0] == [] and page[1] == first[1]
    assert full() == page                                                                      # and the full recompute agrees
    dupreview.revoke(conn, 1)
    dupreview.apply(conn, web_config, "2026-11-18T22:02:00Z")
    assert state() == first == full()
