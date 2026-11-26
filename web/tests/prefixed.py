"""The dashboard mounted under /appart/ (prefix stripped before the app sees it, as nginx will do).

`uvicorn tests.prefixed:app` serves it (browser checks); test_login_under_the_prefix (run by test_api.py) does a
whole SSO login under /appart/ with the fake provider of authkit."""
from starlette.applications import Starlette
from starlette.routing import Mount

from dash.app import create_app

app = Starlette(routes=[Mount("/appart", app=create_app())])


def test_login_under_the_prefix(authkit):
    import authkit as kit_mod
    authkit.configure(public_url="http://localhost/appart/")
    kit_mod.ensure_owners()
    c = kit_mod.bare(app)
    assert c.get("/appart/api/me").status_code == 401
    r = c.get("/appart/a/abc234", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "../auth/login?next=a%2Fabc234"
    assert 'src="../static/auth/login.js"' in c.get("/appart/auth/login").text
    secret = kit_mod.invitation("member")
    assert c.post("/appart/auth/invite/accept", json={"token": secret}, headers={"Origin": kit_mod.ORIGIN}).status_code == 200
    start, q = kit_mod.start_login(c, prefix="/appart", next="a/abc234")
    assert q["redirect_uri"] == "http://localhost/appart/auth/callback/idp"
    assert "Path=/appart/auth/" in start.headers["set-cookie"]
    code = authkit.idp.issue(nonce=q["nonce"], sub="prefixed")
    r = c.get("/appart/auth/callback/idp", params={"code": code, "state": q["state"]}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "../../a/abc234"     # /appart/a/abc234
    session = [v for k, v in r.headers.multi_items() if k == "set-cookie" and v.startswith("affut_session=")]
    assert len(session) == 1 and "Path=/appart/" in session[0] and "HttpOnly" in session[0]
    assert c.get("/appart/api/me").json()["member"]["role"] == "member"
    assert c.put("/appart/api/state", json={"source": "bienici", "source_id": "b1", "status": "visite"},
                 headers={"Referer": "http://localhost/elsewhere/"}).status_code == 403   # a page outside the prefix
    assert c.put("/appart/api/state", json={"source": "bienici", "source_id": "b1", "status": "visite"},
                 headers={"Referer": "http://localhost/appart/"}).status_code == 200
    assert c.post("/appart/auth/logout", headers={"Origin": kit_mod.ORIGIN}).status_code == 204
    assert c.get("/appart/api/me").status_code == 401
