"""Cross-site re-check (appart/recheck.py): a publication that goes missing / is removed makes the other publications of
the same flat be asked again — the collected sources by the server, the browser-fed ones through the dashboard's
to-open list. No test reaches a site: every client is a fake."""
import json
import time

import pytest

from appart import captures, recheck
from appart.collect import collect
from appart.http import FetchError, Response, SourceBlocked
from appart.readlayer import attach_dups, load_listings
from appart.sources import bienici, cdchabitat, inli, jinka
from appart.sources.base import Check
from appart.store import apply_removals, upsert_listing

from conftest import FakeSource
from test_jinka import jwt
from test_walks import A, B, ad_page, gone, search

T0 = "2026-11-10T08:00:00Z"
URLS = {"bienici": "https://www.bienici.com/annonce/{}", "inli": "https://www.inli.fr/locations/offre/x/{}",
        "cdchabitat": "https://www.cdc-habitat.fr/annonces-immobilieres/location/x/{}", "jinka": "https://www.jinka.fr/ad/{}",
        "leboncoin": "https://www.leboncoin.fr/ad/locations/{}", "seloger": "https://www.seloger.com/annonces/locations/appartement/x/{}.htm",
        "pap": "https://www.pap.fr/annonces/appartement-trappes-78190-r{}"}


def run_of(conn, source, at=T0):
    r = conn.execute("SELECT id FROM runs WHERE source=? ORDER BY id DESC LIMIT 1", (source,)).fetchone()
    return r["id"] if r else conn.execute("INSERT INTO runs(source, started_at, status, search_complete) VALUES (?,?, 'ok', 1)",
                                          (source, at)).lastrowid


def add(conn, source, sid, at=T0, **rec):
    """One stored listing of `source` (as its collector / the captures would have stored it). Returns its id."""
    rec.setdefault("url", URLS[source].format(sid))
    lid, _ = upsert_listing(conn, run_of(conn, source), at, source, str(sid),
                            {"title": "Appartement 3 pièces", "rent_cc": 1500.0, "surface": 70.0, "rooms": 3, "city": "Trappes",
                             "postal_code": "78190", **rec}, raw={"search": {"alert_id": "ALERT0"}})
    conn.commit()
    return lid


def group(conn, flats, kind="same"):
    """A duplicate group: `flats` = one list of listing ids per flat (one flat for kind "same")."""
    gid = min(i for f in flats for i in f)
    conn.execute("INSERT INTO dup_groups(group_id, kind, n_members, created_at, updated_at) VALUES (?,?,?,?,?)",
                 (gid, kind, sum(len(f) for f in flats), T0, T0))
    for f in flats:
        for i in f:
            conn.execute("INSERT INTO listing_dups(listing_id, group_id, updated_at, flat_id) VALUES (?,?,?,?)", (i, gid, T0, min(f)))
    conn.commit()
    return gid


def remove(conn, lid, at, evidence="detail_410", missing_only=False):
    """Through the normal machine: missing (absence established at `at`), then removed on the source's evidence."""
    src = conn.execute("SELECT source FROM listings WHERE id=?", (lid,)).fetchone()[0]
    check = None if missing_only else (lambda row: Check("removed", evidence))
    apply_removals(conn, run_of(conn, src), at, check_fn=check, only_ids=[lid], missing_at=at)
    conn.commit()


def queue(conn, where="1=1"):
    return [dict(r) for r in conn.execute(f"SELECT * FROM recheck_queue WHERE {where} ORDER BY id")]


def listing(conn, lid):
    return dict(conn.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone())


class Client:
    """Answers by a function of the URL; counts the requests."""

    def __init__(self, answer):
        self.answer, self.urls, self.requests_made = answer, [], 0

    def get(self, url, params=None, accept=None, retries=0, headers=None):
        self.requests_made += 1
        full = url + ("?" + "&".join(f"{k}={v}" for k, v in params.items()) if params else "")
        self.urls.append(full)
        out = self.answer(full)
        if isinstance(out, Exception):
            raise out
        status, body, hdr = (out + ({},))[:3] if isinstance(out, tuple) else (out, "", {})
        return Response(full, status, hdr, body if isinstance(body, str) else json.dumps(body))


