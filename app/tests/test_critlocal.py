"""Criteria written on the server (appart/critlocal.py, docs/ARCHITECTURE.md §8.4, §8.7, §12.3): folders
validated with the right path, fingerprints, sync to local_criteria. Everything under tmp_path."""
import json
import os
from pathlib import Path

import pytest

from appart import critlocal, customcrit, jobs

TOML = """schema = 1
label = "Une pièce bureau"
answer = "tri"
state = "active"

[params]
occupied = 1

[[ask]]
id = "office"
analyzer = "text"
question = "L'annonce décrit une pièce bureau."

[value]
module = "evaluate.py"
"""
MODULE = """from appart.critapi import Result


def evaluate(listing, answers, params):
    a = answers["office"]
    if a.known:
        return Result.yes(a.evidence) if a.value else Result.no(a.evidence)
    bedrooms = listing.fields.get("bedrooms")
    if bedrooms is None:
        return Result(None, 0.0)
    return Result.yes("bedrooms") if bedrooms > params["occupied"] else Result.no("bedrooms")
"""


def setup_dirs(cfg, tmp_path):
    """criteria_dir and var_dir apart (the test database sits in tmp_path: var_dir would hold criteria_dir)."""
    cdir = tmp_path / "criteria"
    cdir.mkdir(mode=0o755, exist_ok=True)
    cfg.raw["paths"]["criteria_dir"] = str(cdir)
    cfg.raw["paths"]["var_dir"] = str(tmp_path / "var")
    return cdir


def write(cdir, slug="piece_bureau", toml=TOML, module=MODULE, cases=None):
    f = cdir / slug
    f.mkdir(mode=0o755, exist_ok=True)
    (f / "criterion.toml").write_text(toml, encoding="utf-8")
    if module is not None:
        (f / "evaluate.py").write_text(module, encoding="utf-8")
    if cases is not None:
        (f / "cases.toml").write_text(cases, encoding="utf-8")
    for p in [f, *f.iterdir()]:
        os.chmod(p, 0o755 if p.is_dir() else 0o644)
    return f


def errors_of(cdir, slug="piece_bureau"):
    f = next(x for x in critlocal.discover(cdir) if x["slug"] == slug)
    return f["errors"]


def paths(errs):
    return [e["path"] for e in errs]


def test_a_valid_folder_is_loaded(cfg, tmp_path):
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir)
    (cdir / "_shared").mkdir()                                             # not a criterion
    (cdir / ".draft").mkdir()
    fs = critlocal.discover(cdir)
    assert [f["slug"] for f in fs] == ["piece_bureau"]
    f = fs[0]
    assert f["errors"] == [] and f["id"] == "x_piece_bureau" and len(f["version"]) == 16
    assert f["def"]["label"] == "Une pièce bureau" and f["state"] == "active"
    with pytest.raises(PermissionError):
        critlocal.load_module(f)                                           # allow_code is the caller's choice
    mod = critlocal.load_module(f, allow_code=True)
    assert mod.__name__ == "affut_local_piece_bureau" and callable(mod.evaluate)


@pytest.mark.parametrize("change, path", [
    (lambda t: 'colour = "blue"\n' + t, "piece_bureau/criterion.toml: colour"),
    (lambda t: t.replace('analyzer = "text"', 'analyzer = "smell"'), "piece_bureau/criterion.toml: ask[0].analyzer"),
    (lambda t: t.replace('analyzer = "text"\nquestion = "L\'annonce décrit une pièce bureau."',
                         'analyzer = "field"\npath = "home.office_m2"\nanswer = "number"'),
     "piece_bureau/criterion.toml: ask[0].path"),
    (lambda t: t.replace('module = "evaluate.py"', 'module = "missing.py"'),
     "piece_bureau/criterion.toml: value.module"),
    (lambda t: t.replace('module = "evaluate.py"', 'module = "../../outside.py"'),
     "piece_bureau/criterion.toml: value.module"),
    (lambda t: t.replace('answer = "tri"\nstate', 'answer = "tri"\nmode = "like"\nunit = "m2"\nstate'),
     "piece_bureau/criterion.toml: unit"),
])
def test_bad_definitions_are_refused_with_their_path(cfg, tmp_path, change, path):
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, toml=change(TOML))
    errs = errors_of(cdir)
    assert path in paths(errs), errs
    assert next(f for f in critlocal.discover(cdir))["version"] is None


