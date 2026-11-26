"""Rules the first review taught the duplicate detection (SCHEMA.md, "What the first review taught"): truncated texts,
the evidence `facts`, flat-share rooms, the same text for two surfaces, template texts, known programmes, houses,
the flat inside a group of lots, and the queue's archive."""
import json

from appart import dupreview, readlayer
from appart.features import dedup
from appart.features.dedup import Params
from test_dedup import DESC, OTHER, H, L, insert, set_hashes
from test_dupreview import D, cands, groups_of, run

LONG = DESC + " " + OTHER


def test_a_text_cut_by_the_site_is_compared_on_what_is_left_of_it():
    """SeLoger search results stop at about 500 characters: the cut copy is the same ad."""
    cut = LONG[:500].rsplit(" ", 1)[0] + " buand..."
    rows = [L(1, description=LONG, floor=2), L(2, source="seloger", photos=[], description=cut, floor=2)]
    res = run(rows, {1: [H[1], H[2]]})
    assert res.groups == {1: 1, 2: 1} and res.evidence[2]["basis"] == "description" and res.evidence[2]["desc_sim"] >= 0.97
    assert cands(res) == {}                               # same text, same floor, surface and rent: sure (`description+facts`)
    unknown_floor = run([rows[0], {**rows[1], "floor": None}], {1: [H[1], H[2]]})
    assert unknown_floor.groups == {1: 1, 2: 1} and cands(unknown_floor) == {(1, 2): ("probable", "description:identical", "same")}
    assert cands(run(rows, {1: [H[1], H[2]]}, supported_sure=False)) == {(1, 2): ("probable", "description:identical", "same")}
    # without the rule the two were a "similar text" near miss, left to the owners
    old = run(rows, {1: [H[1], H[2]]}, truncated_prefix=False, facts_basis=False)
    assert old.groups == {1: None, 2: None} and cands(old) == {(1, 2): ("near_miss", "text:similar", "apart")}
    # a text that merely is shorter, or a cut text that says something else, is not a copy
    assert run([rows[0], {**rows[1], "description": LONG[:500], "floor": None}], {1: [H[1], H[2]]}).groups == {1: None, 2: None}
    assert run([rows[0], {**rows[1], "description": "Studio meublé sous les toits, coin cuisine, douche, idéal étudiant, proche université et tramway, libre en septembre, charges comprises avec internet..."}], {1: [H[1], H[2]]}, facts_basis=False).groups == {1: None, 2: None}
    assert dedup.is_truncated("au pied de…") and dedup.is_truncated("au pied de... ") and not dedup.is_truncated("au pied de la gare.")


def test_same_commune_floor_surface_and_rent_is_evidence_between_two_publications():
    a = L(1, source="cdchabitat", floor=3, surface=66.0, rent_cc=1460.27)
    b = L(2, source="seloger", floor=3, surface=66.0, rent_cc=1460.27, photos=[])
    res = run([a, b], {1: [H[1], H[2]]})
    assert res.groups == {1: 1, 2: 1} and res.evidence[2]["basis"] == "facts"
    assert cands(res) == {(1, 2): ("probable", "facts:exact", "same")}
    # an aggregator rounds the rent to the euro and the surface to the m²: still the same
    assert run([a, {**b, "source": "jinka", "rent_cc": 1460.0}]).groups == {1: 1, 2: 1}
    # ... but two rents that are merely close are not one rent (listings 540 / 656: 1 249.15 and 1 250, decided different)
    close = run([{**a, "rent_cc": 1249.15}, {**b, "source": "jinka", "rent_cc": 1250.0}])
    assert close.groups == {1: None, 2: None} and cands(close) == {(1, 2): ("near_miss", "facts", "apart")}
    assert run([{**a, "surface": 66.4}, {**b, "source": "leboncoin", "surface": 66.0}]).groups == {1: 1, 2: 1}
    # anything short of it stays a question or nothing
    for change in ({"floor": None}, {"rent_cc": 1463.0}):
        res = run([a, {**b, **change}], {1: [H[1], H[2]]})
        assert res.groups == {1: None, 2: None} and cands(res) == {(1, 2): ("near_miss", "facts", "apart")}, change
    res = run([{**a, "surface": 66.1}, {**b, "surface": 66.4}], {1: [H[1], H[2]]})         # two sites with decimals: 0.3 m² is another surface
    assert res.groups == {1: None, 2: None} and cands(res) == {(1, 2): ("near_miss", "facts", "apart")}
    for change in ({"floor": 4}, {"rent_cc": 1470.0}, {"insee": "92025", "postal_code": "92000"}, {"rooms": 4}):
        res = run([a, {**b, **change}], {1: [H[1], H[2]]})
        assert res.groups == {1: None, 2: None} and res.candidates == [], change
    # never between two rows of a landlord's own site: consecutive lots of one programme have the same facts
    twins = run([a, {**a, "id": 2, "source_id": "s2"}])
    assert twins.groups == {1: None, 2: None} and twins.candidates == []
    assert run([a, b], facts_basis=False).groups == {1: None, 2: None}


