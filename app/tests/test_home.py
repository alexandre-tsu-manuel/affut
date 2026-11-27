"""Real monthly cost (energy) and effective surface: appart/features/home.py and their place in the read layer."""
import json
import re

import pytest

from appart import enrich
from appart.collect import run_source
from appart.config import load_config
from appart.features import home
from appart.features.compute import refresh_home
from appart.readlayer import get_listing, load_listings_slim

from conftest import FakeClient, FakeSource, record
from test_enrich import Caller, good_answer, good_home, no_photos

RAW = load_config().raw
E = RAW["energy"]


def L(**kw):
    base = {"source": "bienici", "surface": 80.0, "dpe": "D", "heating": None, "description": "", "raw_json": None,
            "year_built": None, "floor": None, "cellar": None, "balcony": None, "terrace": None, "bedrooms": None,
            "property_type": "flat"}
    base.update(kw)
    return base


def bienici(**search):
    return json.dumps({"search": search, "detail": None})


Y3 = [2021, 2022, 2023]


def mean(key, years):
    return sum(E["index"][key][str(y)] for y in years) / len(years)


def IDX_E(*years):
    return E["elec_kwh"] / mean("elec", years)


def IDX_G(*years):
    return E["gas_kwh"] / mean("gas", years)


def reindexed(amount, years, kind="elec6", letter="D"):
    """Expected value, written independently of home.reindex_stated: (amount - subscriptions then) x kWh factor
    + subscriptions now. kind: elec6 (not heated by one's own electricity), elec9 (electric heating), gas."""
    r9 = E["elec_sub_9kva"] / E["elec_sub_6kva"]
    then = mean("elec_sub", years) * (r9 if kind == "elec9" else 1)
    now = E["elec_sub_9kva"] if kind == "elec9" else E["elec_sub_6kva"]
    k = IDX_E(*years)
    if kind == "gas":
        w = E["shares"][letter]["heating"] + E["shares"][letter]["hot_water"]
        cg, ce = w * E["gas_pcs_per_pci"] * mean("gas", years), (1 - w) / E["elec_coef_old"] * mean("elec", years)
        k = (cg * IDX_G(*years) + ce * k) / (cg + ce)
        then, now = then + mean("gas_sub", years), now + E["gas_sub"]
    return max(0.0, amount - then) * k + now


def energy(l, home_ai=None, ai=None):
    return home.energy_cost(l, home.source_facts(l), home_ai or {}, ai, E)


# ---- energy: method order ---------------------------------------------------------------------
def test_stated_cost_of_the_ad_comes_first():
    l = L(heating="électrique individuel", raw_json=bienici(
        energyValue=210, minEnergyConsumption=1200, maxEnergyConsumption=1600, energySimulationReferenceDate="2021-01-01"))
    e = energy(l)
    used = reindexed(1400, [2021], "elec9")                     # 2021 prices -> today's, subscription apart
    assert e["method"] == "annonce" and e["annual_used"] == round(used) and e["month"] == round(round(used) / 12)
    assert (e["annual_low"], e["annual_high"]) == (round(reindexed(1200, [2021], "elec9")), round(reindexed(1600, [2021], "elec9")))
    assert e["stated"] == {"low": 1200.0, "high": 1600.0, "ref_year": 2021, "origin": "source",        # raw range kept
                           "ref_years_used": [2021], "index_factor": round(IDX_E(2021), 3), "index_total": round(used / 1400, 3)}
    assert e["annual_dpe_estimate"] > 0                                          # the DPE estimate stays as a cross-check
    assert e["assumptions"][0] == (
        "montant de l'annonce (prix 2021, abonnements compris) réindexé aux prix 2026 : consommation ×"
        + f"{IDX_E(2021):.2f}".replace(".", ",") + ", abonnements actualisés, soit ×" + f"{used / 1400:.2f}".replace(".", ","))
    assert (e["heating_collective"], e["heating_energy"], e["heating_in_charges"]) == (False, "electricite", False)


def test_stated_cost_read_in_the_text_and_from_the_ai_sheet():
    text = ("Classe énergie D. Montant estimé des dépenses annuelles d'énergie pour un usage standard : entre "
            "1 370,00 € et 1900.00 € sur les années 2021, 2022 et 2023 (abonnements compris).")
    e = energy(L(description=text, heating="gaz individuel"))
    y = [2021, 2022, 2023]                                   # mean prices of the three years
    assert e["method"] == "annonce"
    assert (e["annual_low"], e["annual_high"]) == (round(reindexed(1370, y, "gas")), round(reindexed(1900, y, "gas")))
    assert (e["stated"]["low"], e["stated"]["high"]) == (1370.0, 1900.0)           # the raw range is kept
    assert e["stated"]["origin"] == "text" and e["stated"]["ref_years"] == y
    assert "prix 2021, 2022, 2023" in e["assumptions"][0]
    e = energy(L(heating="gaz individuel"), {"energy_cost_low": 900, "energy_cost_high": 1100, "energy_cost_ref_year": 2023})
    assert e["method"] == "annonce" and e["annual_used"] == round(reindexed(1000, [2023], "gas")) and e["stated"]["origin"] == "ai"