@pytest.mark.parametrize("module, path", [
    ("def judge(listing, answers, params):\n    return None\n", "piece_bureau/evaluate.py"),
    ("def evaluate(listing, answers):\n    return None\n", "piece_bureau/evaluate.py"),
    ("import os\n" + MODULE, "piece_bureau/evaluate.py:1"),
    ("from subprocess import run\n" + MODULE, "piece_bureau/evaluate.py:1"),
    (MODULE + "\nDATA = open('/etc/hostname').read()\n", "piece_bureau/evaluate.py:13"),
    (MODULE + "\nX = eval('1')\n", "piece_bureau/evaluate.py:13"),
    ("def evaluate(listing, answers, params:\n", "piece_bureau/evaluate.py"),
])
def test_bad_modules_are_refused(cfg, tmp_path, module, path):
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, module=module)
    assert path in paths(errors_of(cdir))


def test_unsafe_lets_the_installer_keep_an_import(cfg, tmp_path):
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, toml=TOML + "unsafe = true\n", module="import os\n" + MODULE)
    assert errors_of(cdir) == []


def test_file_permissions_and_links(cfg, tmp_path):
    cdir = setup_dirs(cfg, tmp_path)
    f = write(cdir)
    os.chmod(f / "evaluate.py", 0o666)
    assert "piece_bureau/evaluate.py" in paths(errors_of(cdir))
    os.chmod(f / "evaluate.py", 0o644)
    os.chmod(f, 0o777)
    assert "piece_bureau/" in paths(errors_of(cdir))
    os.chmod(f, 0o755)
    outside = tmp_path / "elsewhere.py"
    outside.write_text(MODULE)
    (f / "evaluate.py").unlink()
    (f / "evaluate.py").symlink_to(outside)
    errs = errors_of(cdir)
    assert "piece_bureau/evaluate.py" in paths(errs) and "symbolic link" in " ".join(e["message"] for e in errs)
    (f / "evaluate.py").unlink()
    (f / "evaluate.py").write_text(MODULE)
    os.chmod(f / "evaluate.py", 0o644)
    assert errors_of(cdir) == []


def test_criteria_dir_under_var_dir_is_refused(cfg, tmp_path):
    cfg.raw["paths"]["var_dir"] = str(tmp_path / "var")
    cdir = tmp_path / "var" / "criteria"
    cdir.mkdir(parents=True)
    cfg.raw["paths"]["criteria_dir"] = str(cdir)
    write(cdir)
    assert "under" in critlocal.refusal(cfg)
    out = critlocal.sync(cfg)
    assert out["refused"] and out["new"] == []
    with pytest.raises(critlocal.Refused):
        critlocal.folders(cfg)
    assert critlocal.check(cfg)["refused"] and not critlocal.check(cfg)["ok"]
    # ... and under the photo folder the web server writes
    cfg.raw["paths"]["criteria_dir"] = str(Path(cfg.raw["enrich"]["photo_dir"]) / "c")
    assert critlocal.refusal(cfg)


def test_fingerprint_follows_the_computation_not_the_label(cfg, tmp_path):
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir)
    v0 = errors_of(cdir) or critlocal.discover(cdir)[0]["version"]
    write(cdir, toml=TOML.replace("Une pièce bureau", "Un bureau").replace('state = "active"',
                                                                            'state = "active"\nweight = 9'))
    assert critlocal.discover(cdir)[0]["version"] == v0
    write(cdir, toml=TOML.replace("occupied = 1", "occupied = 2"))
    v1 = critlocal.discover(cdir)[0]["version"]
    assert v1 != v0
    write(cdir, toml=TOML.replace("occupied = 1", "occupied = 2"), module=MODULE + "\n# a comment\n")
    assert critlocal.discover(cdir)[0]["version"] not in (v0, v1)
    write(cdir, toml=TOML.replace("une pièce bureau.", "une  pièce   bureau."))            # spaces only
    assert critlocal.discover(cdir)[0]["version"] == v0


def local_rows(cfg):
    conn = jobs.connect(jobs.dash_path(cfg))
    try:
        return {r["id"]: dict(r) for r in conn.execute("SELECT * FROM local_criteria")}
    finally:
        conn.close()