# ---- trigger ---------------------------------------------------------------------------------------------------------
def test_a_removal_and_a_missing_both_queue_the_other_publications_of_the_flat(conn):
    b, i, l, s = add(conn, "bienici", "b1"), add(conn, "inli", "PRV-1"), add(conn, "leboncoin", 9900000001), add(conn, "seloger", 26001)
    alone = add(conn, "bienici", "b-alone")
    group(conn, [[b, i, l, s]])
    assert recheck.enqueue(conn, "2026-11-11T09:00:00Z") == {"requested": 0, "by_source": {}, "uncheckable": 0}
    remove(conn, alone, "2026-11-11T10:00:00Z")                           # published once: nobody to ask
    remove(conn, s, "2026-11-11T10:00:00Z", missing_only=True)            # absent from a walk: `missing` already triggers
    r = recheck.enqueue(conn, "2026-11-11T10:30:00Z")
    assert r == {"requested": 3, "by_source": {"bienici": 1, "inli": 1, "leboncoin": 1}, "uncheckable": 0}
    q = queue(conn)
    assert {(x["listing_id"], x["channel"]) for x in q} == {(b, "server"), (i, "server"), (l, "browser")}
    assert all(x["trigger_listing_id"] == s and x["trigger_site"] == "seloger" and x["trigger_status"] == "missing"
               and x["trigger_at"] == "2026-11-11T10:00:00Z" and x["requested_at"] == "2026-11-11T10:30:00Z" and x["done_at"] is None
               and x["reason"] == "une autre publication de ce logement n'est plus visible (seloger, 11/11/2026)" for x in q)
    # idempotent: the same state asks nothing more
    assert recheck.enqueue(conn, "2026-11-11T11:00:00Z")["requested"] == 0 and len(queue(conn)) == 3
    # the same publication is then REMOVED: a new event, and a missing publication is asked too (it is not removed)
    remove(conn, s, "2026-11-11T12:00:00Z", evidence="detail_410")
    remove(conn, b, "2026-11-11T12:30:00Z", evidence="onTheMarket=false")
    r = recheck.enqueue(conn, "2026-11-11T13:00:00Z")
    new = queue(conn, "requested_at='2026-11-11T13:00:00Z'")
    assert {(x["listing_id"], x["trigger_listing_id"], x["trigger_status"]) for x in new} == {
        (b, s, "removed"), (i, s, "removed"), (l, s, "removed"), (i, b, "removed"), (l, b, "removed")} - {(b, s, "removed")}
    assert next(x for x in new if x["trigger_listing_id"] == b)["reason"] == \
        "une autre publication de ce logement a été retirée (bienici, 11/11/2026)"
    assert recheck.enqueue(conn, "2026-11-11T14:00:00Z")["requested"] == 0


def test_twin_lots_are_other_flats_and_out_of_scope_rows_trigger_nothing(conn):
    a1, a2 = add(conn, "cdchabitat", "lot-A"), add(conn, "bienici", "lot-A-bis")          # flat A, published twice
    b1, b2 = add(conn, "cdchabitat", "lot-B"), add(conn, "seloger", 26002)                # its twin lot B, published twice
    group(conn, [[a1, a2], [b1, b2]], kind="lots")
    remove(conn, a1, "2026-11-11T10:00:00Z", evidence="detail_301_to_search")
    assert recheck.enqueue(conn, "2026-11-11T10:30:00Z")["by_source"] == {"bienici": 1}
    (q,) = queue(conn)
    assert (q["listing_id"], q["flat_id"], q["trigger_listing_id"]) == (a2, a1, a1)
    # a row set aside as outside the collection scope is not a removal
    p, x = add(conn, "pap", 448000001), add(conn, "inli", "PRV-9")
    group(conn, [[p, x]])
    conn.execute("UPDATE listings SET status='removed', removed_at=?, removal_evidence='out_of_scope' WHERE id=?", ("2026-11-11T10:00:00Z", p))
    conn.commit()
    assert recheck.enqueue(conn, "2026-11-11T11:00:00Z")["requested"] == 0
    assert recheck.mixed_flats(conn) == {"flats": 1, "flats_with_removed": 1, "publications": 1, "by_source": {"bienici": 1}}