def test_stated_amount_reindexing_rules():
    raw = lambda **k: bienici(minEnergyConsumption=1000, maxEnergyConsumption=1400, **k)
    y21 = dict(energySimulationReferenceDate="2021-01-01")
    # only the consumption part is indexed: the subscriptions of then are taken out, today's are added
    amount, k = home.reindex_stated(1200, [2021], False, False, 0.87, E)
    assert k == pytest.approx(0.2001 / 0.1557) and amount == pytest.approx((1200 - 128.52) * 0.2001 / 0.1557 + 190.32)
    amount, k = home.reindex_stated(1200, [2021], True, False, 0.87, E)            # individual gas: both contracts
    assert amount == pytest.approx((1200 - 128.52 - 249.84) * k + 190.32 + 360.79)
    assert E["gas_kwh"] / 0.053 > k > 0.2001 / 0.1557                               # between the two indices
    assert home.reindex_stated(200, [2021], True, False, 0.87, E)[0] == pytest.approx(190.32 + 360.79)   # floored at 0
    # reference years unknown and DPE not dated: mean prices 2021-2023, and said (see test_default_reference_years)
    e = energy(L(heating="électrique individuel", raw_json=raw()))
    assert e["annual_used"] == round(reindexed(1200, Y3, "elec9")) and "prix moyens 2021-2023 supposés" in e["assumptions"][0]
    # unknown energy: electricity; individual gas rises more, since gas rose more than electricity
    unknown = energy(L(raw_json=raw(**y21)))
    gas = energy(L(heating="gaz individuel", raw_json=raw(**y21)))
    assert unknown["annual_used"] == round(reindexed(1200, [2021], "elec6"))
    assert gas["annual_used"] == round(reindexed(1200, [2021], "gas")) > unknown["annual_used"] > 1200
    assert gas["stated"]["index_factor"] > unknown["stated"]["index_factor"] == round(IDX_E(2021), 3)
    # a year outside the table uses the nearest one; the current year barely moves
    assert energy(L(raw_json=raw(energySimulationReferenceDate="2015-01-01")))["annual_used"] == round(reindexed(1200, [2020]))
    assert 0.95 < energy(L(raw_json=raw(energySimulationReferenceDate="2026-01-01")))["stated"]["index_total"] < 1.1
    assert home.price_index([2021, 2023], "gas", E) == pytest.approx(E["gas_kwh"] / ((0.053 + 0.1036) / 2))
    # no table at all (older config): nothing is changed
    bare = {k: v for k, v in E.items() if k != "index"}
    l = L(heating="électrique individuel", raw_json=raw(**y21))
    e = home.energy_cost(l, home.source_facts(l), {}, None, bare)
    assert e["annual_used"] == 1200 and "non réévalué" in e["assumptions"][0]


def test_absurd_stated_amounts_are_ignored():
    l = L(raw_json=bienici(minEnergyConsumption=10370, maxEnergyConsumption=10854, energyValue=184))
    assert energy(l)["method"] == "dpe_valeur" and energy(l)["stated"] is None
    assert energy(L(raw_json=bienici(minEnergyConsumption=1390)))["method"] == "dpe_classe"      # half a range


def test_dpe_value_with_individual_electric_heating():
    l = L(heating="radiateur électrique individuel", raw_json=bienici(energyValue=200, energyPerformanceDiagnosticDate="2024-05-02"))
    e = energy(l)
    kwh = 200 * 80 / E["elec_coef_old"]                      # DPE made before 2026: 2.3
    assert e["method"] == "dpe_valeur" and e["annual_used"] == round(kwh * E["elec_kwh"] + E["elec_sub_9kva"])
    assert e["month"] == round(e["annual_used"] / 12) and e["annual_low"] < e["annual_used"] < e["annual_high"]
    assert sum(e["breakdown"].values()) == pytest.approx(e["annual_used"], abs=2)
    new = energy(L(heating="radiateur électrique individuel",
                   raw_json=bienici(energyValue=200, energyPerformanceDiagnosticDate="2026-03-01")))
    assert new["annual_used"] == round(200 * 80 / E["elec_coef_new"] * E["elec_kwh"] + E["elec_sub_9kva"])   # 1.9 since 2026
    assert new["annual_used"] > e["annual_used"]


def test_individual_gas_counts_the_gas_subscription_and_pcs():
    e = energy(L(heating="gaz individuel", raw_json=bienici(energyValue=200, energyPerformanceDiagnosticDate="2024-05-02")))
    sh = E["shares"]["D"]
    ep = 200 * 80
    gas = ep * (sh["heating"] + sh["hot_water"]) * E["gas_pcs_per_pci"] * E["gas_kwh"]
    other = ep * (1 - sh["heating"] - sh["hot_water"]) / E["elec_coef_old"] * E["elec_kwh"]
    assert e["annual_used"] == round(gas + other + E["gas_sub"] + E["elec_sub_6kva"])
    assert e["breakdown"]["subscriptions"] == round(E["gas_sub"] + E["elec_sub_6kva"])