def test_rooms_of_a_flat_share_never_merge():
    """Listings 110 / 112: two rooms of one flat-share, same pictures, same text, grouped as one flat."""
    hs = [H[n] for n in range(1, 6)]
    room = dict(floor=7, surface=80.0, description=DESC, agency_name="Coloc & Co", title="Chambre disponible dans une colocation à Colombes")
    rows = [L(1, reference="A1715-chambre1", rent_cc=696.66, **room), L(2, reference="A1715-chambre2", rent_cc=690.0, **room)]
    assert run(rows, {1: hs, 2: hs}, room_veto=False).groups == {1: 1, 2: 1}
    res = run(rows, {1: hs, 2: hs})
    assert res.groups == {1: None, 2: None} and res.candidates == [] and res.twins == []
    # each signal alone: the reference, the title, the AI sheet, a rent far under the commune's
    plain = dict(floor=7, surface=80.0, description=DESC)
    for mark in ({"reference": "A1715-chambre1"}, {"title": "Chambre en colocation à louer"}, {"room_only": 1}):
        assert run([L(1, rent_cc=700.0, **plain, **mark), L(2, rent_cc=690.0, **plain)], {1: hs, 2: hs}).groups == {1: None, 2: None}, mark
    others = [L(i, surface=60.0 + i, rooms=2, rent_cc=1500.0) for i in range(10, 20)]               # the commune's usual rents
    cheap = run([L(1, rent_cc=600.0, **plain), L(2, rent_cc=610.0, **plain)] + others, {1: hs, 2: hs})
    assert cheap.groups[1] is None and cheap.groups[2] is None
    # the same room published twice (one reference) is one thing; a "room" at the rent of the whole flat is the flat
    again = [L(1, reference="A1715-chambre1", rent_cc=690.0, **plain), L(2, source="jinka", reference="A1715-chambre1", rent_cc=690.0, **plain)]
    assert run(again, {1: hs, 2: hs}).groups == {1: 1, 2: 1}
    heading = [L(1, rent_cc=1400.0, **plain), L(2, source="seloger", title="Chambre en colocation à louer", rent_cc=1400.0, **plain)]
    assert run(heading, {1: hs, 2: hs}).groups == {1: 1, 2: 1}
    # a flat that merely allows flat-sharing is not a room
    assert run([L(1, title="T4 idéal colocation", **plain), L(2, source="jinka", **plain)], {1: hs, 2: hs}).groups == {1: 1, 2: 1}


def test_the_same_text_for_two_surfaces_is_two_lots():
    """Listings 199 / 982: two new semi-detached houses, one text, 95.52 and 94.22 m²."""
    rows = [L(1, description=DESC, surface=95.52, rent_cc=1800.0), L(2, source="seloger", photos=[], description=DESC, surface=94.2, rent_cc=1800.0)]
    old = run(rows, {1: [H[1], H[2]]}, desc_only_surface_m2=99.0)
    assert old.groups == {1: 1, 2: 1} and old.kinds == {1: "same"}
    res = run(rows, {1: [H[1], H[2]]})
    assert res.groups == {1: None, 2: None} and cands(res) == {(1, 2): ("near_miss", "lots:surface", "apart")}
    res = run(rows, {1: [H[1], H[2]]}, group_twin_lots=True)
    assert res.kinds == {1: "lots"} and res.flats == {1: 1, 2: 2} and cands(res) == {(1, 2): ("near_miss", "lots:surface", "lots")}
    # a site that publishes whole m² (67 for 67.5), or a rounding (71.45 / 71.5): one flat
    for sa, sb in ((67.5, 67.0), (71.45, 71.5), (109.4, 109.0)):
        assert run([{**rows[0], "surface": sa}, {**rows[1], "surface": sb}], {1: [H[1], H[2]]}).groups == {1: 1, 2: 1}, (sa, sb)
    # pictures in common are another matter: the surface tolerance of the candidates applies
    assert run([{**rows[0], "surface": 95.5}, {**rows[1], "surface": 94.2, "photos": ["x"] * 8}], {1: [H[1], H[2], H[3]], 2: [H[1], H[2], H[3]]}).groups == {1: 1, 2: 1}


