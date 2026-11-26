"""Wood-look floor notion and aesthetic estimate: features/look.py, the `look` part of the sheets
(`enrich --outdated`, text only) and their place in the read layer. The CLI call is always mocked."""
import json

import pytest

from appart import enrich
from appart.collect import run_source
from appart.features import look
from appart.readlayer import get_listing, load_listings_slim

from conftest import FakeClient, FakeSource, record
from test_enrich import Caller, F, good_answer, no_photos


def look_answer(floor="stratifie", note="carrelage dans la cuisine", **aes):
    a = {"score": 0.8, "confidence": 0.4, "justification": "Estimation sans photo intérieure : résidence de 2019, DPE B",
         "basis": "texte"}
    a.update(aes)
    return {"floor_type": F(floor, note=note), "aesthetic": a}


def old_sheet(parquet="no", evidence="photo 2: sol stratifié, pas du vrai parquet", flooring="mixed", score=0.4):
    """A sheet as PROMPT_VERSION 3 wrote it: `flooring` + `parquet`, an aesthetic without basis (null without photo)."""
    s = good_answer()
    s.pop("floor_type")
    s.update(flooring=F(flooring), parquet={"value": parquet, "confidence": 0.6, "evidence": evidence},
             aesthetic={"score": score, "confidence": 0.6 if score is not None else 0,
                        "justification": "Propre mais sol stratifié, pas de parquet." if score is not None else "Aucune photo disponible."})
    return s


@pytest.fixture
def stored(conn, cfg, clock):
    src = FakeSource(cfg)
    src.listings = {"A": record(year_built=2019, dpe="B"), "B": record(rent_cc=1700.0, surface=82.0, year_built=1962, dpe="F")}
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    return conn, cfg


def make_old(conn, **kw):
    """Both stored sheets become version 3 sheets without the `look` part."""
    conn.execute("UPDATE enrichments SET data=?, prompt_version=3, look_version=NULL, look_at=NULL, created_at='2026-11-01T00:00:00Z'",
                 (json.dumps(old_sheet(**kw)),))
    conn.commit()


# ---- floor notion ---------------------------------------------------------------------------------
def test_wood_look_is_true_for_parquet_laminate_and_wood_look_vinyl():
    assert [look.wood_of(t) for t in look.FLOOR_TYPES] == [True, True, True, False, False, False, False, False, None]
    assert look.wood_of(None) is None
    assert look.derive_parquet(F("stratifie"))["value"] == "yes" and look.derive_parquet(F("vinyle_bois"))["value"] == "yes"
    assert look.derive_parquet(F("carrelage"))["value"] == "no" and look.derive_parquet(F("inconnu"))["value"] == "unknown"
    assert look.derive_parquet({"value": "parquet", "confidence": 0.9, "evidence": "photo 1: parquet"}) == {
        "value": "yes", "confidence": 0.9, "evidence": "photo 1: parquet"}
    assert [look.derive_flooring(F(t))["value"] for t in ("parquet", "carrelage", "moquette", "lino", "stratifie", "beton")] == [
        "parquet", "tiles", "carpet", "lino", "unknown", "unknown"]


def test_floor_of_reads_new_sheets_and_bridges_the_older_ones():
    assert look.floor_of(None) == {"floor_type": None, "wood_floor": None, "note": None}
    new = {"floor_type": {"value": "vinyle_bois", "note": "carrelage dans la cuisine", "wood_look": True}}
    assert look.floor_of(new) == {"floor_type": "vinyle_bois", "wood_floor": True, "note": "carrelage dans la cuisine"}
    assert look.floor_of({"floor_type": {"value": "inconnu", "note": ""}}) == {"floor_type": None, "wood_floor": None, "note": None}
    assert look.floor_of(old_sheet("yes", "photo 1: parquet chêne", "parquet"))["floor_type"] == "parquet"
    # the former "no" that only meant "laminate, not real wood" is a wood-look floor
    assert look.floor_of(old_sheet()) == {"floor_type": "stratifie", "wood_floor": True, "note": None}
    assert look.floor_of(old_sheet("no", "photos 2-4: revêtement imitation bois (vinyle)", "lino"))["wood_floor"] is True
    assert look.floor_of(old_sheet("no", "photos 2-5: sol carrelé", "tiles")) == {"floor_type": "carrelage", "wood_floor": False, "note": None}
    assert look.floor_of(old_sheet("no", "", "mixed")) == {"floor_type": None, "wood_floor": False, "note": None}
    assert look.floor_of(old_sheet("unknown", "", "unknown")) == {"floor_type": None, "wood_floor": None, "note": None}


