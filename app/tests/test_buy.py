"""Rent or buy, sub-lot H2 (docs/ARCHITECTURE-H.md §11.2): what a purchase changes in the backend, and the proof
that a rental installation does not change at all."""
from __future__ import annotations

import copy

from appart import config, deal
from appart.config import Config

from test_household import buy_household, lot_h_seed  # noqa: F401  (shared builders of a household)


def buy_cfg(cfg: Config, price_max=350000, **scope) -> Config:
    """The test configuration of a purchase: scope.kind = buy and price_max (as household_sections writes them)."""
    raw = copy.deepcopy(cfg.raw)
    raw["scope"] = {k: v for k, v in raw["scope"].items() if k not in ("rent_max", "furnished", "shared")}
    raw["scope"].update(kind="buy", **({"price_max": price_max} if price_max is not None else {}), **scope)
    return Config(raw=raw, base=cfg.base)


# ---- T1: configuration ----------------------------------------------------------------------------------------------
def test_scope_of_a_purchase():
    sections = config.household_sections(buy_household())
    sc = sections["scope"]
    assert sc["kind"] == "buy" and sc["price_max"] == 470000                  # budget + margins.collect
    assert not {"rent_max", "furnished", "shared", "ppm_min"} & set(sc)
    assert sections["enrich"]["price_max"] == 450000
    assert Config(raw={"scope": sc}).deal == "buy"
    none = config.household_sections(buy_household(price_max=None))["scope"]
    assert "price_max" not in none                                               # a null price_max cuts nothing


def test_scope_of_a_rental_has_no_kind(cfg, tmp_path):
    from test_household import make_deploy
    from appart import household
    h = household.load(make_deploy(tmp_path))
    assert h.kind == "rent" and "kind" not in config.household_sections(h)["scope"]
    assert cfg.deal == "rent" and deal.kind(h) == "rent"


# ---- T2: neutral price model -----------------------------------------------------------------------------------------
T0, T1 = "2026-11-10T08:00:00Z", "2026-11-11T08:00:00Z"
SALE = {"deal": "buy", "price": 320000.0, "price_kind": "sale", "price_excl_fees": 305000.0, "fees_pct": 4.9,
        "fees_payer": "buyer", "condo_fees_year": 1800.0, "property_tax_year": 1100.0, "condo_lots": 42,
        "condo_procedure": False, "new_build": False, "surface": 64.0, "rooms": 3, "city": "Ville-Exemple",
        "postal_code": "99000", "title": "Appartement 3 pièces", "url": "https://example.org/vente/1"}
RENTAL = {"rent_cc": 1450.0, "surface": 64.0, "rooms": 3, "city": "Ville-Exemple", "postal_code": "99000",
          "title": "Appartement 3 pièces", "url": "https://example.org/location/1"}


def _run(conn, source="bienici", at=T0):
    return conn.execute("INSERT INTO runs(source, started_at, status, search_complete) VALUES (?,?, 'ok', 1)",
                        (source, at)).lastrowid


def _store(conn, sid, record, at=T0, source="bienici"):
    from appart.store import upsert_listing
    lid, state = upsert_listing(conn, _run(conn, source, at), at, source, sid, dict(record))
    conn.commit()
    return lid, state


def test_a_sale_written_then_read_keeps_its_price_and_its_history(cfg, conn):
    from appart import readlayer
    lid, _ = _store(conn, "v1", SALE)
    _, state = _store(conn, "v1", {**SALE, "price": 310000.0}, at=T1)
    assert state == "changed"
    row = dict(conn.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone())
    assert row["deal"] == "buy" and row["price"] == 310000.0 and row["condo_lots"] == 42 and row["rent_cc"] is None
    hist = [(h["field"], h["new_value"]) for h in conn.execute("SELECT field, new_value FROM listing_history "
                                                                "WHERE listing_id=? AND field='price' ORDER BY id", (lid,))]
    assert [float(v) for _, v in hist] == [320000.0, 310000.0]
    got = readlayer.load_listings(cfg.db_path, buy_cfg(cfg))
    assert [l["id"] for l in got] == [lid]
    sale = got[0]
    assert sale["price"] == 310000.0 and sale["fees_payer"] == "buyer" and sale["total_cost_month"] is None
    assert [p["price"] for p in sale["price_history"]] == [320000.0, 310000.0]
    assert sale["sale_kind"] == "standard" and sale["sale_kind_reason"] is None     # features/buyrules.py
    one = readlayer.get_listing(lid, cfg.db_path, buy_cfg(cfg))
    assert one["price"] == 310000.0 and len(one["price_history"]) == 2