def test_collective_heating_is_not_counted_twice():
    ind = energy(L(heating="gaz individuel", raw_json=bienici(energyValue=200)))
    col = energy(L(heating="gaz collectif", raw_json=bienici(energyValue=200)))
    assert (col["heating_collective"], col["heating_in_charges"], col["heating_energy"]) == (True, True, "gaz")
    assert col["breakdown"]["heating"] == 0 and col["breakdown"]["hot_water"] > 0        # hot water still individual
    assert col["breakdown"]["subscriptions"] == round(E["elec_sub_6kva"])              # no gas contract of one's own
    assert col["annual_used"] < ind["annual_used"] / 2
    assert any("chauffage collectif" in a for a in col["assumptions"])
    # collective hot water too: only lighting / auxiliaries and the electricity subscription remain
    both = energy(L(heating="gaz collectif", raw_json=bienici(energyValue=200)), {"hot_water_collective": True})
    assert both["breakdown"]["hot_water"] == 0 and both["annual_used"] < col["annual_used"]
    sh = E["shares"]["D"]
    assert both["annual_used"] == round(200 * 80 * (1 - sh["heating"] - sh["hot_water"]) / E["elec_coef_old"] * E["elec_kwh"]
                                        + E["elec_sub_6kva"])


def test_collective_heating_is_removed_from_a_stated_amount_too():
    raw = bienici(energyValue=200, minEnergyConsumption=1000, maxEnergyConsumption=1400,
                  energySimulationReferenceDate="2021-01-01")
    ind = energy(L(heating="gaz individuel", raw_json=raw))
    col = energy(L(heating="gaz collectif", raw_json=raw), {"hot_water_collective": False})
    assert ind["annual_used"] == round(reindexed(1200, [2021], "gas"))
    sub, keep = E["elec_sub_6kva"], 1 - E["shares"]["D"]["heating"]
    now = reindexed(1200, [2021], "elec6")                    # what is left to the tenant is electricity
    assert col["method"] == "annonce" and col["annual_used"] == round(sub + (now - sub) * keep)
    assert col["annual_low"] < col["annual_used"] < col["annual_high"] < reindexed(1400, [2021], "elec6")


def test_letter_only_uses_the_class_midpoint_and_bounds():
    e = energy(L(dpe="C", heating="électricité individuel"))
    assert e["method"] == "dpe_classe"
    assert e["annual_used"] == round(E["class_mid"]["C"] * 80 / E["elec_coef_old"] * E["elec_kwh"] + E["elec_sub_9kva"])
    lo, hi = E["class_bounds"]["C"]
    assert e["annual_low"] == round(lo * 80 / E["elec_coef_old"] * E["elec_kwh"] + E["elec_sub_9kva"])
    assert e["annual_high"] == round(hi * 80 / E["elec_coef_old"] * E["elec_kwh"] + E["elec_sub_9kva"])


def test_missing_dpe_falls_back_on_the_period_then_on_null():
    e = energy(L(dpe=None, year_built=1968, heating="électricité individuel"))
    assert e["method"] == "periode" and e["annual_used"] > 0 and "très incertain" in e["assumptions"][0]
    e = energy(L(dpe="NS"), ai={"building_period": {"value": "after_2015"}})            # "NS" is not a class
    assert e["method"] == "periode" and e["dpe"] is None
    e = energy(L(dpe=None))
    assert (e["method"], e["month"], e["annual_used"], e["annual_low"]) == (None, None, None, None)
    assert e["assumptions"] and energy(L(surface=None))["month"] is None


def test_unknown_heating_mode_is_counted_as_individual_and_said():
    e = energy(L(raw_json=bienici(energyValue=200)))
    assert (e["heating_collective"], e["heating_in_charges"], e["heating_energy"]) == (None, None, None)
    assert any("non précisé" in a for a in e["assumptions"]) and any("électricité supposée" in a for a in e["assumptions"])
    assert e["breakdown"]["heating"] > 0


def test_heating_facts_order_source_then_ai_then_text():
    f = lambda l, h=None: home.heating_facts(l, home.source_facts(l), h or {})
    assert f(L(heating="Collectif Chauffage urbain"))["energy"] == "reseau_chaleur"
    assert f(L(heating="gaz collectif"), {"heating_mode": "individuel"})["collective"] is True          # source wins
    assert f(L(), {"heating_mode": "individuel", "heating_energy": "gaz"}) == {
        "collective": False, "origin": "ai", "energy": "gaz", "hot_water_collective": None, "in_charges": False}
    t = f(L(description="Chauffage et eau chaude collectifs compris dans les charges."))
    assert (t["collective"], t["origin"], t["hot_water_collective"]) == (True, "text", True)
    cdc = L(source="cdchabitat", heating="Collectif Chaudière gaz",
            raw_json=json.dumps({"detail": {"features": ["Collectif Chaudière gaz", "Eau chaude comprise", "Cave"]}}))
    assert f(cdc)["hot_water_collective"] is True and home.source_facts(cdc)["cellar"] is True


