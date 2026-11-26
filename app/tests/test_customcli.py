"""`python -m appart criteria …` (appart/customcli.py, docs/ARCHITECTURE-H.md §11.1.6). No network, no model: the
installation of these tests has [enrich] enabled = false."""
import json

from appart import cli, customcrit
from appart.config import load_config
from appart.db import connect
from appart.store import upsert_listing

from conftest import record
from test_household import lot_h_seed, migrated


def setup(tmp_path):
    d, db = migrated(tmp_path, lot_h_seed())
    cfg = str(tmp_path / "affut.toml")
    conn = connect(load_config(cfg).db_path)
    ids = []
    for i, floor in enumerate((0, 3, None)):
        extra = {} if floor is None else {"floor": floor}
        lid, _ = upsert_listing(conn, None, f"2026-11-2{i}T10:00:00Z", "fake", f"a{i}",
                                record(city="Exempleville", postal_code="99001", **extra))
        ids.append(lid)
    conn.commit()
    conn.close()
    return cfg, ids


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_add_list_test_remove(tmp_path, capsys):
    cfg, ids = setup(tmp_path)
    code, out, err = run(capsys, "--config", cfg, "criteria", "add", "En étage", "--phrase", "Le logement est en étage",
                         "--method", "field", "--spec", '{"path": "floor", "op": ">=", "value": 1}', "--weight", "3")
    assert code == 0, err
    doc = json.loads(out)
    assert doc["criterion"]["id"] == "x_en_etage" and doc["criterion"]["created_by"] == "cli"
    assert doc["jobs"] and doc["jobs"][0]["kind"] == "criteria-eval"

    code, out, _ = run(capsys, "--config", cfg, "criteria", "list", "--json")
    assert code == 0
    entries = {c["id"]: c for c in json.loads(out)["criteria"]}
    assert entries["x_en_etage"]["kind"] == "custom" and entries["x_en_etage"]["available"] is True
    assert entries["x_pas_de_vis_a_vis"]["custom"]["method"] == "model"
    assert entries["x_pas_de_vis_a_vis"]["available"] is False                       # [enrich] off
    assert entries["x_pas_de_vis_a_vis"]["custom"]["unavailable_reason"] == "enrich_disabled"
    assert "parking" in entries
    code, out, _ = run(capsys, "--config", cfg, "criteria", "list")
    assert "En étage" in out and "aucune école" in out and "l'enrichissement par modèle est désactivé" in out

    # test of a method without model: computed at once, nothing stored
    code, out, err = run(capsys, "--config", cfg, "criteria", "test", "x_en_etage", "--json")
    assert code == 0, err
    res = {r["key"]: r for r in json.loads(out)["results"]}
    assert json.loads(out)["calls"] == 0
    assert res["fake:a0"]["value"] == "no" and res["fake:a1"]["value"] == "yes" and res["fake:a2"]["value"] == "unknown"
    code, out, _ = run(capsys, "--config", cfg, "criteria", "test", "--phrase", "Au rez-de-chaussée", "--method",
                       "field", "--spec", '{"path": "floor", "op": "==", "value": 0}', "--listing", str(ids[0]))
    assert code == 0 and "fake:a0" in out and "oui" in out and "fake:a1" not in out
    # the model method without a model: said, nothing called
    code, _, err = run(capsys, "--config", cfg, "criteria", "test", "--phrase", "Le quartier est calme")
    assert code == 1 and "enrich désactivé" in err

    # set, disable / enable (custom and built-in), refusals
    code, out, _ = run(capsys, "--config", cfg, "criteria", "set", "x_en_etage", "--label", "Pas au rez-de-chaussée")
    assert code == 0 and json.loads(out)["jobs"] == []                              # label: same version
    code, out, _ = run(capsys, "--config", cfg, "criteria", "disable", "x_en_etage")
    assert code == 0 and json.loads(out)["state"] == "off"
    code, out, _ = run(capsys, "--config", cfg, "criteria", "enable", "parking")
    assert code == 0 and json.loads(out)["enabled"] is True
    code, _, err = run(capsys, "--config", cfg, "criteria", "disable", "cost")
    assert code == 1 and "critère de base" in err
    code, _, err = run(capsys, "--config", cfg, "criteria", "add", "École", "--phrase", "Une école proche",
                       "--method", "poi", "--spec", '{"category": "school", "max_walk_min": 10}')
    assert code == 1 and "école" in err
    code, _, err = run(capsys, "--config", cfg, "criteria", "add", "Photos", "--phrase", "Belle vue", "--photos")
    assert code == 1 and "non disponible dans cette version" in err

    # eval and status: the field criterion off, the model one unavailable; nothing called
    run(capsys, "--config", cfg, "criteria", "enable", "x_en_etage")
    code, out, _ = run(capsys, "--config", cfg, "criteria")
    assert code == 0 and "3 réponse(s) écrite(s), 0 appel(s)" in out
    code, out, _ = run(capsys, "--config", cfg, "criteria", "status", "--json")
    st = {c["id"]: c for c in json.loads(out)["criteria"]}
    assert st["x_en_etage"]["evaluated"] == 3 and st["x_en_etage"]["known"] == 2
    code, out, _ = run(capsys, "--config", cfg, "criteria", "eval", "--dry-run")
    assert code == 0 and "essai à blanc" in out

    code, out, _ = run(capsys, "--config", cfg, "criteria", "remove", "x_en_etage")
    assert code == 0 and json.loads(out)["archived"] == "x_en_etage"
    code, out, _ = run(capsys, "--config", cfg, "criteria", "list", "--json")
    assert "x_en_etage" not in {c["id"] for c in json.loads(out)["criteria"]}
    code, _, err = run(capsys, "--config", cfg, "criteria", "set", "x_en_etage", "--label", "x")
    assert code == 1 and "inconnu" in err
    assert customcrit.conf(load_config(cfg))["max_active"] == 8