def test_template_texts_naming_the_commune_prove_nothing():
    """LocService-style ads: "T4 de particulier à louer sur <ville>, disponible ... de <surface> m² proposé à <loyer> €"."""
    tpl = ("Appartement T4 de particulier à louer sur Aubervilliers. Disponible immédiatement pour cette location non meublée à Aubervilliers, "
           "proche du centre de Aubervilliers, quartier calme de Aubervilliers, visite sur Aubervilliers possible, contact direct Aubervilliers.")
    rows = [L(1, city="Aubervilliers", description=tpl, rent_cc=1450.0, floor=3), L(2, source="seloger", city="Aubervilliers", photos=[], description=tpl, rent_cc=1460.0)]
    for n, (town, insee) in enumerate((("Bobigny", "93008"), ("Pantin", "93055"), ("Drancy", "93029")), 10):      # the same template elsewhere
        rows.append(L(n, city=town, insee=insee, surface=40.0 + n, description=tpl.replace("Aubervilliers", town)))
    old = run(rows, {1: [H[1], H[2]]}, strip_city=False)
    assert old.groups[1] == old.groups[2] == 1                                                          # merged on the template
    res = run(rows, {1: [H[1], H[2]]})
    assert res.groups[1] is None and res.groups[2] is None and res.candidates == []                                   # 10 EUR apart, nothing distinctive: nothing
    # a real description that mentions its commune once keeps its value
    real = DESC + " Au centre de Trappes."
    assert run([L(1, city="Trappes", description=real), L(2, source="seloger", city="Trappes", photos=[], description=real, floor=1)],
               {1: [H[1], H[2]]}).evidence[2]["basis"] == "description"


def test_no_floor_veto_between_two_houses():
    """Listings 215 / 1110: one house, the same six pictures, "floor" 1 on one site and 0 on another."""
    six = [H[n] for n in range(1, 7)]
    rows = [L(1, property_type="house", floor=1), L(2, source="leboncoin", property_type="house", floor=0)]
    assert run(rows, {1: six, 2: six}).groups == {1: 1, 2: 1}
    assert run(rows, {1: six, 2: six}, house_floors=False).groups == {1: None, 2: None}
    assert run([{**rows[0], "property_type": "flat"}, rows[1]], {1: six, 2: six}).groups == {1: None, 2: None}


def programme(n=5):
    """n lots of one programme on one site: one advertiser, similar texts, pictures on every row, none shared."""
    rows, hashes = [], {}
    for i in range(1, n + 1):
        text = DESC + f" Lot numéro {i} avec balcon exposé {'sud' if i % 2 else 'ouest'} et vue dégagée sur le parc de la résidence."
        rows.append(L(i, agency_name="CREDIT AGRICOLE IMMOBILIER", description=text, floor=i, surface=78.0 + i % 2, rent_cc=1400.0 + 20 * i))
        hashes[i] = [H[i], H[(i % 12) + 1]] if False else [H[i]]
    for r in rows:
        r["floor"] = 2                                             # all on one floor: no veto, only look-alike texts
    return rows, hashes


def test_a_programme_decided_as_lots_twice_needs_no_more_questions():
    rows, hashes = programme()
    res = run(rows, hashes, group_twin_lots=True)
    assert all(g is None for g in res.groups.values()) and len(res.candidates) == 10                 # ten questions, all "similar text"
    assert {e["rule"] for e in res.candidates} == {"text:similar"}
    one = run(rows, hashes, [D(1, 1, 2, "lots")], group_twin_lots=True)
    assert len(one.candidates) == 9                                                                    # one decision is not a pattern
    two = run(rows, hashes, [D(1, 1, 2, "lots"), D(2, 3, 4, "lots")], group_twin_lots=True)
    assert two.candidates == [] and set(two.groups.values()) == {1} and two.kinds == {1: "lots"}
    assert len(set(two.flats.values())) == 5                                                           # five flats on one card
    assert any(ev["basis"] == "programme" for ev in two.evidence.values())
    # another advertiser, or the same one in another commune, is another matter
    other = rows + [L(8, agency_name="Autre agence", description=rows[0]["description"], floor=2, surface=78.0, rent_cc=1400.0)]
    res = run(other, {**hashes, 8: [H[9]]}, [D(1, 1, 2, "lots"), D(2, 3, 4, "lots")], group_twin_lots=True)
    assert res.groups[8] is None and any(8 in (e["a"], e["b"]) for e in res.candidates)
    # a `same` decision inside the programme still wins, and the rule can be switched off
    res = run(rows, hashes, [D(1, 1, 2, "lots"), D(2, 3, 4, "lots"), D(3, 4, 5, "same")], group_twin_lots=True)
    assert res.flats[4] == res.flats[5] and len(set(res.flats.values())) == 4
    assert len(run(rows, hashes, [D(1, 1, 2, "lots"), D(2, 3, 4, "lots")], group_twin_lots=True, programme_min_lots=0).candidates) == 8