def test_source_facts_of_each_source():
    b = home.source_facts(L(raw_json=bienici(energyValue=51, toiletQuantity=2, bathroomsQuantity=1, showerRoomsQuantity=1,
                                             hasCellar=False, hasSeparateToilet=True, balconySurfaceArea=7, hasBalcony=True)))
    assert b == {"dpe_value": 51.0, "wc_count": 2, "wc_separate": True, "bathroom_count": 2, "balcony": True, "balcony_m2": 7.0}
    j = home.source_facts(L(source="jinka", raw_json=json.dumps({"search": {
        "dpe_infos": {"years_ref": "2021, 2022, 2023", "amounts": [746, 1010], "valeur_energie": 181,
                      "dpe_infos_date_done": "06/04/2023"}, "features": {"cave": 1, "garden": 0, "bath": 1, "shower": None}}})))
    assert j == {"dpe_value": 181.0, "dpe_date": "2023-04-06", "energy_cost_low": 746.0, "energy_cost_high": 1010.0,
                 "energy_cost_ref_year": 2023, "energy_cost_ref_years": [2021, 2022, 2023], "bathroom_count": 1,
                 "cellar": True}
    assert home.source_facts(L(source="inli", raw_json=json.dumps({"detail": {"dpe_value": "164.0"}})))["dpe_value"] == 164.0
    assert home.source_facts(L(raw_json="not json")) == {} and home.source_facts(L(raw_json=None)) == {}


# ---- layout, outdoor --------------------------------------------------------------------------------
def test_layout_and_outdoor_are_facts_only():
    """Areas, presences and counts; no judgement of them (no bedroom / sofa / office verdict, no cat-safe
    outdoor space), and no effective surface."""
    h = good_home(outdoor={"kind": "jardin", "m2": 40, "ground_floor": True, "private": True})
    out = home.compute_home(L(bedrooms=2), {"home": enrich.normalize_home(h)}, RAW)
    assert set(out) == {"energy", "layout", "outdoor"}                              # no surface_eff any more
    assert out["layout"] == {"main_bedroom_m2": 12.5, "living_m2": 28.0, "kitchen_open": True, "wc_separate": True,
                             "wc_count": 2, "bathroom_count": 1, "bedroom_count": 2}
    assert home.LAYOUT_KEYS == tuple(out["layout"])
    assert out["outdoor"] == {"kind": "jardin", "m2": 40.0, "ground_floor": True, "private": True}
    # a sheet of PROMPT_VERSION 4 still holds the former judgements: they are not read
    old = dict(h, main_bedroom_fits_double_and_wardrobe=True, bedroom_cupboard=True, living_fits_4m_sofa=False,
               living_sofa_reason="trop juste", outdoor=dict(h["outdoor"], enclosed=True))
    out4 = home.compute_home(L(bedrooms=2), {"home": old, "second_room_office": {"value": "yes"},
                                             "living_room": {"value": "sizeable", "area_m2": 40.0}}, RAW)
    assert out4["layout"] == out["layout"] and out4["outdoor"] == out["outdoor"]
    # the kitchen layout of the sheet when the home part does not say
    assert home.compute_home(L(), {"home": {}, "kitchen_layout": {"value": "closed"}}, RAW)["layout"]["kitchen_open"] is False
    o = lambda l=None, **k: home.outdoor(l or L(), {"outdoor": {"kind": None, "m2": None, "ground_floor": None,  # noqa: E731
                                                              "private": None, **k}}, {})
    assert o(kind="aucun") == {"kind": None, "m2": None, "ground_floor": None, "private": None}
    assert o()["kind"] is None and o(kind="balcon")["private"] is None
    assert o(L(terrace=1))["kind"] == "terrasse" and o(L(balcony=1))["kind"] == "balcon"    # source flags as fallback


# ---- read layer ---------------------------------------------------------------------------------------
@pytest.fixture
def stored(conn, cfg, clock):
    src = FakeSource(cfg)
    src.listings = {"A": record(dpe="D", heating="gaz collectif", rent_hc=1350.0), "B": record(rent_cc=1700.0, surface=82.0)}
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    return conn, cfg


def test_read_layer_exposes_cost_and_surface_before_any_enrichment(stored):
    conn, cfg = stored
    a, b = (next(x for x in load_listings_slim(cfg.db_path) if x["source_id"] == k) for k in "AB")
    assert a["energy_cost_month"] > 0 and a["total_cost_month"] == round(1500 + a["energy_cost_month"])
    assert a["total_cost_complete"] is True and (a["rent_cc"], a["rent_hc"], a["charges"]) == (1500.0, 1350.0, 150.0)
    assert (b["energy_cost_month"], b["total_cost_month"], b["total_cost_complete"]) == (None, 1700, False)   # no DPE
    assert "surface_eff" not in a and a["surface"] == 70.0 and a["room_only"] is None
    assert set(a["layout"]) == set(home.LAYOUT_KEYS) and set(a["outdoor"]) == set(home.OUTDOOR_KEYS)
    for key in ("energy_cost_detail", "surface_eff_detail", "room_only_reason"):
        assert key not in a                                                           # detail view only
    assert "home" not in a["features"]
    full = get_listing(a["id"], cfg.db_path)
    d = full["energy_cost_detail"]
    assert set(home.ENERGY_DETAIL_KEYS) <= set(d) and d["method"] == "dpe_classe" and d["heating_collective"] is True
    assert "surface_eff_detail" not in full and get_listing(b["id"], cfg.db_path)["energy_cost_detail"]["method"] is None


