"""End to end, in memory, on the demo data (scripts/make_demo_data.py): a new installation, the first owner through the
bootstrap link and the fake OIDC provider, the household, a member and a viewer invited, everyone reads the listings,
the member writes (formula, favourite, status) and the viewer cannot, then an API token sends a capture and, once
revoked, gets a 401. No network: the provider is authkit's FakeIdP, the app runs in a TestClient."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import authkit
from authkit import ORIGIN, bare, login

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
from dash import adapter, auth  # noqa: E402
from dash.app import create_app  # noqa: E402

O = {"Origin": ORIGIN}


def capture(url: str) -> dict:
    return {"v": 1, "url": url, "canonical": url, "title": "Appartement 3 pièces", "page_type": "ad",
            "captured_at": "2026-11-12T10:00:00.000Z", "site": "leboncoin", "content_hash": "0123456789abcdef",
            "json": [], "text": "Appartement 3 pièces\nLoyer 1 250 € cc", "images": [], "html": "<main></main>",
            "meta": {}}


@pytest.fixture(scope="module")
def demo_dir(tmp_path_factory) -> Path:
    """The demo data, written by scripts/make_demo_data.py in the environment of app/ (its database needs numpy,
    which the web environment does not have): uv, offline, from the lock file. The environment of app/ must be
    installed first (uv sync --frozen in app/), or its packages be in uv's cache."""
    uv = shutil.which("uv")
    if not uv:
        pytest.skip("uv absent: the demo data are written in the environment of app/")
    out = tmp_path_factory.mktemp("demo")
    root = adapter.ROOT
    r = subprocess.run([uv, "run", "--frozen", "--offline", "--quiet", "--project", str(root / "app"), "python",
                        str(root / "scripts" / "make_demo_data.py"), "--out", str(out), "--listings", "80"],
                       cwd=root, capture_output=True, text=True, timeout=300)
    if r.returncode:
        pytest.fail(f"make_demo_data.py failed in the environment of app/ (installed? uv sync --frozen in app/):\n"
                    f"{r.stderr[-3000:]}", pytrace=False)
    assert (out / "var" / "appart.db").is_file()
    return out


@pytest.fixture
def demo(demo_dir, tmp_path, monkeypatch):
    db = tmp_path / "appart.db"
    shutil.copy(demo_dir / "var" / "appart.db", db)
    monkeypatch.setenv("APPART_DB", str(db))
    monkeypatch.setenv("APPART_DASHBOARD_DB", str(tmp_path / "dashboard.db"))       # absent: a new installation
    monkeypatch.setattr(adapter, "DATA_DIR", demo_dir / "data")
    assert not (tmp_path / "dashboard.db").exists()
    return create_app()


def accept_and_login(app, secret: str, sub: str, email: str, name: str):
    c = bare(app)
    r = login(c, invite=secret, sub=sub, email=email, name=name)
    assert r.status_code == 303, r.text
    return c