def test_a_flat_whose_publications_are_all_removed_asks_nothing(conn):
    b, i = add(conn, "bienici", "b1"), add(conn, "inli", "PRV-1")
    group(conn, [[b, i]])
    remove(conn, b, "2026-11-11T10:00:00Z")
    remove(conn, i, "2026-11-11T10:00:00Z")
    assert recheck.enqueue(conn, "2026-11-11T11:00:00Z")["requested"] == 0 and queue(conn) == []


# ---- server channel ------------------------------------------------------------------------------------------------------
@pytest.fixture
def pair(conn):
    """make(source, sid) -> id of a listing of `source` grouped with a seloger publication removed on 11/11 10:00,
    the request written at 10:30."""
    n = iter(range(26100, 26999))

    def make(source, sid, **rec):
        lid, s = add(conn, source, sid, **rec), add(conn, "seloger", next(n))
        group(conn, [[lid, s]])
        remove(conn, s, "2026-11-11T10:00:00Z")
        recheck.enqueue(conn, "2026-11-11T10:30:00Z")
        return lid
    return make


def ask(conn, cfg, source, client, at="2026-11-11T11:07:00Z", **kw):
    out = recheck.run_source(conn, cfg, source, client, run_of(conn, source.name), now_fn=lambda: at, **kw)
    out.pop("changed")
    return out


def test_bienici_recheck_reads_the_ad_and_applies_its_own_evidence(conn, cfg, pair):
    on, off, odd = pair("bienici", "ag-on"), pair("bienici", "ag-off"), pair("bienici", "ag-odd")
    ads = {"ag-on": {"id": "ag-on", "status": {"onTheMarket": True}, "price": 1500}, "ag-off": {"id": "ag-off", "status": {"onTheMarket": False}}}
    client = Client(lambda u: (200, ads[u.split("id=")[1]]) if u.split("id=")[1] in ads else 500)
    r = ask(conn, cfg, bienici.Bienici(cfg), client)
    assert r == {"checked": 3, "alive": 1, "removed": 1, "inconclusive": 1, "deferred": 0, "closed": 0, "stopped": None}
    assert client.requests_made == 3 and all("bienici.com" in u for u in client.urls)
    l = listing(conn, on)
    assert (l["status"], l["last_seen_at"], l["last_check_at"], l["last_check_result"]) == (
        "active", "2026-11-11T11:07:00Z", "2026-11-11T11:07:00Z", "alive: onTheMarket=true")
    l = listing(conn, off)
    assert (l["status"], l["removed_at"], l["removal_evidence"], l["last_seen_at"]) == ("removed", "2026-11-11T11:07:00Z", "onTheMarket=false", T0)
    hist = [(h["field"], h["new_value"]) for h in conn.execute("SELECT * FROM listing_history WHERE listing_id=? ORDER BY id", (off,))]
    assert hist[-4:] == [("status", '"missing"'), ("status", '"removed"'), ("removed_at", '"2026-11-11T11:07:00Z"'), ("removal_evidence", '"onTheMarket=false"')]
    done = {q["listing_id"]: q for q in queue(conn)}
    assert (done[on]["outcome"], done[on]["done_at"], done[on]["attempts"]) == ("alive: onTheMarket=true", "2026-11-11T11:07:00Z", 1)
    assert done[off]["outcome"] == "removed: onTheMarket=false"
    # no answer: nothing changes, the request stays open and is tried again on the next run (no retry in this one)
    assert listing(conn, odd)["status"] == "active" and done[odd]["done_at"] is None and done[odd]["last_result"] == "inconclusive: detail_http_500"
    assert recheck.status(conn) == {"pending": {"bienici": 1}, "pending_channel": {"server": 1}, "oldest": "2026-11-11T10:30:00Z",
                                    "done": {"alive": 1, "removed": 1}}
    # ... and closed as inconclusive after max_attempts
    for h in range(12, 12 + 4):
        ask(conn, cfg, bienici.Bienici(cfg), client, at=f"2026-11-11T{h}:07:00Z")
    q = {x["listing_id"]: x for x in queue(conn)}[odd]
    assert (q["attempts"], q["outcome"], q["done_at"]) == (5, "inconclusive: detail_http_500", "2026-11-11T15:07:00Z")
    assert client.requests_made == 7 and listing(conn, odd)["status"] == "active"