def test_read_layer_tolerates_features_computed_before_this_version(stored):
    conn, cfg = stored
    for i, data in conn.execute("SELECT listing_id, data FROM features").fetchall():
        d = json.loads(data)
        d.pop("home")
        conn.execute("UPDATE features SET data=? WHERE listing_id=?", (json.dumps(d), i))
    conn.commit()
    a = next(x for x in load_listings_slim(cfg.db_path) if x["source_id"] == "A")
    assert (a["energy_cost_month"], a["total_cost_month"], a["total_cost_complete"]) == (None, 1500, False)
    assert a["layout"]["wc_count"] is None and a["outdoor"]["kind"] is None
    full = get_listing(a["id"], cfg.db_path)
    assert full["energy_cost_detail"]["method"] is None and full["energy_cost_detail"]["assumptions"] == []
    assert refresh_home(conn, cfg) == 2
    assert next(x for x in load_listings_slim(cfg.db_path) if x["source_id"] == "A")["energy_cost_month"] > 0
    # features computed by an older version: their former keys are not passed on
    for i, data in conn.execute("SELECT listing_id, data FROM features").fetchall():
        d = json.loads(data)
        d["home"].update(surface_eff=60.0, surface_eff_detail=[{"label": "x", "m2_delta": -1, "assumed": True}])
        d["home"]["layout"].update(main_bedroom_ok=True, office_room=True, living_fits_sofa=False, living_reason="x")
        d["home"]["outdoor"].update(enclosed=True, cat_safe=True)
        conn.execute("UPDATE features SET data=? WHERE listing_id=?", (json.dumps(d), i))
    conn.commit()
    full = get_listing(a["id"], cfg.db_path)
    assert not {"surface_eff", "surface_eff_detail"} & set(full)
    assert set(full["layout"]) == set(home.LAYOUT_KEYS) and set(full["outdoor"]) == set(home.OUTDOOR_KEYS)


# ---- enrich --outdated: the home part is added, the rest of the sheet is kept ----------------------------
def test_outdated_adds_the_home_part_and_keeps_the_sheet(stored):
    conn, cfg = stored
    enrich.run(conn, cfg, call=Caller(), photos=no_photos)
    old = good_answer()
    old.pop("home")
    # a version 2 sheet: its own floor fields, no basis (kept in the database, read by nothing)
    old.update(flooring={"value": "parquet", "confidence": 0.8, "evidence": ""}, parquet={"value": "yes", "confidence": 0.8, "evidence": ""})
    old["aesthetic"] = {"score": 0.33, "confidence": 0.6, "justification": "Sombre."}
    conn.execute("UPDATE enrichments SET data=?, prompt_version=2, home_version=NULL, home_at=NULL, created_at='2026-11-01T00:00:00Z'",
                 (json.dumps(old),))
    conn.commit()
    assert enrich.run(conn, cfg, call=Caller(), photos=no_photos)["selected"] == 0        # version 2 sheets stay valid
    call, ok_ids = Caller({"home": good_home(room_only=True, room_only_reason="chambre en colocation")}), []
    r = enrich.run(conn, cfg, outdated=True, workers=2, call=call, photos=no_photos, ok_ids=ok_ids)
    assert r == {"selected": 2, "ok": 2, "failed": 0, "stopped": None} and len(ok_ids) == 2
    assert call.modes == ["home", "home"] and "`home` part" in call.prompts[0]
    for e in conn.execute("SELECT * FROM enrichments"):
        data = json.loads(e["data"])
        assert (e["prompt_version"], e["home_version"], e["created_at"]) == (2, enrich.HOME_VERSION, "2026-11-01T00:00:00Z")
        assert data["aesthetic"]["score"] == 0.33 and data["home"]["wc_count"] == 2
        assert data["home"]["heating_energy"] is None and data["home"]["outdoor"]["kind"] is None     # "inconnu" -> null
    assert enrich.run(conn, cfg, outdated=True, call=Caller(), photos=no_photos)["selected"] == 0
    assert refresh_home(conn, cfg, ok_ids) == 2
    a = next(x for x in load_listings_slim(cfg.db_path) if x["source_id"] == "A")
    assert a["ai"]["aesthetic"]["score"] == 0.33 and a["room_only"] is True and a["layout"]["wc_count"] == 2
    assert "aesthetic" not in a and "surface_eff" not in a and a["ai"]["home"]["bedroom_count"] == 2
    full = get_listing(a["id"], cfg.db_path)
    assert full["room_only_reason"] == "chambre en colocation" and "surface_eff_detail" not in full