def test_load_listings_returns_only_the_kind_of_the_household(cfg, conn):
    from appart import readlayer
    sale, _ = _store(conn, "v1", SALE)
    rental, _ = _store(conn, "l1", RENTAL)
    assert [l["id"] for l in readlayer.load_listings(cfg.db_path, cfg)] == [rental]
    assert [l["id"] for l in readlayer.load_listings(cfg.db_path, buy_cfg(cfg))] == [sale]
    assert [l["id"] for l in readlayer.load_listings(cfg.db_path, cfg, kind="buy")] == [sale]
    r = readlayer.load_listings(cfg.db_path, cfg)[0]
    assert not {"sale_kind", "sale_kind_reason"} & set(r)          # a rental's shape: no key of a sale


def test_a_rental_row_reads_exactly_as_before(cfg, conn):
    """The rental record of the read layer has the same keys and values whether or not the database holds sales."""
    from appart import readlayer
    _store(conn, "l1", RENTAL)
    before = readlayer.load_listings(cfg.db_path, cfg)
    _store(conn, "v1", SALE)
    after = readlayer.load_listings(cfg.db_path, cfg)
    assert after == before
    assert before[0]["price_history"] and set(before[0]["price_history"][0]) >= {"rent_cc"}


def test_never_two_kinds_in_one_duplicate_group():
    from appart.features import dedup
    photos = [f"https://img.invalid/p/{n}.jpg" for n in range(8)]
    hashes = {i: [0x0F0F0F0F0F0F0F0F ^ (n << 7) * 0x1111 for n in range(6)] for i in (1, 2, 3)}
    base = {"source_id": None, "origin": None, "origin_id": None, "postal_code": "99000", "insee": "99001",
            "surface": 64.0, "rooms": 3, "floor": 2, "rent_cc": None, "rent_hc": None, "charges": None,
            "reference": "R-1", "agency_name": "Agence Exemple", "description": None, "photos": photos,
            "lat": None, "lon": None, "geo_precision_m": None, "status": "active"}
    rent = {**base, "id": 1, "source": "bienici", "source_id": "a", "rent_cc": 1450.0}
    rent2 = {**base, "id": 3, "source": "jinka", "source_id": "c", "rent_cc": 1450.0, "origin": "bienici", "origin_id": "a"}
    sale = {**base, "id": 2, "source": "jinka", "source_id": "b", "deal": "buy", "price": 320000.0,
            "origin": "bienici", "origin_id": "a"}                     # even a pointer at the rental is no tie
    res = dedup.compute([rent, sale, rent2], hashes)
    assert res.groups[2] is None and res.groups[1] == res.groups[3] is not None
    forced = dedup.compute([rent, sale], hashes, decisions=[{"id": 1, "a": 1, "b": 2, "decision": "same",
                                                              "decided_at": T0}])
    assert forced.groups[1] is None and forced.groups[2] is None   # a decision across kinds is left out
    assert dedup._rent(sale) == 320000.0 and dedup._rent(rent) == 1450.0


def test_removals_of_one_kind_never_touch_the_other(cfg, conn):
    from appart.store import apply_removals
    sale, _ = _store(conn, "v1", SALE)
    rental, _ = _store(conn, "l1", RENTAL)
    for n in range(4):                                            # four complete rental searches without either
        run = _run(conn, at=f"2026-11-1{2 + n}T08:00:00Z")
        apply_removals(conn, run, f"2026-11-1{2 + n}T08:00:00Z", absent_after=3, kind="rent")
    conn.commit()
    status = {r["id"]: r["status"] for r in conn.execute("SELECT id, status FROM listings")}
    assert status[sale] == "active" and status[rental] != "active"


def test_scope_check_of_a_purchase(cfg):
    from appart.sources.base import scope_check
    rec = {"surface": 64.0, "rooms": 3, "postal_code": "78190", "insee": "78621"}
    b = buy_cfg(cfg, price_max=350000)
    assert scope_check(b, {**rec, "deal": "buy", "price": 320000.0})[0] is True
    assert scope_check(b, {**rec, "deal": "buy", "price": 360000.0}) == (False, "price>350000")
    assert scope_check(b, {**rec, "rent_cc": 1400.0}) == (False, "deal:rent")
    assert scope_check(cfg, {**rec, "deal": "buy", "price": 320000.0}) == (False, "deal:buy")