def test_inli_and_cdchabitat_recheck_through_their_detail_page(conn, cfg, pair):
    i_on, i_off = pair("inli", "PRV-1"), pair("inli", "PRV-2")
    r = ask(conn, cfg, inli.Inli(cfg), Client(lambda u: 410 if u.endswith("PRV-2") else (200, "<html>annonce</html>")))
    assert (r["checked"], r["alive"], r["removed"]) == (2, 1, 1)
    assert listing(conn, i_on)["last_check_result"] == "alive: detail_200" and listing(conn, i_on)["last_seen_at"] == "2026-11-11T11:07:00Z"
    assert (listing(conn, i_off)["status"], listing(conn, i_off)["removal_evidence"]) == ("removed", "detail_410")
    c_on, c_off = pair("cdchabitat", "lot-1"), pair("cdchabitat", "lot-2")
    client = Client(lambda u: (301, "", {"location": "/recherche?x=1"}) if u.endswith("lot-2") else (200, "<html></html>"))
    r = ask(conn, cfg, cdchabitat.CdcHabitat(cfg), client)
    assert (r["checked"], r["alive"], r["removed"]) == (2, 1, 1) and all("cdc-habitat.fr" in u for u in client.urls)
    assert (listing(conn, c_off)["status"], listing(conn, c_off)["removal_evidence"]) == ("removed", "detail_301_to_search")
    assert listing(conn, c_on)["status"] == "active" and listing(conn, c_on)["last_check_result"] == "alive: detail_200"
    assert {q["outcome"] for q in queue(conn)} == {"alive: detail_200", "removed: detail_410", "removed: detail_301_to_search"}


@pytest.fixture
def jcfg(cfg, tmp_path):
    (tmp_path / "jinka.env").write_text(f"JINKA_TOKEN={jwt(time.time() + 30 * 86400)}\n")
    cfg.raw["sources"]["jinka"]["token_file"] = str(tmp_path / "jinka.env")
    return cfg


def test_jinka_recheck_respects_its_token_and_its_recheck_hours(conn, jcfg, pair, tmp_path):
    on, expired, gone_, spared = pair("jinka", "101"), pair("jinka", "102"), pair("jinka", "103"), pair("jinka", "104")
    # 104 was confirmed online by Jinka 6 hours ago (before the request): its own rule (recheck_hours = 12) spares it
    conn.execute("UPDATE listings SET last_check_at='2026-11-11T05:07:00Z', last_check_result='alive: detail_expired_at_null' WHERE id=?", (spared,))
    conn.commit()
    ads = {"101": None, "102": "2026-11-11T09:00:00.000Z"}

    def answer(u):
        sid = u.rsplit("/", 1)[1]
        return (200, {"ad": {"id": sid, "expired_at": ads[sid]}}) if sid in ads else 404
    client = Client(answer)
    r = ask(conn, jcfg, jinka.Jinka(jcfg), client)
    assert r == {"checked": 3, "alive": 1, "removed": 2, "inconclusive": 0, "deferred": 1, "closed": 0, "stopped": None}
    assert client.urls == [f"https://api.jinka.fr/apiv2/alert/ALERT0/ad/{i}" for i in (101, 102, 103)]
    assert listing(conn, on)["last_check_result"] == "alive: detail_expired_at_null" and listing(conn, on)["last_seen_at"] == "2026-11-11T11:07:00Z"
    assert listing(conn, expired)["removal_evidence"] == "expired_at=2026-11-11T09:00:00.000Z" and listing(conn, gone_)["removal_evidence"] == "detail_404"
    assert [q["done_at"] for q in queue(conn, f"listing_id={spared}")] == [None]
    # 12 hours after its last confirmation it is asked
    r = ask(conn, jcfg, jinka.Jinka(jcfg), client, at="2026-11-11T17:08:00Z")
    assert (r["checked"], r["removed"], r["deferred"]) == (1, 1, 0)
    # an expired token: no request at all, nothing counted as an attempt
    late = pair("jinka", "105")
    (tmp_path / "jinka.env").write_text(f"JINKA_TOKEN={jwt(time.time() - 60)}\n")
    client = Client(answer)
    r = ask(conn, jcfg, jinka.Jinka(jcfg), client, at="2026-11-11T18:07:00Z")
    assert r["stopped"].startswith("token: token expired") and r["checked"] == 0 and client.requests_made == 0
    assert [(q["attempts"], q["done_at"]) for q in queue(conn, f"listing_id={late}")] == [(0, None)]