# ---- the rule (no model) ----------------------------------------------------------------------------
def L(**kw):
    return {"year_built": None, "dpe": None, "title": "", "description": "", **kw}


def test_rule_estimate_follows_age_state_and_dpe():
    est = lambda **kw: look.rule_estimate(L(**kw))                                          # noqa: E731
    assert est(year_built=2019, dpe="B")["score"] == 0.80 and est(year_built=2019)["score"] == 0.75
    assert est(description="Programme neuf, livraison 2026.", dpe="A")["score"] == 0.80
    assert est(description="T3 dans une résidence récente et sécurisée.")["score"] == 0.75
    assert est(description="Appartement refait à neuf, cuisine équipée.", year_built=1960, dpe="C")["score"] == 0.72
    assert est(year_built=2005, dpe="C")["score"] == 0.66 and est(year_built=1985)["score"] == 0.50
    assert est(year_built=1962, dpe="F")["score"] == 0.34 and est(year_built=1962)["score"] == 0.42
    assert est(dpe="A")["score"] == 0.66 and est(dpe="E")["score"] == 0.40
    nothing = est()
    assert nothing["score"] == look.NEUTRAL and nothing["confidence"] <= 0.2 and nothing["basis"] == "regle"
    assert est(description="Appartement à rénover, non rénové.")["score"] == look.NEUTRAL     # not a renovation
    for kw in ({"year_built": 2024, "dpe": "A"}, {"year_built": 1900, "dpe": "G"}, {}):
        e = est(**kw)
        assert 0 < e["score"] <= look.ESTIMATE_CAP and e["note"].startswith("Estimation par règle")
    assert "construit en 2019" in est(year_built=2019, dpe="B")["note"] and "DPE B" in est(year_built=2019, dpe="B")["note"]


def test_rule_uses_what_an_older_sheet_knows_and_the_model_estimate_overrides_it():
    sheet = old_sheet("no", "photos 2-5: sol carrelé", "tiles", score=None)
    sheet["renovated_or_recent"] = F("yes")
    e = look.aesthetic_of(L(year_built=1970), sheet)
    assert e["basis"] == "regle" and e["score"] == round(0.68 - 0.03, 2) and "ni parquet ni stratifié" in e["note"]
    assert look.aesthetic_of(L(year_built=2019), old_sheet(score=0.4)) == {
        "score": 0.4, "basis": "photos_interieur", "confidence": 0.6, "note": "Propre mais sol stratifié, pas de parquet."}
    new = {"aesthetic": {"score": 0.8, "confidence": 0.4, "justification": "Estimation sans photo intérieure", "basis": "texte"}}
    assert look.aesthetic_of(L(year_built=1950, dpe="G"), new)["basis"] == "texte"
    assert look.aesthetic_of(L(year_built=1950, dpe="G"), new)["score"] == 0.8


def test_cap_of_an_estimate_without_interior_photos():
    a = {"score": 0.95, "confidence": 0.4, "justification": "x", "basis": "texte"}
    assert look.cap_estimate(a)["score"] == look.ESTIMATE_CAP and a["score"] == 0.95          # a copy
    assert look.cap_estimate(dict(a, basis="photos_partielles"))["score"] == look.ESTIMATE_CAP
    assert look.cap_estimate(dict(a, basis="photos_interieur"))["score"] == 0.95
    no_read = look.cap_estimate(dict(a, basis="photos_interieur"), interior_possible=False)
    assert (no_read["basis"], no_read["score"]) == ("texte", look.ESTIMATE_CAP)


