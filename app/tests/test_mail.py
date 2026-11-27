"""E-mail alert channel: classification, link cleaning, parsing, read-only IMAP, idempotence, no removal."""
import email
import email.policy
import stat
from pathlib import Path

import pytest

from appart import mail
from appart.mail import (ImapMailbox, ListingDraft, MailError, ParseResult, classify, classify_message, mail_status,
                         parse, poll, resolve_ad)
from appart.readlayer import export_slim, load_listings
from appart.store import apply_removals

from conftest import FIXTURES, FakeSource, record

MAILS = FIXTURES / "mail"


def raw(name: str) -> bytes:
    return (MAILS / f"{name}.eml").read_bytes()


def message(name: str):
    return email.message_from_bytes(raw(name), policy=email.policy.default)


class FakeMailbox:
    """Stands for ImapMailbox in the poller: {folder: (uidvalidity, {uid: raw message})}."""

    def __init__(self, folders):
        self.folders = folders
        self.current = None
        self.fetched: list[tuple] = []

    def open(self, folder):
        if folder not in self.folders:
            raise MailError(f"cannot open folder {folder!r}: NO such mailbox")
        self.current = folder
        return self.folders[folder][0]

    def uids(self):
        return sorted(self.folders[self.current][1])

    def fetch(self, uid):
        self.fetched.append((self.current, uid))
        return self.folders[self.current][1][uid]

    def logout(self):
        pass


def box(*names, spam=()):
    return FakeMailbox({"INBOX": (7, {i + 1: raw(n) for i, n in enumerate(names)}),
                        "Spam": (9, {i + 1: raw(n) for i, n in enumerate(spam)})})


def listing(conn, source, sid):
    return conn.execute("SELECT * FROM listings WHERE source=? AND source_id=?", (source, sid)).fetchone()


def n_rows(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# ---- classification ------------------------------------------------------------------------------
@pytest.mark.parametrize("name, kind", [
    ("lbc_alert_multi", "lbc_alert"), ("lbc_alert_update", "lbc_alert"), ("seloger_alert", "seloger_alert"),
    ("pap_alert_text", "pap_alert"), ("lbc_alert_opaque", "lbc_alert"), ("lbc_verification", "verification"),
    ("jinka_code", "jinka_code"), ("other", "other")])
def test_classification_of_fixtures(name, kind):
    assert classify_message(message(name)) == kind


@pytest.mark.parametrize("sender, subject, ad_sites, kind", [
    ("no-reply@leboncoin.fr", "Confirmez votre adresse e-mail", (), "verification"),
    ("compte@seloger.com", "Votre code de sécurité", (), "verification"),
    ("alerte@news.seloger.com", "5 nouveaux biens correspondent à votre recherche", (), "seloger_alert"),
    ("no-reply@leboncoin.fr", "Sujet inattendu", ("leboncoin",), "lbc_alert"),       # ad links decide
    ("no-reply@leboncoin.fr", "Confirmez votre alerte", (), "verification"),
    ("alerte@pap.fr", "Création de votre alerte e-mail", (), "verification"),    # real subject (2026-11-16): no ad in it
    ("alerte@pap.fr", "Alerte PAP : 2 nouvelles annonces", (), "pap_alert"),
    ("alerte@pap.fr", "Suppression de votre alerte e-mail", (), "verification"),  # real subject (2026-11-16)
    ("alerte@pap.fr", "Création de votre alerte e-mail", ("pap",), "pap_alert"),   # ad links still decide
    ("no-reply@leboncoin.fr", "Nos conseils pour louer", (), "other"),
    ("hello@jinka.fr", "Vos nouvelles annonces du jour", (), "other"),
    ("x@leboncoin.fr.evil.invalid", "Nouvelles annonces pour votre recherche", ("leboncoin",), "other"),
    ("someone@example.invalid", "Nouvelles annonces", ("leboncoin",), "other"),
])
def test_classify(sender, subject, ad_sites, kind):
    assert classify(sender, subject, ad_sites) == kind


# ---- links ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("url, expected", [
    ("https://www.leboncoin.fr/ad/locations/2900000001?utm_source=alert&utm_campaign=x#top",
     ("leboncoin", "2900000001", "https://www.leboncoin.fr/ad/locations/2900000001")),
    ("http://leboncoin.fr/ad/locations/2900000001/", ("leboncoin", "2900000001",
                                                       "https://www.leboncoin.fr/ad/locations/2900000001")),
    ("https://www.leboncoin.fr/locations/2900000001.htm?ca=12_s", ("leboncoin", "2900000001",
                                                                    "https://www.leboncoin.fr/locations/2900000001.htm")),
    ("https://click.tracker.invalid/r?id=1&url=https%3A%2F%2Fwww.leboncoin.fr%2Fad%2Flocations%2F2900000002%3Futm%3D1",
     ("leboncoin", "2900000002", "https://www.leboncoin.fr/ad/locations/2900000002")),
    # wrapper inside a wrapper, double encoding
    ("https://a.invalid/x?u=https%3A%2F%2Fb.invalid%2Fy%3Fto%3Dhttps%253A%252F%252Fwww.seloger.com%252Fannonces"
     "%252Flocations%252Fappartement%252Ftrappes-78%252F245000001.htm%253Fci%253D1",
     ("seloger", "245000001", "https://www.seloger.com/annonces/locations/appartement/trappes-78/245000001.htm")),
    ("https://t.tracker.invalid/c/aHR0cHM6Ly93d3cubGVib25jb2luLmZyL2FkL2xvY2F0aW9ucy8yOTAwMDAwMDAzP3h0b3I9RVBSLTE",
     ("leboncoin", "2900000003", "https://www.leboncoin.fr/ad/locations/2900000003")),
    ("https://r.tracker.invalid/redirect/https://www.pap.fr/annonces/appartement-trappes-78190-r451000001?u=1",
     ("pap", "r451000001", "https://www.pap.fr/annonces/appartement-trappes-78190-r451000001")),
    ("https://www.seloger.com/annonces/locations/appartement/trappes-78/centre/245000001.htm?ci=780621#a",
     ("seloger", "245000001", "https://www.seloger.com/annonces/locations/appartement/trappes-78/centre/245000001.htm")),
])
def test_resolve_ad_strips_tracking_and_decodes_wrappers(url, expected):
    ref = resolve_ad(url)
    assert (ref.site, ref.id, ref.url) == expected