# ---- T3: sources of a purchase --------------------------------------------------------------------------------------
def test_collect_of_a_purchase_skips_the_rent_only_sources(cfg, monkeypatch, caplog):
    from appart import collect
    ran = []
    monkeypatch.setattr(collect, "run_source", lambda conn, c, source, client, **k: ran.append(source.name) or {"status": "ok"})
    monkeypatch.setattr(collect, "run_jobs", lambda c: None)
    b = buy_cfg(cfg)
    b.raw.setdefault("recheck", {})["enabled"] = False
    with caplog.at_level("INFO", logger="appart.collect"):
        assert collect.collect(b, only="inli") == 0                  # nothing to collect for a purchase: no failure
        b.raw.setdefault("collect", {})["sources"] = ["bienici", "inli", "cdchabitat", "jinka"]
        assert collect.collect(b) == 0
    assert ran == ["bienici", "jinka"]            # jinka, mail and captures read sales (sale_rules, not validated)
    said = [r.getMessage() for r in caplog.records if "location seulement" in r.getMessage()]
    assert {m.split(":")[0] for m in said} == {"inli", "cdchabitat"}


def test_status_and_config_check_of_a_purchase(cfg, tmp_path, monkeypatch, capsys):
    from appart import cli
    from test_household import make_deploy
    b = buy_cfg(cfg)
    b.raw.setdefault("collect", {})["sources"] = ["bienici", "inli", "cdchabitat"]
    monkeypatch.setattr(cli, "load_config", lambda *a, **k: b, raising=False)
    monkeypatch.setattr("appart.config.load_config", lambda *a, **k: b)
    from appart.db import connect
    connect(b.db_path).close()
    assert cli.main(["status"]) == 0
    assert "location seulement (non collectées pour un achat) : inli, cdchabitat" in capsys.readouterr().out
    seed = lot_h_seed()
    seed["search"] = {**seed["search"], "kind": "buy"}
    seed["budget"] = {**seed["budget"], "price_max": 400000}
    (tmp_path / "inst").mkdir()
    d = make_deploy(tmp_path / "inst", seed=seed, sources={"enabled": ["bienici", "inli"]})
    assert cli.main(["--config", str(d.config_path), "config", "check"]) == 0
    err = capsys.readouterr().err
    assert "inli : location seulement" in err and "bienici" not in err


# ---- T5: what is rental only, disabled cleanly in buy -------------------------------------------------------------------
def test_photo_gallery_looks_at_the_sales_under_the_price_ceiling(cfg, conn):
    from appart.features import gallery
    cheap, _ = _store(conn, "v1", {**SALE, "surface": 70.0})
    dear, _ = _store(conn, "v2", {**SALE, "surface": 70.0, "price": 900000.0, "url": "https://example.org/vente/2"})
    rental, _ = _store(conn, "l1", {**RENTAL, "surface": 70.0})
    h = buy_household(price_max=450000)
    assert [l["id"] for l in gallery.eligible(conn, h)] == [cheap]
    from appart import household
    rent_h = household.load()
    assert rental in [l["id"] for l in gallery.eligible(conn, rent_h)] and cheap not in [l["id"] for l in gallery.eligible(conn, rent_h)]
    assert not {"_deal", "_price", "deal", "price"} & set(gallery.eligible(conn, rent_h)[0])   # a rental row: same keys


def test_someone_who_wants_to_buy_is_a_wanted_ad_on_a_sale_only():
    from appart.features import adkind
    ad = {"title": "Cherche à acheter appartement 3 pièces", "description": "Budget 300 000 €."}
    assert adkind.resolve({**ad, "deal": "buy"})["kind"] == "wanted"
    assert adkind.resolve(ad)["kind"] == "offer"                                     # the rental rule is unchanged
    assert adkind.resolve({"title": "Appartement 3 pièces", "description": "Agence recherche acquéreur.",
                           "deal": "buy"})["kind"] == "offer"


def test_duel_reasons_and_answer_notes_stop_in_buy_captures_run(cfg, conn):
    from appart import answernotes, captures, duelreasons
    b = buy_cfg(cfg)
    b.raw.setdefault("enrich", {})["enabled"] = True
    never = lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not be called"))
    assert duelreasons.run(conn, b, dashboard=never, call=never)["stopped"] == "location seulement"
    assert answernotes.run(b, dashboard=never, call=never)["stopped"] == "location seulement"
    out = captures.run(conn, b)                  # the captures read sales now (sale_rules), flagged as not validated
    assert "stopped" not in out and out["captures"] == 0 and out["sale_unvalidated"] == ["leboncoin", "seloger", "pap"]