def test_budget_oldest_request_first_fresh_ones_skipped_and_a_block_stops_the_source(conn, cfg, pair):
    cfg.raw["recheck"] = {"max_per_source_per_run": 2}
    ids = []
    for k in range(4):                                       # four requests, written one hour apart
        lid, s = add(conn, "inli", f"PRV-{k}"), add(conn, "seloger", 26200 + k)
        group(conn, [[lid, s]])
        remove(conn, s, "2026-11-11T08:00:00Z")
        recheck.enqueue(conn, f"2026-11-11T{9 + k:02d}:30:00Z")
        ids.append(lid)
    # PRV-0: its own page was read 2 h before this run and before the request -> not asked now (3 h rule), kept
    conn.execute("UPDATE listings SET detail_fetched_at='2026-11-11T09:10:00Z' WHERE id=?", (ids[0],))
    # PRV-3: its source confirmed it online AFTER the request -> closed without a request
    conn.execute("UPDATE listings SET last_check_at='2026-11-11T12:50:00Z', last_check_result='alive: detail_200' WHERE id=?", (ids[3],))
    conn.commit()
    client = Client(lambda u: (200, "<html></html>"))
    r = ask(conn, cfg, inli.Inli(cfg), client, at="2026-11-11T11:07:00Z")
    assert r == {"checked": 2, "alive": 2, "removed": 0, "inconclusive": 0, "deferred": 1, "closed": 1, "stopped": None}
    assert [u.rsplit("/", 1)[1] for u in client.urls] == ["PRV-1", "PRV-2"]
    assert {q["listing_id"]: q["outcome"] for q in queue(conn)} == {
        ids[0]: None, ids[1]: "alive: detail_200", ids[2]: "alive: detail_200", ids[3]: "alive: confirmed 2026-11-11T12:50:00Z"}
    # the budget: one more publication than the budget waits for the next run
    more = [pair("inli", f"PRV-1{k}") for k in range(3)]
    client = Client(lambda u: (200, "<html></html>"))
    r = ask(conn, cfg, inli.Inli(cfg), client, at="2026-11-11T12:20:00Z")      # 09:10 + 3 h has passed: PRV-0 first (oldest request)
    assert r["checked"] == 2 and [u.rsplit("/", 1)[1] for u in client.urls] == ["PRV-0", "PRV-10"]
    assert sum(1 for q in queue(conn) if q["done_at"] is None) == 2
    # a challenge / block: the source is left alone for this run, nothing is counted or marked
    client = Client(lambda u: SourceBlocked("HTTP 403 challenge"))
    r = ask(conn, cfg, inli.Inli(cfg), client, at="2026-11-11T13:07:00Z")
    assert r["stopped"].startswith("blocked") and client.requests_made == 1 and r["checked"] == 0
    # network errors: no retry, the source is left after max_errors_per_run in a row
    cfg.raw["recheck"] = {"max_per_source_per_run": 30, "max_errors_per_run": 2}
    client = Client(lambda u: FetchError("ConnectionError"))
    r = ask(conn, cfg, inli.Inli(cfg), client, at="2026-11-11T14:07:00Z")
    assert r["stopped"] == "network errors" and client.requests_made == 2 and r["inconclusive"] == 2
    assert all(listing(conn, i)["status"] == "active" for i in more)