def test_outdated_failure_keeps_the_existing_sheet(stored):
    conn, cfg = stored
    enrich.run(conn, cfg, call=Caller(), photos=no_photos)
    conn.execute("UPDATE enrichments SET home_version=NULL")
    conn.commit()
    bad = {"home": good_home(wc_count="deux")}
    r = enrich.run(conn, cfg, outdated=True, call=Caller(bad), photos=no_photos)
    assert (r["ok"], r["failed"]) == (0, 2)
    assert [e["status"] for e in conn.execute("SELECT status FROM enrichments")] == ["ok", "ok"]
    assert enrich.run(conn, cfg, outdated=True, call=Caller(), photos=no_photos, limit=1)["selected"] == 1    # still to do


def test_workers_stop_cleanly_on_a_usage_limit(stored):
    conn, cfg = stored
    r = enrich.run(conn, cfg, workers=4, call=Caller(stop="usage limit reached"), photos=no_photos)
    assert r["ok"] == 0 and r["stopped"] and conn.execute("SELECT COUNT(*) FROM enrichments").fetchone()[0] == 0


def test_prompt_carries_source_facts_and_nothing_personal(cfg):
    l = L(id=1, title="T3", raw_json=bienici(toiletQuantity=2, energyValue=120), description="Bel appartement.")
    p = enrich.build_prompt(l, [], mode="home")
    assert '"wc_count": 2' in p and '"dpe_value": 120.0' in p and "aesthetic" not in p
    w = cfg.workplace
    for secret in (str(w["lat"]), str(w["lon"])):
        assert secret not in p and secret not in enrich.SYSTEM_PROMPT and secret not in enrich.HOME_SYSTEM_PROMPT
    cmd = enrich.command(cfg, cfg.base, mode="home")
    assert json.loads(cmd[cmd.index("--json-schema") + 1]) == enrich.HOME_SCHEMA
    assert cmd[cmd.index("--system-prompt") + 1] == enrich.HOME_SYSTEM_PROMPT and "untrusted" in enrich.HOME_SYSTEM_PROMPT.lower()


# ---- hot water inferred when heating is collective and the listing does not say ------------------------
SH = E["shares"]["C"]


def coll_dpe(desc="", charges=None, heating="gaz collectif", home_ai=None, surface=67.69):
    """Collective heating, DPE C 169, dated 2026 (coefficient 1.9): the reference case by default."""
    return energy(L(surface=surface, dpe="C", heating=heating, charges=charges, description=desc,
                    raw_json=bienici(energyValue=169, energyPerformanceDiagnosticDate="2026-10-13")), home_ai)


def ecs_cost(surface=67.69):
    return 169 * surface * SH["hot_water"] / E["elec_coef_new"] * E["elec_kwh"]


def test_known_hot_water_is_never_changed_by_the_inference():
    # stated individual, charges high enough to say "collective": stays individual, fully counted
    e = coll_dpe(charges=230, home_ai={"hot_water_collective": False})
    assert e["hot_water_collective"] is False and e["hot_water_inferred"] is None
    assert e["breakdown"]["hot_water"] == round(ecs_cost()) and "eau chaude individuelle (annonce)" in e["assumptions"]
    # stated collective, description with a "ballon": stays collective, removed
    e = coll_dpe("Ballon d'eau chaude neuf.", charges=60, home_ai={"hot_water_collective": True})
    assert e["hot_water_collective"] is True and e["hot_water_inferred"] is None and e["breakdown"]["hot_water"] == 0
    # individual heating: no inference at all
    e = energy(L(heating="gaz individuel", charges=300, raw_json=bienici(energyValue=169)))
    assert e["hot_water_inferred"] is None and e["breakdown"]["hot_water"] > 0


def test_hot_water_probably_collective_from_charges_or_district_heating():
    e = coll_dpe(charges=230)                                       # 3.4 EUR/m²/month, collective gas
    assert (e["hot_water_inferred"], e["hot_water_removed"], e["charges_m2"]) == ("collective", 1.0, 3.4)
    assert e["breakdown"]["hot_water"] == 0 and e["hot_water_collective"] is None       # the stated fact stays unknown
    assert ("eau chaude : non précisée ; charges de 3,4 €/m²/mois et chauffage collectif au gaz → supposée "
            "collective, part retirée (28 % des 5 usages)") in e["assumptions"]
    d = coll_dpe(heating="chauffage urbain collectif")              # district heating: collective whatever the charges
    assert d["hot_water_inferred"] == "collective" and "réseau de chaleur" in d["hot_water_basis"]
    f = coll_dpe(charges=300, heating="fioul collectif")            # fuel oil: charges do not decide
    assert f["hot_water_inferred"] == "uncertain"