@pytest.mark.parametrize("url", [
    "https://u123.ct.tracker.invalid/ls/click?upn=u001.OPAQUEtokenOPAQUEtoken",     # opaque: needs the network
    "https://www.leboncoin.fr/recherche?category=10&locations=Trappes_78190",
    "https://www.leboncoin.fr.evil.invalid/ad/locations/2900000001",
    "https://evil.invalid/ad/locations/2900000001",
    "mailto:someone@example.invalid", "", "https://www.seloger.com/",
])
def test_resolve_ad_rejects(url):
    assert resolve_ad(url) is None


def test_parsing_makes_no_network_request(monkeypatch):
    import socket

    def boom(*a, **k):
        raise AssertionError("network access during parsing")
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    for name in ("lbc_alert_multi", "seloger_alert", "lbc_alert_opaque", "pap_alert_text"):
        parse(classify_message(message(name)), message(name))


# ---- parsing -------------------------------------------------------------------------------------
def test_parse_html_alert_with_several_listings():
    drafts = {d.external_id: d for d in parse("lbc_alert", message("lbc_alert_multi"))}
    assert set(drafts) == {"2900000001", "2900000002", "2900000003"}
    a, b = drafts["2900000001"], drafts["2900000002"]
    assert (a.site, a.url) == ("leboncoin", "https://www.leboncoin.fr/ad/locations/2900000001")
    assert (a.title, a.price, a.surface, a.rooms) == ("Appartement 3 pièces lumineux proche gare", 1250.0, 65.0, 3)
    assert (a.city, a.postal_code, a.property_type) == ("Trappes", "78190", "flat")
    assert a.thumbnail == "https://img.leboncoin.fr/api/v1/lbcpb1/images/aa/11.jpg?rule=ad-image"
    assert "65 m²" in a.snippet and "Guyancourt" not in a.snippet           # the block of this ad only
    assert (b.price, b.price_basis, b.surface, b.rooms, b.bedrooms) == (1890.0, "cc", 82.5, 4, 2)
    assert (b.city, b.postal_code, b.property_type) == ("Guyancourt", "78280", "house")
    assert b.record()["rent_cc"] == 1890.0 and "photos" not in b.record()


def test_parse_single_listing_and_plain_text():
    (d,) = parse("seloger_alert", message("seloger_alert"))
    assert (d.site, d.external_id) == ("seloger", "245000001")
    assert d.url == "https://www.seloger.com/annonces/locations/appartement/trappes-78/centre/245000001.htm"
    assert (d.price, d.price_basis, d.surface, d.rooms, d.bedrooms) == (1350.0, "cc", 68.0, 3, 2)
    assert d.city == "Trappes" and d.thumbnail.startswith("https://v.seloger.com/")
    (p,) = parse("pap_alert", message("pap_alert_text"))
    assert (p.site, p.external_id, p.price, p.surface, p.rooms) == ("pap", "r451000001", 1300.0, 64.0, 3)
    assert (p.city, p.postal_code) == ("Trappes", "78190")


def test_parse_real_pap_alert():
    """Anonymised copy of a real PAP alert (2026-11-16): one ad, direct slug-less link, card of three lines."""
    assert classify_message(message("pap_alert_real")) == "pap_alert"
    (d,) = parse("pap_alert", message("pap_alert_real"))
    assert (d.site, d.external_id, d.url) == ("pap", "r460000101", "https://www.pap.fr/annonces/-r460000101")     # no personal parameter
    assert (d.price, d.price_basis, d.surface, d.rooms, d.bedrooms) == (1850.0, None, 90.0, 4, None)
    assert (d.city, d.postal_code, d.property_type, d.title) == ("Poissy", "78300", "flat", "Appartement 4 pièces 90 m²")
    assert d.thumbnail == "https://cdn.pap.fr/photos/pap/46/00/46000010100000000000000000000000/4-p5.jpg"
    assert d.snippet is None and "description" not in d.record() and d.record()["rent_cc"] == 1850.0   # the site's promotion is no text of the ad
    # the text part alone says the same (the sentence above the ad quotes the SEARCH's prices and surfaces)
    plain = email.message_from_bytes(("From: PAP <users-alertes@pap.fr>\nSubject: Alerte PAP\nContent-Type: text/plain; charset=utf-8\n"
                                      "Content-Transfer-Encoding: 8bit\n\n" + mail.bodies(message("pap_alert_real"))[1]).encode(),
                                     policy=email.policy.default)
    (t,) = parse("pap_alert", plain)
    assert (t.external_id, t.price, t.surface, t.rooms, t.city, t.postal_code, t.thumbnail) == ("r460000101", 1850.0, 90.0, 4, "Poissy", "78300", None)


def test_parse_other_kinds_and_foreign_links():
    assert parse("verification", message("lbc_alert_multi")) == []
    assert parse("seloger_alert", message("lbc_alert_multi")) == []        # only links to the sender's own site
    res = mail.parse_report("lbc_alert", message("lbc_alert_opaque"))
    assert res.drafts == [] and "u123.ct.tracker.invalid" in res.problem