# ---- the step of `collect` -------------------------------------------------------------------------------------------------
def test_step_asks_only_the_sources_whose_run_went_fine_and_cascades(conn, cfg, monkeypatch):
    import appart.features.compute as compute
    touched = []
    monkeypatch.setattr(compute, "compute_for", lambda conn, cfg, ids: touched.append(set(ids)))   # (it would regroup these invented rows)
    i, c, l = add(conn, "inli", "PRV-1"), add(conn, "cdchabitat", "lot-1"), add(conn, "leboncoin", 9900000001)
    group(conn, [[i, c, l]])
    remove(conn, l, "2026-11-11T10:00:00Z")
    ic, cc = Client(lambda u: 410), Client(lambda u: (200, ""))
    ran = {"inli": (inli.Inli(cfg), ic, {"id": run_of(conn, "inli"), "status": "ok"}),
           "cdchabitat": (cdchabitat.CdcHabitat(cfg), cc, {"id": run_of(conn, "cdchabitat"), "status": "failed"})}
    out = recheck.step(conn, cfg, ran, now_fn=lambda: "2026-11-11T11:07:00Z")
    assert out["sources"]["inli"]["removed"] == 1 and "stopped" in out["sources"]["cdchabitat"] and cc.requests_made == 0
    # inli's removal is itself a trigger: one more request for the cdchabitat publication
    assert out["enqueue"] == {"requested": 3, "by_source": {"inli": 1, "cdchabitat": 2}, "uncheckable": 0}
    assert json.loads(conn.execute("SELECT notes FROM runs WHERE id=?", (run_of(conn, "inli"),)).fetchone()[0])["recheck"] == {"checked": 1, "removed": 1}
    assert touched == [{i}]                                  # the features of what changed are refreshed, as after a run
    ran["cdchabitat"] = (cdchabitat.CdcHabitat(cfg), cc, {"id": run_of(conn, "cdchabitat"), "status": "ok"})
    out = recheck.step(conn, cfg, ran, now_fn=lambda: "2026-11-11T12:07:00Z")
    assert out["sources"]["cdchabitat"]["alive"] == 1 and cc.requests_made == 1          # one request for the two events
    assert all(q["done_at"] for q in queue(conn)) and listing(conn, c)["status"] == "active"
    assert recheck.step(conn, cfg, ran, now_fn=lambda: "2026-11-11T13:07:00Z")["sources"]["cdchabitat"]["checked"] == 0


def test_collect_runs_the_step_with_the_sources_of_the_run(cfg, monkeypatch):
    import appart.collect as collect_mod
    from appart.db import connect
    seen = {}

    class Fake(FakeSource):
        name = "inli"
    monkeypatch.setattr(collect_mod, "SOURCES", {"inli": Fake})
    monkeypatch.setattr(recheck, "step", lambda conn, cfg, ran: seen.update(ran))
    cfg.raw["collect"]["sources"] = ["inli"]
    cfg.raw["recheck"] = {"enabled": True}
    assert collect(cfg) == 0
    assert list(seen) == ["inli"] and isinstance(seen["inli"][0], Fake) and seen["inli"][2]["status"] == "ok"
    cfg.raw["recheck"] = {"enabled": False}                  # kill switch
    seen.clear()
    assert collect(cfg) == 0 and seen == {}
    connect(cfg.db_path).close()


# ---- browser channel ---------------------------------------------------------------------------------------------------------
def test_browser_fed_publications_wait_for_the_browser_and_leave_after_a_capture_or_a_gone_event(conn, cfg):
    search(cfg, [A, B], "2026-11-10T10:00:00Z")
    ad_page(cfg, A, "2026-11-10T10:05:00Z")                                  # A's ad page is already merged
    captures.run(conn, cfg)
    la, lb = (conn.execute("SELECT id FROM listings WHERE source_id=?", (str(x),)).fetchone()[0] for x in (A, B))
    assert listing(conn, la)["detail_fetched_at"] is not None
    ba, bb = add(conn, "bienici", "b-a"), add(conn, "bienici", "b-b")
    conn.execute("DELETE FROM listing_dups"), conn.execute("DELETE FROM dup_groups")     # (the two invented ads are twins for the real rule)
    group(conn, [[la, ba]]), group(conn, [[lb, bb]])
    remove(conn, ba, "2026-11-11T09:00:00Z", evidence="onTheMarket=false")
    remove(conn, bb, "2026-11-11T09:00:00Z", evidence="onTheMarket=false")
    assert recheck.enqueue(conn, "2026-11-11T09:30:00Z")["by_source"] == {"leboncoin": 2}
    q = queue(conn)
    assert all(x["channel"] == "browser" and x["done_at"] is None and x["trigger_site"] == "bienici" for x in q)
    # the server never asks these sites: a step with nothing but them makes no request and leaves them pending
    assert recheck.step(conn, cfg, {}, now_fn=lambda: "2026-11-11T10:00:00Z")["settled"] == {}
    assert recheck.status(conn)["pending"] == {"leboncoin": 2} and recheck.status(conn)["pending_channel"] == {"browser": 2}
    # an older sighting says nothing; the capture of A's page and the gone event of B, received after the request, do
    ad_page(cfg, A, "2026-11-11T14:00:00Z")
    gone(cfg, B, "2026-11-11T14:05:00Z")
    captures.run(conn, cfg)
    assert recheck.settle(conn, "2026-11-11T15:07:00Z") == {"alive": 1, "removed": 1}
    done = {x["listing_id"]: x for x in queue(conn)}
    assert done[la]["outcome"] == "alive: seen 2026-11-11T14:00:00Z" and done[lb]["outcome"] == "removed: detail_410"
    assert listing(conn, la)["status"] == "active" and listing(conn, lb)["status"] == "removed"
    assert recheck.status(conn)["pending"] == {} and recheck.enqueue(conn, "2026-11-11T16:00:00Z")["requested"] == 0