def test_a_household_from_install_to_revoked_token(demo):
    app = demo
    # 1-2. new installation: no member; the bootstrap link makes the first login an owner
    url = auth.ensure_bootstrap()
    assert url and "/auth/bootstrap#t=" in url
    assert bare(app).get("/api/listings").status_code == 401                        # nobody signed in: closed
    owner = accept_and_login(app, url.split("#t=")[1], "owner-sub", "proprietaire@exemple.test", "Propriétaire")
    me = owner.get("/api/me").json()["member"]
    assert me["role"] == "owner"

    # 3. the household
    h = owner.get("/api/household").json()
    assert [m["id"] for m in h["members"]] == [me["id"]]
    assert [d["id"] for d in h["destinations"]] == ["drive", "paris"]

    # 4. a member and a viewer invited by the owner
    secrets_ = {}
    for role in ("member", "viewer"):
        r = owner.post("/api/household/invitations", json={"role": role}, headers=O)
        assert r.status_code == 201, r.text
        secrets_[role] = r.json()["url"].split("#t=")[1]
    member = accept_and_login(app, secrets_["member"], "member-sub", "membre@exemple.test", "Membre B")
    viewer = accept_and_login(app, secrets_["viewer"], "viewer-sub", "lecteur@exemple.test", "Lecteur C")
    mid = member.get("/api/me").json()["member"]["id"]
    assert member.get("/api/me").json()["member"]["role"] == "member"
    assert viewer.get("/api/me").json()["member"]["role"] == "viewer"
    roles = {m["id"]: m["role"] for m in owner.get("/api/household/members").json()["members"]}
    assert sorted(roles.values()) == ["member", "owner", "viewer"]

    # 5. everyone reads the listings of the demo database
    counts = set()
    for c in (owner, member, viewer):
        r = c.get("/api/listings")
        assert r.status_code == 200, r.text
        counts.add(r.json()["count"])
    assert len(counts) == 1 and counts.pop() > 20                                    # the demo draws 80, keeps those in scope
    first = owner.get("/api/listings").json()["listings"][0]
    key = {"source": first["source"], "source_id": first["source_id"]}
    reads = ["/", "/api/reference", "/api/settings", "/api/formula", "/api/state", "/api/status-history",
             "/api/contact", "/api/profiles", "/api/answers", "/api/duels", "/api/household", "/api/market",
             "/api/household/members", "/api/answer-notes", "/api/dups/count",
             f"/api/listing?key={first['key']}"]
    for c in (owner, member, viewer):
        for path in reads:
            r = c.get(path)
            assert r.status_code == 200, (path, r.status_code, r.text[:200])
    profiles = owner.get("/api/profiles").json()
    assert len(profiles["profiles"] if isinstance(profiles, dict) else profiles) == 3, profiles

    # 6. the member writes its formula, a favourite and a status; the viewer is refused every write
    weights = {"cost": 3, "surface": 2}
    assert member.put("/api/formula", json={"settings": {"weights": weights}}, headers=O).status_code == 200
    assert member.get(f"/api/formula?profile={mid}").json()["settings"]["weights"] == weights
    assert member.put("/api/favourite", json={**key, "on": True}, headers=O).status_code == 200
    assert member.put("/api/state", json={**key, "status": "visite"}, headers=O).status_code == 200
    states = owner.get("/api/state").json()["states"]
    assert any(s.get("status") == "visite" for s in (states.values() if isinstance(states, dict) else states))
    for method, path, body in (("PUT", "/api/formula", {"settings": {"weights": weights}}),
                               ("PUT", "/api/favourite", {**key, "on": True}),
                               ("PUT", "/api/state", {**key, "status": "visite"}),
                               ("POST", "/api/household/invitations", {"role": "member"}),
                               ("POST", "/api/me/tokens", {"label": "extension"})):
        r = viewer.request(method, path, json=body, headers=O)
        assert r.status_code == 403, (path, r.status_code, r.text)

    # 7. an API token: a capture goes in with it; revoked, the next one gets a 401
    r = member.post("/api/me/tokens", json={"label": "extension"}, headers=O)
    assert r.status_code == 201, r.text
    token, token_id = r.json()["secret"], r.json()["token"]["id"]
    ext = bare(app)
    bearer = {"Authorization": f"Bearer {token}"}
    assert ext.get("/api/capture/status", headers=bearer).json()["member"]["id"] == mid
    r = ext.post("/api/capture", json=capture("https://www.leboncoin.fr/ad/locations/1"), headers=bearer)
    assert r.status_code in (200, 201), r.text
    assert member.delete(f"/api/me/tokens/{token_id}", headers=O).status_code in (200, 204)
    r = ext.post("/api/capture", json=capture("https://www.leboncoin.fr/ad/locations/2"), headers=bearer)
    assert r.status_code == 401 and "basic" not in r.headers.get("www-authenticate", "").lower()