def test_sync_is_idempotent_and_a_removed_folder_is_no_longer_served(cfg, tmp_path):
    cdir = setup_dirs(cfg, tmp_path)
    f = write(cdir)
    write(cdir, slug="grand_sejour", module=None, toml="""label = "Grand séjour"
answer = "number"
unit = "m²"
[curve]
zero = 18
full = 30
[[ask]]
id = "sejour"
analyzer = "field"
path = "home.living_m2"
""")
    out = critlocal.sync(cfg)
    assert sorted(out["new"]) == ["x_grand_sejour", "x_piece_bureau"] and out["errors"] == {}
    assert sorted(j["criterion_id"] for j in out["jobs"]) == ["x_grand_sejour", "x_piece_bureau"]
    rows = local_rows(cfg)
    assert json.loads(rows["x_grand_sejour"]["def"])["curve"] == {"zero": 18, "full": 30}
    assert "def evaluate" not in rows["x_piece_bureau"]["def"]             # never the code
    again = critlocal.sync(cfg)
    assert again["new"] == [] and again["changed"] == [] and sorted(again["unchanged"]) == sorted(rows)
    assert again["jobs"] == [] and local_rows(cfg) == rows
    h = customcrit.household_now(cfg)
    assert {c["id"] for c in customcrit.criteria_of(h)} == {"x_grand_sejour", "x_piece_bureau"}
    # the label changes: the row changes, no new evaluation
    write(cdir, toml=TOML.replace("Une pièce bureau", "Un bureau"))
    out = critlocal.sync(cfg)
    assert out["changed"] == ["x_piece_bureau"] and out["jobs"] == []
    # the folder goes: marked removed, no longer a criterion of the household
    for p in f.iterdir():
        p.unlink()
    f.rmdir()
    out = critlocal.sync(cfg)
    assert out["removed"] == ["x_piece_bureau"]
    assert local_rows(cfg)["x_piece_bureau"]["removed_at"]
    h = customcrit.household_now(cfg)
    assert [c["id"] for c in customcrit.criteria_of(h)] == ["x_grand_sejour"]
    assert critlocal.sync(cfg)["removed"] == []


def test_sync_marks_an_invalid_folder_and_a_page_id_collision(cfg, tmp_path):
    from test_customcrit import crit, dash
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, slug="calme", toml=TOML)
    d = dash(cfg)
    customcrit.add(d, crit(), "alice")                                      # x_calme on the page
    d.close()
    write(cdir, slug="broken", toml=TOML + "colour = 1\n")
    out = critlocal.sync(cfg)
    assert "x_calme" in out["errors"] and "page" in out["errors"]["x_calme"]
    assert "colour" in out["errors"]["x_broken"]
    rows = local_rows(cfg)
    assert rows["x_broken"]["version"] is None and rows["x_broken"]["error"]
    es = {e["id"]: e for e in customcrit.entries(customcrit.household_now(cfg), None)}
    assert es["x_broken"]["available"] is False and es["x_broken"]["custom"]["unavailable_reason"] == "invalid"
    assert es["x_broken"]["custom"]["origin"] == "disk" and es["x_broken"]["custom"]["error"]


def test_check_replays_the_cases(cfg, tmp_path):
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, cases="""[[case]]
name = "two bedrooms, one occupied"
listing = { fields = { bedrooms = 2 } }
answers = { office = { known = false, reason = "unknown" } }
expect = "yes"

[[case]]
name = "the text says no office"
answers = { office = { known = true, value = false, evidence = "pas de bureau" } }
expect = "no"
""")
    out = critlocal.check(cfg, allow_code=True)
    assert out["ok"], out
    item = out["criteria"][0]
    assert item["state"] == "new" and [c["ok"] for c in item["cases"]] == [True, True]
    skipped = critlocal.check(cfg)                                          # no code loaded without allow_code
    assert skipped["criteria"][0]["cases"][0]["skipped"]
    write(cdir, cases='[[case]]\nname = "wrong"\nlisting = { fields = { bedrooms = 1 } }\nexpect = "yes"\n')
    out = critlocal.check(cfg, allow_code=True)
    assert not out["ok"] and out["criteria"][0]["errors"][0]["path"] == "piece_bureau/cases.toml: wrong"
    critlocal.sync(cfg)
    assert critlocal.check(cfg, allow_code=True)["criteria"][0]["state"] == "unchanged"


def test_takes_over_is_accepted_but_ignored_with_a_warning(cfg, tmp_path):
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, toml=TOML + '\n[takes_over]\nanswers = ["old_office"]\n')
    out = critlocal.check(cfg)
    item = out["criteria"][0]
    assert out["ok"] and item["errors"] == []
    assert item["warnings"] == [{"path": "piece_bureau/criterion.toml: takes_over.answers",
                                 "message": "deprecated and ignored: remove it"}]


def test_takes_over_of_a_retired_line_is_checked(cfg, tmp_path):
    """[takes_over] line / cut / like (read by migrate-formulas) must fit the criterion's mode and cut."""
    cdir = setup_dirs(cfg, tmp_path)
    write(cdir, toml=TOML.replace('state = "active"', 'state = "active"\ncut = true')
          + '\n[takes_over]\nline = "layout"\ncut = "office"\n')
    out = critlocal.check(cfg)
    assert out["ok"] and out["criteria"][0]["warnings"] == []
    write(cdir, toml=TOML + '\n[takes_over]\ncut = "office"\nlike = "tiles"\n')
    errs = {e["path"] for e in critlocal.check(cfg)["criteria"][0]["errors"]}
    assert errs == {"piece_bureau/criterion.toml: takes_over.cut", "piece_bureau/criterion.toml: takes_over.like"}
    write(cdir, toml=TOML + '\n[takes_over]\nline = "kitchen"\n')
    assert not critlocal.check(cfg)["ok"]                         # not a retired line: refused by the schema