# ---- IMAP: read-only ------------------------------------------------------------------------------
class FakeImap:
    """imaplib look-alike that records every command and holds per-message flags."""

    def __init__(self, messages):
        self.messages = messages                 # {uid: raw}
        self.flags = {u: set() for u in messages}
        self.calls: list[tuple] = []
        self.readonly = None

    def login(self, user, password):
        self.calls.append(("LOGIN",))
        return "OK", [b"done"]

    def select(self, mailbox, readonly=False):
        self.calls.append(("SELECT", mailbox, readonly))
        self.readonly = readonly
        return ("OK", [b"2"]) if mailbox == '"INBOX"' else ("NO", [b"no such mailbox"])

    def response(self, code):
        return code, [b"42"]

    def uid(self, command, *args):
        self.calls.append(("UID", command, *args))
        if command == "SEARCH":
            return "OK", [" ".join(str(u) for u in self.messages).encode()]
        if command == "FETCH":
            uid = int(args[0])
            if "PEEK" not in args[1]:
                self.flags[uid].add("\\Seen")        # what a real server does on BODY[]
            return "OK", [(b"1 (UID %d BODY[] {%d}" % (uid, len(self.messages[uid])), self.messages[uid]), b")"]
        raise AssertionError(f"unexpected UID command {command}")

    def logout(self):
        self.calls.append(("LOGOUT",))

    def __getattr__(self, name):                 # store, copy, expunge, append, delete, close, ...
        raise AssertionError(f"forbidden IMAP command: {name}")


def test_imap_is_read_only_and_peeks(conn, cfg):
    fake = FakeImap({3: raw("lbc_alert_multi"), 4: raw("other")})
    mb = ImapMailbox("imap.invalid", 993, "user", "s3cret-pw", factory=lambda host, port: fake)
    r = poll(conn, cfg, mailbox=mb)
    assert r["fetched"] == {"INBOX": 2} and len(r["errors"]) == 1 and "Spam" in r["errors"][0]
    assert fake.readonly is True and all(c[2] is True for c in fake.calls if c[0] == "SELECT")
    fetches = [c for c in fake.calls if c[:2] == ("UID", "FETCH")]
    assert len(fetches) == 2 and all(c[3] == "(BODY.PEEK[])" for c in fetches)
    assert {c[1] for c in fake.calls if c[0] == "UID"} == {"SEARCH", "FETCH"}
    assert fake.flags == {3: set(), 4: set()}                              # nothing marked as read
    assert {c[0] for c in fake.calls} == {"LOGIN", "SELECT", "UID", "LOGOUT"}


def test_password_never_in_errors(cfg, conn, tmp_path):
    def factory(host, port):
        raise OSError("auth failed for user with password s3cret-pw")
    with pytest.raises(MailError) as e:
        ImapMailbox("imap.invalid", 993, "user", "s3cret-pw", factory=factory)
    assert "s3cret-pw" not in str(e.value)
    # unreadable credentials: the poll fails cleanly, the runs say so
    r = poll(conn, cfg)
    assert r["errors"] and all(run["status"] == "failed" for run in r["runs"])


