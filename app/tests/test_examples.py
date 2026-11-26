"""The example criteria of the repository (examples/criteria/, docs/ARCHITECTURE-K.md §12.2.6): each one passes
`criteria check`, its cases.toml replayed. A broken example breaks the suite."""
import shutil
from pathlib import Path

import pytest

from appart import critlocal

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "criteria"
NAMES = ("interieur_soigne", "sol_des_pieces", "wc_separes", "grand_sejour", "chambre_principale", "piece_bureau",
         "surface_ponderee", "exterieur_clos", "confort_ete", "pas_de_vis_a_vis", "boulangerie_a_pied")


def copy_examples(cfg, tmp_path, names=NAMES):
    """The examples copied to a criteria_dir of the test, with the permissions an installer gives (644 / 755)."""
    cdir = tmp_path / "criteria"
    for n in names:
        shutil.copytree(EXAMPLES / n, cdir / n, ignore=shutil.ignore_patterns("__pycache__"))
    for p in [cdir, *cdir.rglob("*")]:
        p.chmod(0o755 if p.is_dir() else 0o644)
    cfg.raw["paths"]["criteria_dir"] = str(cdir)
    cfg.raw["paths"]["var_dir"] = str(tmp_path / "var")
    return cdir


def test_the_examples_are_the_ones_listed():
    assert sorted(p.name for p in EXAMPLES.iterdir() if p.is_dir() and not p.name.startswith(("_", "."))) \
        == sorted(NAMES)
    assert (EXAMPLES / "README.md").is_file()


@pytest.mark.parametrize("name", NAMES)
def test_each_example_passes_check(cfg, tmp_path, name):
    copy_examples(cfg, tmp_path, [name])
    out = critlocal.check(cfg, allow_code=True)
    item = out["criteria"][0]
    assert out["ok"], item["errors"]
    assert item["active"] is False                                  # every example ships inactive
    assert item["cases"] and all(c["ok"] for c in item["cases"])
    assert (EXAMPLES / name / "cases.toml").is_file()


def test_all_examples_together_fit_the_limits(cfg, tmp_path):
    copy_examples(cfg, tmp_path)
    out = critlocal.sync(cfg)
    assert out["errors"] == {} and sorted(out["new"]) == sorted(f"x_{n}" for n in NAMES)
    assert out["jobs"] == []                                        # inactive: nothing to evaluate


def test_the_consolidate_step_of_interieur_soigne_spreads_the_scores(cfg, tmp_path):
    from appart import critapi
    copy_examples(cfg, tmp_path, ["interieur_soigne"])
    f = critlocal.folders(cfg)[0]
    mod = critlocal.load_module(f, allow_code=True)
    params = critapi.frozen(f["def"]["params"])
    res = {i: critapi.Result.score(v) for i, v in enumerate((0.4, 0.5, 0.6, 0.45, 0.55), 1)}
    res[6] = critapi.unknown("rien")
    out = mod.consolidate(res, {}, params)
    assert out[1].value == 0.0 and out[3].value == 1.0 and out[6].value is None
    assert mod.consolidate(dict(list(res.items())[:3]), {}, params)[1].value == 0.4      # under min_listings