def test_a_request_is_dropped_when_the_trigger_comes_back(conn):
    l, s = add(conn, "leboncoin", 9900000001), add(conn, "seloger", 26001)
    group(conn, [[l, s]])
    remove(conn, s, "2026-11-11T10:00:00Z", missing_only=True)
    recheck.enqueue(conn, "2026-11-11T10:30:00Z")
    conn.execute("UPDATE listings SET status='active', missing_since=NULL, miss_count=0 WHERE id=?", (s,))
    conn.commit()
    assert recheck.settle(conn, "2026-11-11T11:00:00Z") == {"obsolete": 1}
    assert queue(conn)[0]["outcome"] == "obsolete: trigger back online"


# ---- mail-only placeholders ------------------------------------------------------------------------------------------------
PLACEHOLDER = {"source": "seloger", "source_id": "img-63ff876d-3cb8-464f-933e-83b965f91aef", "url": "https://click.by.seloger.com/?qs=ABp7"}


def test_what_is_uncheckable():
    assert recheck.uncheckable(**PLACEHOLDER) is True
    assert recheck.uncheckable("seloger", "26001", None) is True
    assert recheck.uncheckable("seloger", "268XR7AJ3EU1", "https://www.seloger.com/annonce/268XR7AJ3EU1") is False
    assert recheck.uncheckable("seloger", "26001", URLS["seloger"].format(26001)) is False
    assert recheck.uncheckable("leboncoin", "9900000001", URLS["leboncoin"].format(9900000001)) is False
    assert recheck.uncheckable("pap", "448000001", URLS["pap"].format(448000001)) is False
    assert recheck.uncheckable("bienici", "b1", None) is False            # the collected sources are asked by their id


def test_a_mail_only_placeholder_is_never_asked_and_alone_does_not_keep_a_flat_online(conn):
    p = add(conn, "seloger", PLACEHOLDER["source_id"], url=PLACEHOLDER["url"])
    b = add(conn, "bienici", "b1")
    group(conn, [[p, b]])
    remove(conn, b, "2026-11-11T10:00:00Z", evidence="onTheMarket=false")
    assert recheck.enqueue(conn, "2026-11-11T10:30:00Z") == {"requested": 0, "by_source": {}, "uncheckable": 1}
    (q,) = queue(conn)
    assert (q["channel"], q["outcome"], q["done_at"]) == ("none", "uncheckable", "2026-11-11T10:30:00Z")
    assert listing(conn, p)["status"] == "active" and recheck.status(conn)["pending"] == {}       # left as it is, nothing deleted

    def card(now, **over):
        ms = [{"id": 1, "dup_group": "dup-1", "status": "removed", "removed_at": "2026-11-11T10:00:00Z", "source": "bienici", "source_id": "b1",
               "url": URLS["bienici"].format("b1"), "rent_cc": 1400.0, "first_seen_at": T0, "last_seen_at": T0},
              {"id": 2, "dup_group": "dup-1", "status": "active", "rent_cc": 1500.0, "first_seen_at": T0, "last_seen_at": T0, **PLACEHOLDER, **over}]
        attach_dups(ms, {}, {"dup-1": "same"}, now=now)
        return ms
    ms = card("2026-11-12T08:00:00Z")                                    # named by an e-mail two days ago: still counted online
    assert [m["uncheckable"] for m in ms] == [False, True] and ms[1]["flat_state"] == "online" and ms[1]["dup"]["card_state"] == "online"
    ms = card("2026-11-18T08:00:00Z")                                    # 8 days without any sign: "état inconnu", not online
    assert ms[1]["flat_state"] == ms[0]["flat_state"] == "unknown" and ms[1]["dup"]["card_state"] == "unknown"
    assert ms[1]["status"] == "active" and ms[1]["dup"]["flat"]["status"] == "active"             # the stored status is untouched
    ms = card("2026-11-18T08:00:00Z", source_id="26001", url=URLS["seloger"].format(26001))     # a checkable publication keeps it online
    assert ms[1]["flat_state"] == "online"
    ms = card("2026-11-18T08:00:00Z", status="removed")
    assert ms[1]["flat_state"] == "removed" and ms[1]["dup"]["card_state"] == "removed"
    alone = [{"id": 3, "dup_group": None, "status": "active", "first_seen_at": T0, "last_seen_at": T0, **PLACEHOLDER}]
    attach_dups(alone, {}, {}, now="2026-11-18T08:00:00Z")               # published once, by an e-mail only
    assert alone[0]["flat_state"] == "unknown" and alone[0]["dup"] is None