def test_hot_water_probably_individual_from_the_description():
    for text in ("Eau chaude par cumulus.", "Chauffe-eau électrique récent.", "Chauffage collectif, eau chaude individuelle."):
        e = coll_dpe(text, charges=230)
        assert e["hot_water_inferred"] == "individual" and e["breakdown"]["hot_water"] == round(ecs_cost()), text
        assert "supposée individuelle, part comptée" in e["hot_water_basis"]
    # an individual METER of collective hot water is not a clue
    assert coll_dpe("Compteurs d'eau chaude individuels.", charges=230)["hot_water_inferred"] == "collective"


def test_hot_water_uncertain_counts_half_and_widens_the_range():
    e = coll_dpe(charges=120)                                        # 1.8 EUR/m²/month: below the threshold
    w = E["hot_water"]["uncertain_removed"]
    assert (e["hot_water_inferred"], e["hot_water_removed"]) == ("uncertain", w)
    assert e["breakdown"]["hot_water"] == round((1 - w) * ecs_cost())
    assert "sous 3,0 €/m²" in e["hot_water_basis"] and "fourchette élargie" in e["hot_water_basis"]
    full, none = coll_dpe(charges=120, home_ai={"hot_water_collective": False}), coll_dpe(charges=230)
    assert e["annual_high"] == full["annual_high"] and e["annual_low"] == none["annual_low"]     # spans both cases
    assert none["annual_used"] < e["annual_used"] < full["annual_used"]
    assert coll_dpe()["hot_water_basis"].startswith("charges inconnues")


def test_hot_water_inference_on_a_stated_amount():
    raw = lambda: bienici(minEnergyConsumption=1030, maxEnergyConsumption=1440, energyValue=169,
                          energySimulationReferenceDate="2023-01-01")
    sub = E["elec_sub_6kva"]
    for charges, w in ((230, 1.0), (100, E["hot_water"]["uncertain_removed"])):
        e = energy(L(surface=67.69, dpe="C", heating="gaz collectif", charges=charges, raw_json=raw()))
        now = reindexed(1235, [2023], "elec6", "C")
        assert e["annual_used"] == round(sub + (now - sub) * (1 - SH["heating"] - SH["hot_water"] * w))
    lo_all = sub + (reindexed(1030, [2023]) - sub) * (1 - SH["heating"] - SH["hot_water"])
    hi_none = sub + (reindexed(1440, [2023]) - sub) * (1 - SH["heating"])
    assert (e["annual_low"], e["annual_high"]) == (round(lo_all), round(hi_none))


# ---- reference years of a stated amount that does not give them --------------------------------------
def test_default_reference_years_follow_the_dpe_date():
    raw = lambda **k: bienici(minEnergyConsumption=1000, maxEnergyConsumption=1400, **k)
    new = energy(L(heating="électrique individuel", raw_json=raw(energyPerformanceDiagnosticDate="2026-10-13")))
    old = energy(L(heating="électrique individuel", raw_json=raw(energyPerformanceDiagnosticDate="2023-05-02")))
    undated = energy(L(heating="électrique individuel", raw_json=raw()))
    assert new["stated"]["ref_years_used"] == Y3 and new["annual_used"] == round(reindexed(1200, Y3, "elec9"))
    assert "DPE du 2026-10-13 établi après juin 2024" in new["assumptions"][0]
    assert old["stated"]["ref_years_used"] == [2021] and old["annual_used"] == round(reindexed(1200, [2021], "elec9"))
    assert "2021 supposée, DPE du 2023-05-02 établi avant juillet 2024" in old["assumptions"][0]
    assert undated["stated"]["ref_years_used"] == Y3 and "DPE non daté" in undated["assumptions"][0]
    for e in (new, old, undated):                                       # the raw statement is kept as it was
        assert (e["stated"]["low"], e["stated"]["high"], e["stated"]["ref_year"]) == (1000.0, 1400.0, None)
    # a known year is never replaced, whatever the DPE date
    known = energy(L(heating="électrique individuel", raw_json=raw(energyPerformanceDiagnosticDate="2026-10-13",
                                                                   energySimulationReferenceDate="2021-01-01")))
    assert known["stated"]["ref_years_used"] == [2021]
    # an older config with only default_year keeps working
    idx = {k: v for k, v in E["index"].items() if k not in ("dpe_prices_switch", "years_old_dpe", "years_new_dpe",
                                                            "years_no_dpe_date")}
    l = L(heating="électrique individuel", raw_json=raw(energyPerformanceDiagnosticDate="2026-10-13"))
    e = home.energy_cost(l, home.source_facts(l), {}, None, {**E, "index": idx})
    assert e["annual_used"] == round(reindexed(1200, [2021], "elec9")) and "2021 supposée" in e["assumptions"][0]


