"""The web server never loads a criterion's code (docs/ARCHITECTURE-K.md §12.2.9 bound 2, §12.4.2 row KP).

A criterion written on the server is a folder <criteria_dir>/<slug>/ whose evaluate.py is the installer's own code,
imported by `appart.critlocal.load_module(..., allow_code=True)` only, under the name `affut_local_<slug>`, by the
command line and the jobs. The web reads the rows of local_criteria that `critlocal.sync` wrote. Here a folder with an
evaluate.py that would leave a mark if it ever ran, its row, a listing evaluated by it: the household, the list and the
detail are served, and no module of a criterion, nor critlocal, nor critrun, is imported by web/dash.
"""
import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import authkit  # noqa: E402
from authkit import sql  # noqa: E402
from dash.app import create_app  # noqa: E402

WEB = Path(__file__).resolve().parents[1]
FORBIDDEN = ("appart.critlocal", "appart.critrun")
EVALUATE = '''"""A criterion's module: it must never run in the web server."""
import pathlib
import sys

(pathlib.Path(__file__).parent / "IMPORTED").write_text(sys.argv[0] if sys.argv else "?")


def evaluate(listing, answers, params):
    (pathlib.Path(__file__).parent / "EVALUATED").write_text("x")
    return {"value": True}
'''
CRITERION_TOML = '''schema = 1
label = "Une pièce bureau"
answer = "tri"
[[ask]]
id = "bureau_cite"
analyzer = "text"
question = "L'annonce décrit une pièce bureau."
answer = "tri"
[value]
module = "evaluate.py"
'''
DEF = {"schema": 1, "label": "Une pièce bureau", "group": "Logement", "answer": "tri", "polarity": "good",
       "mode": "weight", "weight": 6, "state": "active",
       "ask": [{"id": "bureau_cite", "analyzer": "text", "answer": "tri", "question": "L'annonce décrit une pièce bureau."}],
       "value": {"module": "evaluate.py"}}


def local_modules() -> list[str]:
    return sorted(m for m in sys.modules if m.startswith("affut_local_") or m in FORBIDDEN)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """<criteria_dir>/piece_bureau/ with its criterion.toml and evaluate.py, its row in local_criteria, one listing of
    appart.db evaluated by it (a row of criteria_evals under its version)."""
    from appart.db import connect
    from appart.store import upsert_listing
    from dash import adapter
    cdir = tmp_path / "criteria"
    (cdir / "piece_bureau").mkdir(parents=True)
    (cdir / "piece_bureau" / "criterion.toml").write_text(CRITERION_TOML, encoding="utf-8")
    (cdir / "piece_bureau" / "evaluate.py").write_text(EVALUATE, encoding="utf-8")
    monkeypatch.setenv("AFFUT_CRITERIA_DIR", str(cdir))
    authkit.ensure_owners()
    sql("INSERT INTO local_criteria(id, slug, version, state, position, def, source_hash, error, synced_at) "
        "VALUES ('x_piece_bureau', 'piece_bureau', 'v-disk-1', 'active', 0, ?, 'h', NULL, '2026-11-26T10:00:00Z')",
        (json.dumps(DEF),))
    conn = connect(adapter.main_db_path())
    lid, _ = upsert_listing(conn, None, "2026-11-25T10:00:00Z", "fake", "a1", {
        "url": "https://example.invalid/a1", "title": "Appartement 4 pièces", "rent_cc": 1500.0, "surface": 80.0,
        "rooms": 4, "city": "Exempleville", "postal_code": "99001", "lat": 48.9, "lon": 2.2, "geo_precision_m": 0.0,
        "description": "Quatre pièces dont un bureau fermé."})
    conn.execute("INSERT INTO criteria_evals(listing_id, version, input_hash, method, status, value, score, confidence, "
                 "evidence, model, computed_at) VALUES (?, 'v-disk-1', 'h', 'module', 'ok', 'yes', 1.0, 0.9, "
                 "'un bureau fermé', NULL, '2026-11-26T10:00:00Z')", (lid,))
    conn.commit()
    conn.close()
    return cdir / "piece_bureau"


def test_web_never_loads_local_code(folder, monkeypatch):
    import appart
    # whatever an earlier test of this process imported: forgotten, so that an import by the web would show
    for name in [m for m in sys.modules if m.startswith("affut_local_") or m in FORBIDDEN]:
        monkeypatch.delitem(sys.modules, name)
    for attr in ("critlocal", "critrun"):
        monkeypatch.delattr(appart, attr, raising=False)
    c = authkit.bare(create_app())
    c.cookies.set("affut_session", authkit.session_for("p1"))
    hh = c.get("/api/household")
    assert hh.status_code == 200, hh.text
    assert "x_piece_bureau" in {x["id"] for x in hh.json()["criteria"]}
    assert c.get("/api/household/criteria/custom").status_code == 200
    for v in (0, 3):
        assert c.get("/api/listings", params={"v": v} if v else None).status_code == 200
    r = c.get("/api/listing", params={"key": "fake:a1"})
    assert r.status_code == 200, r.text
    # the page cannot make the server run it either: no write, no trial of a disk criterion
    assert c.post("/api/household/criteria/custom/test", json={"id": "x_piece_bureau", "label": "x", "phrase": "x",
                  "answer": "tri", "polarity": "good", "method": "model", "spec": {}},
                  headers={"Origin": authkit.ORIGIN}).status_code == 409
    assert local_modules() == []
    assert not (folder / "IMPORTED").exists() and not (folder / "EVALUATED").exists()


def test_web_dash_imports_neither_critlocal_nor_critrun():
    """No module of web/dash names them (static), and loading the whole web app imports neither (a fresh process)."""
    bad = []
    for f in sorted((WEB / "dash").glob("*.py")):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [f"{node.module or ''}.{a.name}" for a in node.names] + [node.module or ""]
            bad += [f"{f.name}: {n}" for n in names if n.split(".")[-1] in ("critlocal", "critrun")
                    or any(n.startswith(m) for m in FORBIDDEN)]
    assert bad == []
    code = ("import sys; from dash.app import create_app; create_app(); "
            "print(sorted(m for m in sys.modules if m.startswith('affut_local_') or m in %r))" % (FORBIDDEN,))
    out = subprocess.run([sys.executable, "-c", code], cwd=WEB, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip().splitlines()[-1] == "[]"