# ---- read layer: a card is withdrawn only when every publication is ---------------------------------------------------------
def test_the_card_shows_the_next_cheapest_publication_and_marks_the_removed_ones(conn, cfg):
    cheap, mid, dear = add(conn, "bienici", "b1", rent_cc=1400.0), add(conn, "inli", "PRV-1", rent_cc=1450.0), add(conn, "leboncoin", 9900000001, rent_cc=1500.0)
    group(conn, [[cheap, mid, dear]])
    for lid in (cheap, mid, dear):
        conn.execute("INSERT INTO features(listing_id, computed_at, rules_version, dup_group, data) VALUES (?,?,1,?, '{}')", (lid, T0, f"dup-{cheap}"))
    conn.commit()

    def card():
        ls = {l["id"]: l for l in load_listings(cfg.db_path, cfg)}
        d = ls[dear]["dup"]
        return d, [(p["id"], p["status"], p["primary"], p["removed_at"]) for p in d["publications"]]
    d, pubs = card()
    assert d["primary_id"] == cheap and d["flat"]["status"] == "active" and d["card_state"] == "online"
    remove(conn, cheap, "2026-11-11T10:00:00Z", evidence="onTheMarket=false")
    d, pubs = card()
    assert d["primary_id"] == mid and d["flat"] == {"status": "active", "first_seen_at": T0, "removed_at": None} and d["card_state"] == "online"
    assert pubs == [(mid, "active", True, None), (dear, "active", False, None), (cheap, "removed", False, "2026-11-11T10:00:00Z")]
    remove(conn, mid, "2026-11-11T11:00:00Z", missing_only=True)          # missing is not removed: the card stays, on what is online
    d, pubs = card()
    assert d["primary_id"] == dear and d["flat"]["status"] == "active" and [p[1] for p in pubs] == ["active", "missing", "removed"]
    remove(conn, mid, "2026-11-11T12:00:00Z")
    remove(conn, dear, "2026-11-11T13:00:00Z")
    d, pubs = card()                                                      # withdrawn only now, at the LAST removal
    assert d["flat"] == {"status": "removed", "first_seen_at": T0, "removed_at": "2026-11-11T13:00:00Z"} and d["card_state"] == "removed"
    assert all(p[1] == "removed" and p[3] for p in pubs)
    assert {l["flat_state"] for l in load_listings(cfg.db_path, cfg)} == {"removed"}


def test_the_read_layer_needs_neither_the_http_client_nor_the_mail_parser():
    """The dashboard imports appart.readlayer in an environment without `requests` / `bs4`."""
    import subprocess
    import sys
    code = ("import sys, appart.readlayer, appart.recheck as r; r.uncheckable('seloger', 'img-1', 'https://x');"
            "bad = [m for m in ('requests', 'bs4', 'appart.http', 'appart.mail', 'appart.captures') if m in sys.modules]; print(bad)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(__import__("appart").config.APP_DIR))
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


def test_the_configuration_parses_and_the_defaults_are_the_documented_ones(cfg):
    from appart.config import load_config
    live = load_config()
    assert recheck.conf(live)["max_per_source_per_run"] <= 30 and recheck.conf(live)["fresh_hours"] >= 3
    cfg.raw.pop("recheck", None)
    assert recheck.conf(cfg) == recheck.DEFAULTS and recheck.enabled(cfg) is True