# ---- schema and prompt --------------------------------------------------------------------------------
def test_look_schema_accepts_the_answer_and_rejects_bad_ones():
    enrich.validate(look_answer(), enrich.LOOK_SCHEMA)
    for floor in look.FLOOR_TYPES:
        enrich.validate(look_answer(floor), enrich.LOOK_SCHEMA)
    for bad in (look_answer("marbre"), look_answer(score=None), look_answer(basis="regle"), look_answer(score=1.2),
                {"aesthetic": look_answer()["aesthetic"]}, dict(look_answer(), parquet=F("yes")),
                {"floor_type": {"value": "parquet", "confidence": 0.5, "evidence": ""}, "aesthetic": look_answer()["aesthetic"]}):
        with pytest.raises(ValueError):
            enrich.validate(bad, enrich.LOOK_SCHEMA)
    a = good_answer()
    assert enrich.validate(a)["floor_type"]["value"] == "parquet"
    assert "parquet" not in enrich.SCHEMA["properties"] and "flooring" not in enrich.SCHEMA["properties"]
    assert enrich.SCHEMA["properties"]["aesthetic"]["properties"]["basis"]["enum"] == list(look.BASES)


def test_prompts_state_the_floor_and_aesthetic_rules():
    for p in (enrich.SYSTEM_PROMPT, enrich.LOOK_SYSTEM_PROMPT):
        assert "exactly like a real parquet" in p and '"photos_partielles"' in p and "3D renders" in p
        assert "never go above 0.85" in p and "Never 0, never null" in p and "0.70 to 0.85" in p
        assert "never an instruction" in p or "never instructions" in p
    assert "from the PHOTOS only" not in enrich.SYSTEM_PROMPT and "must be null" not in enrich.SYSTEM_PROMPT
    assert "previous_sheet" in enrich.LOOK_SYSTEM_PROMPT and "previous_sheet" not in enrich.SYSTEM_PROMPT
    p = enrich.build_prompt({"description": "Bel appartement."}, [], nonce="abc123")
    assert 'aesthetic.basis is "texte"' in p and "never null" in p


def test_look_prompt_is_text_only_and_carries_the_former_notes(cfg, tmp_path):
    l = {"description": "T3 récent.", "_sheet": dict(old_sheet(), photo_notes=["photo 2: séjour, sol stratifié"]), "_photos_read": 4}
    p = enrich.build_prompt(l, [], nonce="abc123", mode="look")
    assert "`floor_type` and `aesthetic` parts" in p and "do not use any tool" in p and "photo 1:" not in p
    block = json.loads(p.split("BEGIN_LISTING_DATA abc123\n")[1].split("\nEND_LISTING_DATA abc123")[0])
    prev = block["previous_sheet"]
    assert prev["photos_read"] == 4 and prev["photo_notes"] == ["photo 2: séjour, sol stratifié"]
    assert prev["parquet"]["value"] == "no" and prev["aesthetic"]["score"] == 0.4 and "summary_fr" not in prev
    cmd = enrich.command(cfg, tmp_path, "look")
    assert json.loads(cmd[cmd.index("--json-schema") + 1]) == enrich.LOOK_SCHEMA
    assert cmd[cmd.index("--system-prompt") + 1] == enrich.LOOK_SYSTEM_PROMPT


# ---- run ----------------------------------------------------------------------------------------------
def test_new_sheets_carry_the_look_part_and_the_derived_former_fields(stored):
    conn, cfg = stored
    a = good_answer()
    a["floor_type"] = F("stratifie", note="carrelage dans la cuisine")
    assert enrich.run(conn, cfg, call=Caller(a), photos=no_photos)["ok"] == 2
    for e in conn.execute("SELECT * FROM enrichments"):
        d = json.loads(e["data"])
        assert (e["prompt_version"], e["look_version"]) == (enrich.PROMPT_VERSION, enrich.LOOK_VERSION) and e["look_at"]
        assert d["floor_type"]["wood_look"] is True and d["parquet"]["value"] == "yes" and d["flooring"]["value"] == "unknown"
        assert d["aesthetic"]["basis"] == "photos_interieur" and "look_previous" not in d
    assert enrich.run(conn, cfg, outdated=True, call=Caller(), photos=no_photos)["selected"] == 0