# ---- consistency guard between a stated amount and the DPE -----------------------------------------
def test_discrepancy_between_stated_and_dpe_is_flagged_not_hidden():
    def run(lo, hi):
        return energy(L(heating="électrique individuel", raw_json=bienici(
            energyValue=200, minEnergyConsumption=lo, maxEnergyConsumption=hi, energySimulationReferenceDate="2023-01-01",
            energyPerformanceDiagnosticDate="2024-05-02")))
    ok = run(1300, 1700)
    assert ok["method"] == "annonce" and ok["discrepancy"] <= E["discrepancy_ratio"]
    assert ok["stated_month"] == ok["month"] and ok["dpe_month"] == round(ok["annual_dpe_estimate"] / 12)
    assert not any("écart" in a for a in ok["assumptions"])
    far = run(300, 400)
    assert far["method"] == "annonce" and far["discrepancy"] > E["discrepancy_ratio"]       # method kept
    note = next(a for a in far["assumptions"] if a.startswith("écart à vérifier"))
    assert f"{far['stated_month']} €/mois contre {far['dpe_month']} €/mois" in note and "annonce retenu" in note
    dpe_only = energy(L(heating="électrique individuel", raw_json=bienici(energyValue=200)))
    assert (dpe_only["stated_month"], dpe_only["dpe_month"], dpe_only["discrepancy"]) == (None, None, None)


def test_no_effective_surface_section_any_more(cfg):
    """[surface_eff] left defaults.toml, and config.py derives no `needed_bedrooms` from a criterion."""
    from appart import household
    from appart.config import household_sections
    assert "surface_eff" not in household_sections(household.load()) and "surface_eff" not in cfg.raw
    assert not hasattr(home, "surface_eff")


# ---- the assumptions in English (`assumptions_en`, one for one with `assumptions`) ----------------------
STATED = bienici(energyValue=200, minEnergyConsumption=1000, maxEnergyConsumption=1400, energySimulationReferenceDate="2021-01-01")
STATED_NO_YEAR = bienici(energyValue=200, minEnergyConsumption=500, maxEnergyConsumption=4000)      # years deduced, big gap


def assumption_cases():
    return [
        energy(L(heating="électrique individuel", raw_json=STATED)),
        energy(L(heating="gaz individuel", raw_json=STATED)),
        energy(L(heating="gaz collectif", raw_json=STATED), {"hot_water_collective": False}),
        energy(L(heating="électrique individuel", raw_json=STATED_NO_YEAR)),
        energy(L(dpe="C", heating="électricité individuel")),
        energy(L(dpe=None, year_built=1968, heating="électricité individuel")),
        energy(L(raw_json=bienici(energyValue=200))),
        energy(L(dpe=None)),
        energy(L(surface=None)),
        coll_dpe(charges=230), coll_dpe(charges=60), coll_dpe(), coll_dpe(heating="fioul collectif", charges=300),
        coll_dpe("Ballon d'eau chaude neuf."), coll_dpe(heating="chauffage urbain collectif"),
        coll_dpe(home_ai={"hot_water_collective": True}),
    ]


def test_every_assumption_has_an_english_twin_and_the_french_is_unchanged():
    cases = assumption_cases()
    assert all(e["assumptions"] and len(e["assumptions"]) == len(e["assumptions_en"]) for e in cases)
    assert all(a and b and a != b for e in cases for a, b in zip(e["assumptions"], e["assumptions_en"]))
    assert not any(re.search("[àâéèêëîôûùç]", b) for e in cases for b in e["assumptions_en"] if "“" not in b)
    assert "assumptions_en" in home.ENERGY_DETAIL_KEYS
    # the French sentences, as the tests always asserted them
    e = coll_dpe(charges=230)
    assert ("eau chaude : non précisée ; charges de 3,4 €/m²/mois et chauffage collectif au gaz → supposée "
            "collective, part retirée (28 % des 5 usages)") in e["assumptions"]
    assert ("hot water: not stated; charges of 3.4 €/m²/month and communal gas heating → assumed communal, "
            "share removed (28% of the 5 uses)") in e["assumptions_en"]


def test_first_assumption_in_english():
    e = energy(L(heating="électrique individuel", raw_json=STATED))
    assert e["assumptions_en"][0].startswith("listing amount (prices 2021, subscriptions included) re-indexed to 2026 prices: ")
    assert e["assumptions_en"][-1] == "excluding appliances and cooking (not covered by the DPE, the same for every home)"
    e = energy(L(dpe="C", heating="électricité individuel"))
    assert e["assumptions_en"][0].startswith("estimated from DPE class C (class midpoint ")
    assert "electricity subscription 9 kVA included" in e["assumptions_en"]
    e = energy(L(dpe=None, year_built=1968, heating="électricité individuel"))
    assert e["assumptions_en"][0].endswith("very uncertain") and e["assumptions"][0].endswith("très incertain")
    e = energy(L(dpe=None))
    assert e["assumptions_en"][-1] == "no stated amount, no DPE, no construction period: energy cost unknown"
    assert energy(L(surface=None))["assumptions_en"][-1] == "surface unknown: energy cost cannot be calculated"


def test_assumptions_en_reach_the_read_layer():
    from appart.readlayer import _home
    e = energy(L(dpe="C", heating="électricité individuel"))
    out = {}
    _home(out, {"energy": e})
    assert out["energy_cost_detail"]["assumptions_en"] == e["assumptions_en"]
    out = {}
    _home(out, {"energy": {"assumptions": ["x"]}})              # computed before assumptions_en existed
    assert out["energy_cost_detail"]["assumptions_en"] == []