def test_a_group_of_lots_says_which_publications_are_one_flat(conn, cfg):
    """One flat published twice (six pictures) and a twin lot on another floor: one card of kind `lots`, two flats."""
    six = [H[n] for n in range(1, 7)]
    a = insert(conn, source_id="a", floor=1, rent_cc=1500.0)
    b = insert(conn, source="jinka", source_id="b", floor=1, rent_cc=1520.0)
    c = insert(conn, source="inli", source_id="c", floor=3, rent_cc=1600.0)
    for i in (a, b, c):
        set_hashes(conn, i, six)
    cfg.raw["dedup"]["group_twin_lots"] = True
    res = dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    assert res.kinds == {a: "lots"} and res.flats == {a: a, b: a, c: c}
    assert dict(conn.execute("SELECT listing_id, flat_id FROM listing_dups").fetchall()) == {a: a, b: a, c: c}
    ls = {l["id"]: l for l in readlayer.load_listings(cfg.db_path, cfg)}
    assert ls[a]["dup"]["kind"] == "lots" and ls[a]["dup"]["n"] == 3 and ls[a]["dup"]["n_flats"] == 2
    assert (ls[a]["dup"]["flat_id"], ls[b]["dup"]["flat_id"], ls[c]["dup"]["flat_id"]) == (a, a, c)
    assert {p["id"]: p["flat_id"] for p in ls[a]["dup"]["publications"]} == {a: a, b: a, c: c}
    assert readlayer.export_slim(cfg.db_path, cfg)["count"] == 3
    # a database from before the column: added on the next pass, the read layer copes meanwhile
    conn.execute("ALTER TABLE listing_dups DROP COLUMN flat_id")
    conn.commit()
    old = {l["id"]: l for l in readlayer.load_listings(cfg.db_path, cfg)}
    assert old[a]["dup"]["flat_id"] is None and old[a]["dup"]["n_flats"] is None and old[a]["dup"]["kind"] == "lots"
    dedup.regroup(conn, cfg.raw, "2026-11-12T11:00:00Z")
    assert dict(conn.execute("SELECT listing_id, flat_id FROM listing_dups").fetchall()) == {a: a, b: a, c: c}


def test_room_only_of_the_ai_sheet_reaches_the_rule(conn, cfg):
    hs = [H[n] for n in range(1, 6)]
    a = insert(conn, source_id="a", floor=1, rent_cc=700.0)
    b = insert(conn, source="jinka", source_id="b", floor=1, rent_cc=690.0)
    for i in (a, b):
        set_hashes(conn, i, hs)
    assert dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z").groups == {a: a, b: a}
    conn.execute("INSERT INTO enrichments(listing_id, status, data, model, prompt_version, input_hash, created_at) VALUES (?, 'ok', ?, 'm', 1, 'h', '2026-11-12T10:30:00Z')",
                 (a, json.dumps({"home": {"room_only": True}})))
    conn.commit()
    assert dedup.regroup(conn, cfg.raw, "2026-11-12T11:00:00Z").groups == {a: None, b: None}       # also invalidates the kept evidence


def test_pairs_of_long_removed_listings_leave_the_queue(conn, cfg):
    a = insert(conn, source_id="a")
    b = insert(conn, source="seloger", source_id="b")                        # near miss on the facts (floors unknown)
    c = insert(conn, source_id="c", surface=90.0)
    d = insert(conn, source="seloger", source_id="d", surface=90.0)
    dedup.regroup(conn, cfg.raw, "2026-11-12T10:00:00Z")
    q = dupreview.queue(conn, 7, now="2026-11-12T12:00:00Z")
    assert q["counts"]["to_review"] == 2 and q["counts"]["archived"] == 0 and not any(p["archived"] for p in q["pending"])
    conn.execute("UPDATE listings SET status='removed', removed_at='2026-11-01T00:00:00Z' WHERE id IN (?,?)", (a, b))
    conn.execute("UPDATE listings SET status='removed', removed_at='2026-11-01T00:00:00Z' WHERE id=?", (c,))      # d still online
    conn.commit()
    q = dupreview.queue(conn, 7, now="2026-11-12T12:00:00Z")
    assert q["counts"]["to_review"] == 1 and q["counts"]["near_miss"] == 1 and q["counts"]["archived"] == 1
    assert {(p["a"]["id"], p["archived"]) for p in q["pending"]} == {(a, True), (c, False)}
    assert dupreview.queue(conn, 30, now="2026-11-12T12:00:00Z")["counts"]["archived"] == 0            # removed 11 days ago: not yet
    assert dupreview.queue(conn, None)["counts"]["archived"] == 0
    assert [x["a"]["id"] for x in dupreview.review_cases(conn, cfg.db_path)] == [c]                   # the reviewer's list too
    # still decidable
    dupreview.decide(conn, a, b, "same", "p1", None, "2026-11-12T12:01:00Z")
    dupreview.apply(conn, cfg.raw, "2026-11-12T12:01:01Z")
    assert groups_of(conn) == {a: a, b: a}
