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
    assert "En étage" in out and "no school" in out and "model enrichment is disabled" in out

    # test of a method without model: computed at once, nothing stored
    code, out, err = run(capsys, "--config", cfg, "criteria", "test", "x_en_etage", "--json")
    assert code == 0, err
    res = {r["key"]: r for r in json.loads(out)["results"]}
    assert json.loads(out)["calls"] == 0
    assert res["fake:a0"]["value"] == "no" and res["fake:a1"]["value"] == "yes" and res["fake:a2"]["value"] == "unknown"
    code, out, _ = run(capsys, "--config", cfg, "criteria", "test", "--phrase", "Au rez-de-chaussée", "--method",
                       "field", "--spec", '{"path": "floor", "op": "==", "value": 0}', "--listing", str(ids[0]))
    assert code == 0 and "fake:a0" in out and "yes" in out and "fake:a1" not in out
    # the model method without a model: said, nothing called
    code, _, err = run(capsys, "--config", cfg, "criteria", "test", "--phrase", "Le quartier est calme")
    assert code == 1 and "model disabled" in err

    # set, disable / enable (custom and built-in), refusals
    code, out, _ = run(capsys, "--config", cfg, "criteria", "set", "x_en_etage", "--label", "Pas au rez-de-chaussée")
    assert code == 0 and json.loads(out)["jobs"] == []                              # label: same version
    code, out, _ = run(capsys, "--config", cfg, "criteria", "disable", "x_en_etage")
    assert code == 0 and json.loads(out)["state"] == "off"
    code, out, _ = run(capsys, "--config", cfg, "criteria", "enable", "parking")
    assert code == 0 and json.loads(out)["enabled"] is True
    code, _, err = run(capsys, "--config", cfg, "criteria", "disable", "cost")
    assert code == 1 and "core criterion" in err
    code, _, err = run(capsys, "--config", cfg, "criteria", "add", "École", "--phrase", "Une école proche",
                       "--method", "poi", "--spec", '{"category": "school", "max_walk_min": 10}')
    assert code == 1 and "école" in err
    code, _, err = run(capsys, "--config", cfg, "criteria", "add", "Photos", "--phrase", "Belle vue", "--photos")
    assert code == 1 and "non disponible dans cette version" in err

    # eval and status: the field criterion off, the model one unavailable; nothing called
    run(capsys, "--config", cfg, "criteria", "enable", "x_en_etage")
    code, out, _ = run(capsys, "--config", cfg, "criteria")
    assert code == 0 and "3 answer(s) written, 0 model call(s)" in out
    code, out, _ = run(capsys, "--config", cfg, "criteria", "status", "--json")
    st = {c["id"]: c for c in json.loads(out)["criteria"]}
    assert st["x_en_etage"]["evaluated"] == 3 and st["x_en_etage"]["known"] == 2
    code, out, _ = run(capsys, "--config", cfg, "criteria", "eval", "--dry-run")
    assert code == 0 and "dry run" in out

    code, out, _ = run(capsys, "--config", cfg, "criteria", "remove", "x_en_etage")
    assert code == 0 and json.loads(out)["archived"] == "x_en_etage"
    code, out, _ = run(capsys, "--config", cfg, "criteria", "list", "--json")
    assert "x_en_etage" not in {c["id"] for c in json.loads(out)["criteria"]}
    code, _, err = run(capsys, "--config", cfg, "criteria", "set", "x_en_etage", "--label", "x")
    assert code == 1 and "unknown" in err
    assert customcrit.conf(load_config(cfg))["max_active"] == 8