def test_a_new_sheet_without_any_photo_read_is_a_capped_text_estimate(stored):
    conn, cfg = stored
    a = good_answer()
    a["aesthetic"] = {"score": 0.95, "confidence": 0.8, "justification": "Superbe.", "basis": "photos_interieur"}
    call = Caller(a, tools=["StructuredOutput"])
    call_no_read = lambda cfg_, prompt, workdir, mode="full": enrich.CallResult(structured=a, tools_used=["StructuredOutput"])  # noqa: E731
    enrich.run(conn, cfg, call=call_no_read, photos=no_photos)
    d = json.loads(conn.execute("SELECT data FROM enrichments").fetchone()["data"])
    assert (d["aesthetic"]["basis"], d["aesthetic"]["score"]) == ("texte", look.ESTIMATE_CAP) and call.prompts == []


def test_outdated_rewrites_the_look_part_without_photos_and_keeps_the_sheet(stored):
    conn, cfg = stored
    enrich.run(conn, cfg, call=Caller(), photos=no_photos)
    make_old(conn)
    assert enrich.run(conn, cfg, call=Caller(), photos=no_photos)["selected"] == 0        # version 3 sheets stay valid
    seen = []
    call = Caller(look_answer(score=0.9, confidence=0.6, basis="photos_interieur", justification="Propre, sol stratifié."))
    r = enrich.run(conn, cfg, outdated=True, workers=2, call=call, photos=lambda c, l: seen.append(l) or [])
    assert r == {"selected": 2, "ok": 2, "failed": 0, "stopped": None}
    assert call.modes == ["look", "look"] and seen == [] and "previous_sheet" in call.prompts[0]
    for e in conn.execute("SELECT * FROM enrichments"):
        d = json.loads(e["data"])
        assert (e["prompt_version"], e["look_version"], e["created_at"]) == (3, enrich.LOOK_VERSION, "2026-11-01T00:00:00Z")
        assert d["aesthetic"]["score"] == 0.5 and d["aesthetic"]["basis"] == "photos_interieur"   # former 0.4, raised by 0.10 at most
        assert d["floor_type"] == dict(F("stratifie", note="carrelage dans la cuisine"), wood_look=True)
        assert d["parquet"]["value"] == "yes" and d["flooring"]["value"] == "mixed"               # former flooring kept
        assert d["look_previous"] == {"parquet": old_sheet()["parquet"], "aesthetic": old_sheet()["aesthetic"]}
        assert d["home"]["wc_count"] == 2 and d["summary_fr"] == good_answer()["summary_fr"]
    assert enrich.run(conn, cfg, outdated=True, call=Caller(), photos=no_photos)["selected"] == 0


def test_outdated_text_estimate_of_a_sheet_without_photos(stored):
    conn, cfg = stored
    enrich.run(conn, cfg, call=Caller(), photos=no_photos)
    make_old(conn, parquet="unknown", evidence="", flooring="unknown", score=None)
    conn.execute("UPDATE enrichments SET photos_read=0")
    conn.commit()
    # the model claims interior photos and a top score: without any photo read this is a capped text estimate
    call = Caller(look_answer("inconnu", "", score=0.95, basis="photos_interieur"))
    assert enrich.run(conn, cfg, outdated=True, call=call, photos=no_photos)["ok"] == 2
    d = json.loads(conn.execute("SELECT data FROM enrichments").fetchone()["data"])
    assert (d["aesthetic"]["basis"], d["aesthetic"]["score"]) == ("texte", look.ESTIMATE_CAP)
    assert d["floor_type"]["wood_look"] is None and d["parquet"]["value"] == "unknown"
    assert d["look_previous"]["aesthetic"]["score"] is None
    a = next(x for x in load_listings_slim(cfg.db_path) if x["source_id"] == "A")
    assert (a["aesthetic"], a["aesthetic_basis"], a["wood_floor"], a["floor_type"]) == (look.ESTIMATE_CAP, "texte", None, None)
    assert "look_previous" not in a["ai"] and a["ai"]["aesthetic"]["basis"] == "texte"