# ---- poll: store, idempotence --------------------------------------------------------------------
def test_poll_stores_messages_and_listings(conn, cfg):
    mb = box("lbc_alert_multi", "seloger_alert", "lbc_verification", "jinka_code", "other")
    r = poll(conn, cfg, mailbox=mb)
    assert r["fetched"] == {"INBOX": 5, "Spam": 0} and r["errors"] == []
    assert r["kinds"] == {"lbc_alert": 1, "seloger_alert": 1, "verification": 1, "jinka_code": 1, "other": 1}
    rows = {m["subject"]: m for m in conn.execute("SELECT * FROM mail_messages")}
    m = rows["3 nouvelles annonces pour votre recherche"]
    assert (m["kind"], m["n_listings"], m["n_stored"], m["error"]) == ("lbc_alert", 3, 2, None)   # Lyon: out of scope
    assert (m["folder"], m["uidvalidity"], m["uid"], m["sender"]) == ("INBOX", 7, 1, "no-reply@leboncoin.fr")
    assert m["message_id"] == "<synthetic-lbc_alert_multi@example.invalid>" and m["date"] == "2026-11-12T09:01:00Z"
    assert rows["Votre code de connexion Jinka"]["kind"] == "jinka_code"
    assert rows["Votre code de connexion Jinka"]["n_listings"] is None
    # raw messages on disk, private
    root = Path(cfg.raw["mail"]["dir"])
    eml = root / m["path"]
    assert eml.read_bytes() == raw("lbc_alert_multi") and m["path"] == f"{m['fetched_at'][:7]}/{m['id']}.eml"
    assert stat.S_IMODE(root.stat().st_mode) == 0o700 and stat.S_IMODE(eml.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(eml.stat().st_mode) == 0o600
    # listings, through the normal store
    a = listing(conn, "leboncoin", "2900000001")
    assert (a["status"], a["rent_cc"], a["surface"], a["rooms"], a["city"], a["insee"]) == \
        ("active", 1250.0, 65.0, 3, "Trappes", "78621")
    assert a["url"] == "https://www.leboncoin.fr/ad/locations/2900000001" and a["photos"] is None
    assert a["thumbnail_url"].startswith("https://img.leboncoin.fr/") and a["lat"] is None and a["dpe"] is None
    assert listing(conn, "leboncoin", "2900000003") is None
    assert conn.execute("SELECT reason FROM scope_skips WHERE source='leboncoin'").fetchone()[0] == "commune outside scope"
    s = listing(conn, "seloger", "245000001")
    assert (s["rent_cc"], s["city"], s["insee"]) == (1350.0, "Trappes", "78621")
    hist = [(h["field"], h["new_value"]) for h in conn.execute(
        "SELECT * FROM listing_history WHERE listing_id=? ORDER BY id", (a["id"],))]
    assert hist == [("status", '"active"'), ("rent_cc", "1250.0"), ("surface", "65.0")]
    runs = {run["source"]: run for run in r["runs"]}
    assert (runs["leboncoin"]["status"], runs["leboncoin"]["n_new"], runs["leboncoin"]["n_out_of_scope"]) == ("ok", 2, 1)
    assert runs["seloger"]["n_new"] == 1 and all(run["search_complete"] == 0 for run in runs.values())
    # features and read layer like any other listing
    out = {(l["source"], l["source_id"]): l for l in load_listings(cfg=cfg)}
    l = out[("leboncoin", "2900000001")]
    assert l["features"]["location"]["basis"] in ("city_level", "commune_centroid") and l["photos_remote"] == []
    assert l["photos"] == [l["thumbnail_url"]] and l["photos_origin"] == "thumbnail"
    assert l["features"]["price"]["per_m2"] == pytest.approx(19.23, abs=0.01)
    slim = export_slim(cfg=cfg)
    assert slim["count"] == 3 and slim["mail"]["kinds"]["lbc_alert"] == {"messages": 1, "listings": 3, "stored": 2}
    assert "subject" not in str(slim["mail"])


def test_poll_is_idempotent(conn, cfg):
    mb = box("lbc_alert_multi", "seloger_alert", "other")
    poll(conn, cfg, mailbox=mb)
    before = (n_rows(conn, "mail_messages"), n_rows(conn, "listings"), n_rows(conn, "listing_history"),
              [tuple(r) for r in conn.execute("SELECT id, last_seen_at, updated_at FROM listings")])
    files = sorted(p.name for p in Path(cfg.raw["mail"]["dir"]).rglob("*.eml"))
    mb.fetched.clear()
    r = poll(conn, cfg, mailbox=mb)
    assert mb.fetched == [] and r["fetched"] == {"INBOX": 0, "Spam": 0} and r["processed"] == 0
    assert before == (n_rows(conn, "mail_messages"), n_rows(conn, "listings"), n_rows(conn, "listing_history"),
                      [tuple(r) for r in conn.execute("SELECT id, last_seen_at, updated_at FROM listings")])
    assert files == sorted(p.name for p in Path(cfg.raw["mail"]["dir"]).rglob("*.eml"))


def test_same_message_in_two_folders_is_ingested_once(conn, cfg):
    mb = box("seloger_alert", spam=("seloger_alert", "other"))
    r = poll(conn, cfg, mailbox=mb)
    assert r["fetched"] == {"INBOX": 1, "Spam": 2} and r["processed"] == 2
    dup = conn.execute("SELECT * FROM mail_messages WHERE folder='Spam' AND uid=1").fetchone()
    assert dup["dup_of"] == 1 and dup["path"] is None and dup["kind"] == "seloger_alert"
    assert len(list(Path(cfg.raw["mail"]["dir"]).rglob("*.eml"))) == 2 and n_rows(conn, "listings") == 1
    # a UIDVALIDITY reset shows every message again: nothing is parsed or stored twice
    mb.folders["INBOX"] = (8, mb.folders["INBOX"][1])
    r = poll(conn, cfg, mailbox=mb)
    assert r["fetched"]["INBOX"] == 1 and r["processed"] == 0 and n_rows(conn, "listings") == 1


def test_later_alert_updates_the_listing(conn, cfg, clock):
    mb = box("lbc_alert_multi")
    poll(conn, cfg, mailbox=mb, now_fn=clock)
    first = listing(conn, "leboncoin", "2900000001")
    mb.folders["INBOX"][1][2] = raw("lbc_alert_update")
    r = poll(conn, cfg, mailbox=mb, now_fn=clock)
    a = listing(conn, "leboncoin", "2900000001")
    assert a["rent_cc"] == 1190.0 and (a["surface"], a["city"]) == (65.0, "Trappes")      # absent fields are kept
    assert a["last_seen_at"] > first["last_seen_at"] and a["first_seen_at"] == first["first_seen_at"]
    assert r["listings"]["leboncoin"]["n_changed"] == 1
    prices = [h["new_value"] for h in conn.execute(
        "SELECT new_value FROM listing_history WHERE listing_id=? AND field='rent_cc' ORDER BY id", (a["id"],))]
    assert prices == ["1250.0", "1190.0"]


# ---- never removed -------------------------------------------------------------------------------
def test_mail_listings_are_never_marked_missing_or_removed(conn, cfg, clock):
    mb = box("lbc_alert_multi", "seloger_alert")
    poll(conn, cfg, mailbox=mb, now_fn=clock)
    for _ in range(5):                                    # later runs that do not see the listings
        r = poll(conn, cfg, mailbox=mb, now_fn=clock)
        assert all(run["status"] == "ok" and run["search_complete"] == 0 and run["n_missing"] == 0
                   and run["n_removed"] == 0 for run in r["runs"])
    assert {(l["source"], l["status"], l["miss_count"]) for l in conn.execute("SELECT * FROM listings")} == \
        {("leboncoin", "active", 0), ("seloger", "active", 0)}
    # even a run wrongly flagged complete cannot remove them: the state machine refuses the mail sources
    for run in r["runs"]:
        conn.execute("UPDATE runs SET search_complete=1 WHERE id=?", (run["id"],))
        counts = apply_removals(conn, run["id"], clock(), check_fn=None, absent_after=1)
        assert counts == {"missing": 0, "removed": 0, "checks": 0}
    assert {l["status"] for l in conn.execute("SELECT status FROM listings")} == {"active"}
    assert not conn.execute("SELECT 1 FROM listing_history WHERE field='status' AND new_value != '\"active\"'").fetchone()


def test_other_sources_do_not_touch_mail_listings(conn, cfg, clock):
    from appart.collect import run_source
    from conftest import FakeClient
    poll(conn, cfg, mailbox=box("lbc_alert_multi"), now_fn=clock)
    src = FakeSource(cfg)
    src.listings = {"A": record()}
    run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    src.listings = {}
    for _ in range(4):
        run_source(conn, cfg, src, FakeClient(), now_fn=clock)
    assert listing(conn, "fake", "A")["status"] == "removed"
    assert {l["status"] for l in conn.execute("SELECT status FROM listings WHERE source='leboncoin'")} == {"active"}


# ---- alerts that cannot be parsed are loud ---------------------------------------------------------
def test_unparsed_alert_is_reported(conn, cfg, capsys, monkeypatch):
    r = poll(conn, cfg, mailbox=box("lbc_alert_opaque", "lbc_spoofed", "seloger_alert"))
    assert r["unparsed_alerts"] == {"leboncoin": 2}
    m = conn.execute("SELECT * FROM mail_messages WHERE uid=1").fetchone()
    assert (m["kind"], m["n_listings"]) == ("lbc_alert", 0) and "no leboncoin ad link recognised" in m["error"]
    spoofed = conn.execute("SELECT * FROM mail_messages WHERE uid=2").fetchone()
    assert spoofed["n_listings"] == 0 and "not authenticated" in spoofed["error"]
    assert listing(conn, "leboncoin", "2900000099") is None
    run = next(x for x in r["runs"] if x["source"] == "leboncoin")
    assert run["status"] == "ok" and "2 alert e-mail(s) without any listing recognised" in run["error"]
    st = mail_status(conn)
    assert st["unparsed_alerts_total"] == 2 and {u["id"] for u in st["unparsed_alerts"]} == {1, 2}
    assert st["kinds"]["seloger_alert"]["stored"] == 1
    # `status` says it
    from appart import cli
    monkeypatch.setattr(cli, "load_config", lambda path=None: cfg)
    monkeypatch.setattr(cli, "_jinka_token_line", lambda cfg: "n/a")
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "PROBLEM    2 alert e-mail(s) in which NO listing was recognised" in out
    assert "#1 lbc_alert" in out and "Nouvelle annonce pour votre recherche" in out


def test_broken_message_does_not_stop_the_others(conn, cfg, monkeypatch):
    real = mail.parse_report

    def flaky(kind, msg):
        if kind == "lbc_alert":
            raise ValueError("unexpected layout")
        return real(kind, msg)
    monkeypatch.setattr(mail, "parse_report", flaky)
    r = poll(conn, cfg, mailbox=box("lbc_alert_multi", "seloger_alert"))
    assert r["parse_errors"] == 1 and listing(conn, "seloger", "245000001") is not None
    m = conn.execute("SELECT * FROM mail_messages WHERE uid=1").fetchone()
    assert (m["kind"], m["n_listings"], m["error"]) == ("lbc_alert", 0, "ValueError: unexpected layout")
    assert mail_status(conn)["unparsed_alerts_total"] == 1


# ---- reparse -------------------------------------------------------------------------------------
def test_reparse_with_a_better_parser(conn, cfg, clock, monkeypatch):
    mb = box("lbc_alert_opaque", "seloger_alert")
    poll(conn, cfg, mailbox=mb, now_fn=clock)
    fetched_at = conn.execute("SELECT fetched_at FROM mail_messages WHERE uid=1").fetchone()[0]
    seloger_before = tuple(listing(conn, "seloger", "245000001"))
    history_before = n_rows(conn, "listing_history")

    def better(msg):                                     # a site parser written once a sample exists
        return ParseResult([ListingDraft("leboncoin", "2900000050", "https://www.leboncoin.fr/ad/locations/2900000050",
                                         title="Appartement 3 pièces", price=1200.0, city="Trappes",
                                         postal_code="78190")])
    monkeypatch.setitem(mail.PARSERS, "lbc_alert", better)
    r = poll(conn, cfg, reparse=True, now_fn=clock)
    assert r["fetched"] == {} and r["processed"] == 2 and r["listings"]["leboncoin"]["n_new"] == 1
    new = listing(conn, "leboncoin", "2900000050")
    assert new["first_seen_at"] == fetched_at and new["rent_cc"] == 1200.0
    assert conn.execute("SELECT n_listings, n_stored, error FROM mail_messages WHERE uid=1").fetchone()[:] == (1, 1, None)
    assert mail_status(conn)["unparsed_alerts_total"] == 0
    # listings whose e-mails say nothing new are left exactly as they were (last_seen_at included)
    assert tuple(listing(conn, "seloger", "245000001")) == seloger_before
    assert n_rows(conn, "listing_history") == history_before + 2          # status + rent of the new listing only
    poll(conn, cfg, reparse=True, now_fn=clock)
    assert n_rows(conn, "listing_history") == history_before + 2 and n_rows(conn, "listings") == 2


def test_parser_version_bump_retries_unparsed_alerts(conn, cfg, monkeypatch):
    mb = box("lbc_alert_opaque")
    poll(conn, cfg, mailbox=mb)
    assert poll(conn, cfg, mailbox=mb)["processed"] == 0
    monkeypatch.setattr(mail, "PARSER_VERSION", mail.PARSER_VERSION + 1)
    assert poll(conn, cfg, mailbox=mb)["processed"] == 1


# ---- collect integration -------------------------------------------------------------------------
def test_collect_runs_mail_and_isolates_failures(cfg, monkeypatch):
    from appart import collect as collect_mod
    from appart.db import connect

    class Src(FakeSource):
        def __init__(self, cfg):
            super().__init__(cfg)
            self.listings = {"A": record()}

    class Broken(FakeSource):
        name = "broken"

        def __init__(self, cfg):
            raise RuntimeError("source cannot even start")

    monkeypatch.setattr(collect_mod, "SOURCES", {"fake": Src, "broken": Broken})
    monkeypatch.setattr(collect_mod, "make_client", lambda cfg, save=None: object())
    calls = []

    def bad_poll(conn, cfg):
        calls.append("poll")
        raise RuntimeError("mailbox exploded")
    monkeypatch.setattr(mail, "poll", bad_poll)
    cfg.raw["collect"]["sources"] = ["broken", "fake", "mail"]
    assert collect_mod.collect(cfg) == 0                  # the mail failure and the broken source are contained
    assert calls == ["poll"]
    conn = connect(cfg.db_path)
    assert listing(conn, "fake", "A")["status"] == "active"
    # and a working poll is one more source of the run (here: mailbox unreachable -> failed runs, no exception)
    monkeypatch.undo()
    monkeypatch.setattr(collect_mod, "SOURCES", {"fake": Src})
    monkeypatch.setattr(collect_mod, "make_client", lambda cfg, save=None: object())
    cfg.raw["collect"]["sources"] = ["fake", "mail"]
    assert collect_mod.collect(cfg) == 0
    assert {r["source"]: r["status"] for r in conn.execute("SELECT * FROM runs ORDER BY id")} == \
        {"fake": "ok", "leboncoin": "failed", "seloger": "failed"}
    assert collect_mod.collect(cfg, only="mail") == 1
    conn.close()


# ---- sender authentication ------------------------------------------------------------------------
@pytest.mark.parametrize("headers, domain, failed", [
    ({"Authentication-Results": "mx.example.invalid; spf=pass smtp.mailfrom=bounce.leboncoin.fr"}, "leboncoin.fr", False),
    ({"Authentication-Results": "mx.example.invalid; spf=pass smtp.mailfrom=bounces@esp.invalid"}, "leboncoin.fr", True),
    ({"Authentication-Results": "mx.example.invalid; spf=pass smtp.mailfrom=esp.invalid",
      "X-Spam-Status": "No, score=-0.6 tests=DKIM_SIGNED,DKIM_VALID, DKIM_VALID_AU,DMARC_PASS,SPF_PASS"}, "seloger.com", False),
    ({"Authentication-Results": "mx.example.invalid; dkim=pass header.d=news.seloger.com; spf=fail"}, "seloger.com", False),
    ({"Authentication-Results": "mx.example.invalid; dkim=pass header.d=seloger.com.evil.invalid"}, "seloger.com", True),
    ({"Authentication-Results": "mx.example.invalid; dkim=fail header.d=leboncoin.fr; spf=softfail"}, "leboncoin.fr", True),
    ({}, "leboncoin.fr", False),                                   # the server gives no verdict: nothing to go on
    # a header of another server (possibly written by the sender) is not trusted
    ({"Authentication-Results": "other.invalid; dkim=pass header.d=leboncoin.fr"}, "leboncoin.fr", False),
])
def test_sender_authentication(headers, domain, failed):
    m = email.message.EmailMessage()
    for k, v in headers.items():
        m[k] = v
    auth = mail.auth_of(m, "mx.example.invalid")
    assert mail.auth_failed(auth, domain) is failed
    if "other.invalid" in str(headers):
        assert auth is None


def test_reparse_of_one_site_touches_only_its_alerts(conn, cfg):
    """`mail --reparse --site pap`: after the PAP parser changed, the e-mails of the other sites are not read again
    (a full reparse writes again, on their listings, the rent each old e-mail quoted)."""
    box = FakeMailbox({"INBOX": (1, {1: raw("pap_alert_real"), 2: raw("lbc_alert_multi")})})
    mail.poll(conn, cfg, mailbox=box)
    conn.execute("UPDATE listings SET title='Votre recherche sur pap.fr' WHERE source='pap'")
    conn.execute("UPDATE listings SET rent_cc=999 WHERE source='leboncoin'")
    conn.execute("UPDATE mail_messages SET parser_version=1")
    conn.commit()
    r = mail.poll(conn, cfg, reparse=True, site="pap")
    assert r["processed"] == 1 and r["kinds"] == {"pap_alert": 1} and [x["source"] for x in r["runs"]] == ["pap"]
    assert conn.execute("SELECT title FROM listings WHERE source='pap'").fetchone()[0] == "Appartement 4 pièces 90 m²"
    assert {x[0] for x in conn.execute("SELECT rent_cc FROM listings WHERE source='leboncoin'")} == {999.0}
    assert sorted(x[0] for x in conn.execute("SELECT parser_version FROM mail_messages")) == [1, mail.PARSER_VERSION]


# ---- credentials (docs/ARCHITECTURE.md §7.3) -----------------------------------------------------
class LoginImap:
    """Records the credentials given to LOGIN (only in memory, for the assertion)."""

    def __init__(self):
        self.login_args = None

    def login(self, user, password):
        self.login_args = (user, password)
        return "OK", [b"done"]

    def logout(self):
        pass


@pytest.fixture
def no_imap_env(monkeypatch):
    for v in ("AFFUT_IMAP_USER", "AFFUT_IMAP_PASSWORD"):
        monkeypatch.delenv(v, raising=False)
    mail._warned_env_file.clear()


def _mail_cfg(cfg, **over):
    from copy import deepcopy
    from appart.config import Config
    raw = deepcopy(cfg.raw)
    raw["mail"] = {k: v for k, v in {**raw["mail"], **over}.items() if v is not None}
    return Config(raw=raw, base=cfg.base)


def test_credentials_come_from_the_documented_variables(cfg, monkeypatch, no_imap_env):
    monkeypatch.setenv("AFFUT_IMAP_USER", "alerts@example.org")
    monkeypatch.setenv("AFFUT_IMAP_PASSWORD", "pw-from-env")
    fake = LoginImap()
    mail.open_mailbox(_mail_cfg(cfg, env_file=None), factory=lambda host, port: fake)
    assert fake.login_args == ("alerts@example.org", "pw-from-env")


def test_the_deploy_environment_is_read_when_there_is_one(cfg, tmp_path, no_imap_env):
    from appart import deploy
    from appart.config import Config
    d = deploy.from_doc({"schema": 1}, tmp_path, env={"AFFUT_IMAP_USER": "bruno@example.org",
                                                      "AFFUT_IMAP_PASSWORD": "pw-of-the-deploy"})
    c = _mail_cfg(cfg, env_file=None)
    fake = LoginImap()
    mail.open_mailbox(Config(raw=c.raw, base=c.base, deploy=d), factory=lambda host, port: fake)
    assert fake.login_args == ("bruno@example.org", "pw-of-the-deploy")


def test_environment_overrides_the_env_file_variable_by_variable(cfg, tmp_path, monkeypatch, no_imap_env, caplog):
    f = tmp_path / "imap.env"
    f.write_text("IMAP_USER=file-user@example.org\nIMAP_PASSWORD='pw-from-file'\n", encoding="utf-8")
    monkeypatch.setenv("AFFUT_IMAP_PASSWORD", "pw-from-env")
    fake = LoginImap()
    with caplog.at_level("WARNING", logger="appart.mail"):
        mail.open_mailbox(_mail_cfg(cfg, env_file=str(f)), factory=lambda host, port: fake)
    assert fake.login_args == ("file-user@example.org", "pw-from-env")
    assert any("env_file is deprecated" in r.getMessage() for r in caplog.records)
    assert not any("pw-from" in r.getMessage() or "file-user" in r.getMessage() for r in caplog.records)
    # both variables set: the file is not even read (it may be gone)
    monkeypatch.setenv("AFFUT_IMAP_USER", "env-user@example.org")
    f.unlink()
    mail.open_mailbox(_mail_cfg(cfg, env_file=str(f)), factory=lambda host, port: fake)
    assert fake.login_args == ("env-user@example.org", "pw-from-env")


def test_env_file_alone_is_still_accepted(cfg, tmp_path, no_imap_env, caplog):
    f = tmp_path / "imap.env"
    f.write_text("export AFFUT_IMAP_USER=alerts@example.org\nAFFUT_IMAP_PASSWORD=pw-file\n", encoding="utf-8")
    fake = LoginImap()
    with caplog.at_level("WARNING", logger="appart.mail"):
        mail.open_mailbox(_mail_cfg(cfg, env_file=str(f)), factory=lambda host, port: fake)
    assert fake.login_args == ("alerts@example.org", "pw-file")
    assert any("deprecated" in r.getMessage() for r in caplog.records)


def test_no_default_credentials_file(cfg, no_imap_env):
    assert "env_file" not in mail.mail_conf(_mail_cfg(cfg, env_file=None))
    with pytest.raises(MailError) as e:
        mail.open_mailbox(_mail_cfg(cfg, env_file=None), factory=lambda host, port: LoginImap())
    assert "AFFUT_IMAP_USER" in str(e.value) and "AFFUT_IMAP_PASSWORD" in str(e.value)


def test_mailbox_defaults_have_one_source(cfg):
    from copy import deepcopy
    from appart import deploy
    from appart.config import Config
    raw = deepcopy(cfg.raw)
    raw["mail"] = {"host": "imap.invalid"}
    conf = mail.mail_conf(Config(raw=raw, base=cfg.base))
    assert {k: conf[k] for k in deploy.MAIL_DEFAULTS} == deploy.MAIL_DEFAULTS
    d = deploy.from_doc({"schema": 1, "sources": {"enabled": ["mail"], "mail": {"host": "imap.invalid"}}}, env={})
    assert {k: d.raw["sources"]["mail"][k] for k in deploy.MAIL_DEFAULTS} == deploy.MAIL_DEFAULTS


def test_mask_user():
    assert mail.mask_user("alerts@example.org") == "a***@example.org"
    assert mail.mask_user("alice") == "a***"
    assert mail.mask_user(None) == "-"


# ---- mail check: a fake IMAP server on the loopback, real imaplib --------------------------------
class FakeImapServer:
    """A minimal IMAP4rev1 server: every command line is recorded; only the read-only commands are answered
    (CAPABILITY, which imaplib sends by itself, on connect or after LOGIN, and the five of the poller), anything else
    gets BAD.
    Folders: {name: {uid: raw message}}."""

    def __init__(self, folders, refuse_login=False):
        import socketserver
        import threading
        self.folders, self.refuse_login, self.commands = folders, refuse_login, []
        server = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                w = self.wfile.write
                w(b"* OK [CAPABILITY IMAP4rev1] fake server ready\r\n")
                box = None
                while True:
                    line = self.rfile.readline()
                    if not line:
                        return
                    tag, _, rest = line.decode().rstrip("\r\n").partition(" ")
                    parts = rest.split(" ")
                    cmd = parts[0].upper() + (" " + parts[1].upper() if parts[0].upper() == "UID" else "")
                    server.commands.append((cmd, rest))
                    if cmd == "CAPABILITY":
                        w(f"* CAPABILITY IMAP4rev1\r\n{tag} OK done\r\n".encode())
                    elif cmd == "LOGIN":
                        w(f"{tag} {'NO [AUTHENTICATIONFAILED] invalid' if server.refuse_login else 'OK done'}\r\n"
                          .encode())
                    elif cmd == "EXAMINE":
                        box = parts[1].strip('"')
                        if box in server.folders:
                            w(f"* {len(server.folders[box])} EXISTS\r\n* OK [UIDVALIDITY 7] ok\r\n"
                              f"{tag} OK [READ-ONLY] done\r\n".encode())
                        else:
                            w(f"{tag} NO no such mailbox\r\n".encode())
                    elif cmd == "UID SEARCH":
                        w(f"* SEARCH {' '.join(str(u) for u in server.folders[box])}\r\n{tag} OK done\r\n".encode())
                    elif cmd == "UID FETCH" and parts[3] == "(BODY.PEEK[])":
                        uid = int(parts[2])
                        body = server.folders[box][uid]
                        w(b"* 1 FETCH (UID %d BODY[] {%d}\r\n" % (uid, len(body)) + body + b")\r\n"
                          + f"{tag} OK done\r\n".encode())
                    elif cmd == "LOGOUT":
                        w(f"* BYE bye\r\n{tag} OK done\r\n".encode())
                        return
                    else:
                        w(f"{tag} BAD not allowed here\r\n".encode())

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def factory(self, host, port):
        import imaplib
        return imaplib.IMAP4("127.0.0.1", self.port, timeout=5)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _authenticated(name: str, authserv="mx.example.org") -> bytes:
    return f"Authentication-Results: {authserv}; dkim=pass header.d=example\r\n".encode() + raw(name)


def test_mail_check_is_read_only_and_reports_what_it_sees(cfg, tmp_path, monkeypatch, no_imap_env):
    monkeypatch.setenv("AFFUT_IMAP_USER", "alerts@example.org")
    monkeypatch.setenv("AFFUT_IMAP_PASSWORD", "pw-Never-Printed-42")
    srv = FakeImapServer({"INBOX": {3: _authenticated("lbc_alert_multi"), 4: _authenticated("seloger_alert"),
                                    5: _authenticated("lbc_verification"), 6: raw("other")}})
    c = _mail_cfg(cfg, env_file=None, folders=["INBOX"], sites=["leboncoin", "seloger", "pap"], authserv_id=None)
    lines: list[str] = []
    try:
        code = mail.check(c, factory=srv.factory, out=lines.append)
    finally:
        srv.close()
    out = "\n".join(lines)
    assert code == 0, out
    names = [cmd for cmd, _ in srv.commands]
    # CAPABILITY, once, sent by imaplib itself: on connect, before LOGIN, up to Python 3.14; from 3.15 it reads the
    # greeting's "[CAPABILITY ...]" instead and asks again right after LOGIN (the server's OK carries no list)
    assert names.count("CAPABILITY") == 1 and names.index("CAPABILITY") in (0, names.index("LOGIN") + 1)
    assert set(names) - {"CAPABILITY"} == {"LOGIN", "EXAMINE", "UID SEARCH", "UID FETCH", "LOGOUT"}
    assert all(rest.endswith("(BODY.PEEK[])") for cmd, rest in srv.commands if cmd == "UID FETCH")
    assert names.count("UID FETCH") == 4 and names[-1] == "LOGOUT"
    # nothing written: no mail folder, no database
    assert not Path(c.raw["mail"]["dir"]).exists() and not Path(c.raw["paths"]["db"]).exists()
    assert "INBOX        4 messages" in out
    assert "mx.example.org (3 messages)" in out and 'authserv_id = "mx.example.org"' in out
    assert "leboncoin    1 alerts recognised" in out and "seloger      1 alerts recognised" in out
    assert "pap          no alert received: check the alert on the site" in out
    assert "verification: 1 message(s)" in out and "own mail client" in out
    for kind in ("lbc_alert", "seloger_alert", "verification", "other"):
        assert kind in out
    assert "pw-Never-Printed-42" not in out and "alerts@example.org" not in out and "a***@example.org" in out


def test_mail_check_exit_1_when_the_connection_fails(cfg, monkeypatch, no_imap_env):
    monkeypatch.setenv("AFFUT_IMAP_USER", "alerts@example.org")
    monkeypatch.setenv("AFFUT_IMAP_PASSWORD", "pw-Never-Printed-42")
    srv = FakeImapServer({"INBOX": {}}, refuse_login=True)
    lines: list[str] = []
    try:
        code = mail.check(_mail_cfg(cfg, env_file=None, folders=["INBOX"]), factory=srv.factory, out=lines.append)
    finally:
        srv.close()
    out = "\n".join(lines)
    assert code == 1 and "connection failed" in out
    assert "pw-Never-Printed-42" not in out and "alerts@example.org" not in out
    # no credentials at all: exit 1, the variables are named
    monkeypatch.delenv("AFFUT_IMAP_PASSWORD")
    lines.clear()
    assert mail.check(_mail_cfg(cfg, env_file=None), out=lines.append) == 1
    assert "AFFUT_IMAP_PASSWORD not set" in "\n".join(lines)


def test_mail_check_exit_1_when_a_folder_cannot_be_opened(cfg, monkeypatch, no_imap_env):
    monkeypatch.setenv("AFFUT_IMAP_USER", "alerts@example.org")
    monkeypatch.setenv("AFFUT_IMAP_PASSWORD", "pw")
    srv = FakeImapServer({"INBOX": {1: raw("other")}})
    lines: list[str] = []
    try:
        code = mail.check(_mail_cfg(cfg, env_file=None, folders=["INBOX", "Spam"]), factory=srv.factory,
                          out=lines.append)
    finally:
        srv.close()
    assert code == 1 and any(line.startswith("  Spam") and "ERROR" in line for line in lines)


def test_mail_check_in_buy_says_sales_are_read_not_skipped(cfg, monkeypatch, no_imap_env):
    c = _mail_cfg(cfg, env_file=None)
    monkeypatch.setattr(type(c), "deal", property(lambda self: "buy"), raising=False)
    lines: list[str] = []
    mail.check(c, out=lines.append)
    out = "\n".join(lines)
    assert "sale alerts are read with rules not validated yet" in out and "skipped" not in out
    from appart import deal
    assert deal.source_supported("mail", "buy")          # what the message says: collect reads sale alerts