def test_disk_criteria_new_check_bench_sync_export(tmp_path, capsys):
    """The commands of the criteria written on disk (docs/ARCHITECTURE-K.md §12.2.6); criteria_dir is the default
    `criteria/` next to affut.toml."""
    from pathlib import Path
    cfg, ids = setup(tmp_path)
    examples = Path(__file__).resolve().parents[2] / "examples" / "criteria"
    code, out, err = run(capsys, "--config", cfg, "criteria", "new", "wc_separes", "--from",
                         str(examples / "wc_separes"))
    assert code == 0, err
    folder = tmp_path / "criteria" / "wc_separes"
    assert (folder / "criterion.toml").is_file() and oct(folder.stat().st_mode & 0o777) == "0o755"
    code, _, err = run(capsys, "--config", cfg, "criteria", "new", "wc_separes")
    assert code == 1 and "already exists" in err
    code, _, err = run(capsys, "--config", cfg, "criteria", "new", "Bad-Slug")
    assert code == 1 and "slug" in err
    code, out, err = run(capsys, "--config", cfg, "criteria", "new", "mon_critere")
    assert code == 0 and 'state = "off"' in (tmp_path / "criteria" / "mon_critere" / "criterion.toml").read_text()

    code, out, err = run(capsys, "--config", cfg, "criteria", "check", "wc_separes")
    assert code == 0, out + err
    assert "x_wc_separes" in out and "(new, off)" in out and "cases:" in out
    code, out, _ = run(capsys, "--config", cfg, "criteria", "check", "--json")
    assert code == 0 and {c["id"] for c in json.loads(out)["criteria"]} == {"x_wc_separes", "x_mon_critere"}
    # a broken folder: exit 1, the path of the error printed
    (folder / "criterion.toml").write_text((folder / "criterion.toml").read_text() + '\ncolour = "blue"\n')
    code, out, _ = run(capsys, "--config", cfg, "criteria", "check", "wc_separes")
    assert code == 1 and "wc_separes/criterion.toml" in out
    shutil_copy = (examples / "wc_separes" / "criterion.toml").read_text()
    (folder / "criterion.toml").write_text(shutil_copy)

    code, out, err = run(capsys, "--config", cfg, "criteria", "sync")
    assert code == 0 and "2 new" in out, err
    code, out, _ = run(capsys, "--config", cfg, "criteria", "sync")
    assert "0 new, 0 changed, 2 unchanged" in out
    code, out, _ = run(capsys, "--config", cfg, "criteria", "list")
    assert "Criteria written on disk (2)" in out and "x_wc_separes" in out and str(folder) in out
    code, out, _ = run(capsys, "--config", cfg, "criteria", "status", "--json")
    st = {c["id"]: c for c in json.loads(out)["criteria"]}
    assert st["x_wc_separes"]["origin"] == "disk" and st["x_pas_de_vis_a_vis"]["origin"] == "page"
    code, _, err = run(capsys, "--config", cfg, "criteria", "enable", "x_wc_separes")
    assert code == 1 and "criterion.toml" in err

    md = tmp_path / "bench.md"
    code, out, err = run(capsys, "--config", cfg, "criteria", "bench", "wc_separes", "--md", str(md))
    assert code == 0, err
    assert out.startswith("x_wc_separes · 3 listings · 0 call(s)") and md.read_text().startswith("### x_wc_separes")
    code, _, err = run(capsys, "--config", cfg, "criteria", "bench", "nothing_here")
    assert code == 1 and "no criterion folder" in err

    code, out, _ = run(capsys, "--config", cfg, "criteria", "export", "x_pas_de_vis_a_vis")
    assert code == 0 and 'state = "off"' in out and 'analyzer = "text"' in out
    code, _, err = run(capsys, "--config", cfg, "criteria", "export", "x_pas_de_vis_a_vis", "--slug",
                       "pas_de_vis_a_vis")
    assert code == 1 and "own id" in err
    code, out, err = run(capsys, "--config", cfg, "criteria", "export", "x_pas_de_vis_a_vis", "--slug", "vis_a_vis")
    assert code == 0, err
    code, out, err = run(capsys, "--config", cfg, "criteria", "check", "vis_a_vis")
    assert code == 0, out + err