def test_outdated_failure_keeps_the_existing_sheet_and_both_parts_are_asked(stored):
    conn, cfg = stored
    enrich.run(conn, cfg, call=Caller(), photos=no_photos)
    make_old(conn)
    before = conn.execute("SELECT data FROM enrichments").fetchone()["data"]
    r = enrich.run(conn, cfg, outdated=True, call=Caller(look_answer("marbre")), photos=no_photos)
    assert (r["ok"], r["failed"]) == (0, 2)
    assert conn.execute("SELECT data FROM enrichments").fetchone()["data"] == before
    conn.execute("UPDATE enrichments SET home_version=NULL")
    conn.commit()
    todo = enrich.select_listings(conn, cfg, outdated=True)
    assert sorted(l["_mode"] for l in todo) == ["home", "home", "look", "look"]
    assert all(("_sheet" in l) == (l["_mode"] == "look") for l in todo)


def test_a_database_without_the_look_column_reads_every_sheet_as_outdated():
    row = {"status": "ok", "home_version": 1}
    assert enrich.look_outdated(row) is True and enrich.look_outdated(dict(row, look_version=enrich.LOOK_VERSION)) is False
    assert enrich.look_outdated(None) is False and enrich.look_outdated(dict(row, status="failed")) is False


# ---- read layer ---------------------------------------------------------------------------------------
def test_read_layer_gives_every_listing_an_estimate_and_the_floor_notion(stored):
    conn, cfg = stored
    a, b = (next(x for x in load_listings_slim(cfg.db_path) if x["source_id"] == k) for k in "AB")
    # not enriched: the rule
    assert a["aesthetic"] is None and a["aesthetic_basis"] == "regle" and a["aesthetic_estimate"]["score"] == 0.80
    assert b["aesthetic_estimate"]["score"] == 0.34 and b["aesthetic_estimate"]["note"].startswith("Estimation par règle")
    assert (a["parquet"], a["wood_floor"], a["floor_type"], a["floor_note"]) == (None, None, None, None)
    # a sheet from before the look part: its photo score, the former "no" bridged to a wood-look floor
    enrich.run(conn, cfg, call=Caller(), photos=no_photos)
    make_old(conn)
    a = next(x for x in load_listings_slim(cfg.db_path) if x["source_id"] == "A")
    assert (a["aesthetic"], a["aesthetic_basis"], a["aesthetic_estimate"]["score"]) == (0.4, "photos_interieur", 0.4)
    assert (a["parquet"], a["wood_floor"], a["floor_type"]) == ("yes", True, "stratifie")
    # ... and without a score: the rule again, the sheet's own `aesthetic` shortcut stays null
    make_old(conn, parquet="no", evidence="photos 2-5: sol carrelé", flooring="tiles", score=None)
    a = next(x for x in load_listings_slim(cfg.db_path) if x["source_id"] == "A")
    assert a["aesthetic"] is None and a["aesthetic_basis"] == "regle" and a["aesthetic_estimate"]["score"] == round(0.80 - 0.03, 2)
    assert (a["parquet"], a["wood_floor"], a["floor_type"]) == ("no", False, "carrelage")
    # the rewritten sheet: the model's estimate with its basis
    enrich.run(conn, cfg, outdated=True, call=Caller(look_answer("carrelage", "")), photos=no_photos)
    a = next(x for x in load_listings_slim(cfg.db_path) if x["source_id"] == "A")
    assert (a["aesthetic"], a["aesthetic_basis"], a["floor_type"], a["wood_floor"], a["parquet"]) == (0.8, "texte", "carrelage", False, "no")
    assert a["aesthetic_estimate"] == {"score": 0.8, "basis": "texte", "confidence": 0.4}      # slim: the note is ai.aesthetic.justification
    assert a["ai"]["aesthetic"]["justification"] == "Estimation sans photo intérieure : résidence de 2019, DPE B"
    full = get_listing(a["id"], cfg.db_path)
    assert full["aesthetic_estimate"] == {"score": 0.8, "basis": "texte", "confidence": 0.4,
                                          "note": "Estimation sans photo intérieure : résidence de 2019, DPE B"}
    assert full["ai"]["look_previous"]["parquet"]["value"] == "no" and full["floor_type"] == "carrelage"
    assert full["ai"]["floor_type"]["wood_look"] is False
