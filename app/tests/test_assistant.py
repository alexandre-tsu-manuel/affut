"""The conversation with the assistant (docs/ARCHITECTURE.md §14): the queue (appart/assistant.py), the command line in
attached and spawned mode (appart/assistantcli.py) with a fake agent (tests/fake_agent.py), and the refusals of
spawned mode. No model and no agent CLI is ever called."""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest

from appart import assistant as q
from appart import assistantcli, deploy, setupcli

APP = Path(__file__).resolve().parents[1]
REPO = APP.parent
FAKE = Path(__file__).resolve().parent / "fake_agent.py"
SERVICE_TOKEN = "afs_" + "S" * 43


def _schema():
    spec = importlib.util.spec_from_file_location("dash_schema_assistant", REPO / "web" / "dash" / "schema.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


schema = _schema()


def install(tmp: Path, assistant: str = "enabled = true\n", public_url: str = "http://localhost:8767/") -> Path:
    """An affut.toml and a migrated dashboard.db in `tmp`; returns the config path."""
    tmp.mkdir(parents=True, exist_ok=True)
    cfg = tmp / "affut.toml"
    cfg.write_text(f'schema = 1\n[server]\npublic_url = "{public_url}"\n[paths]\nvar_dir = "{(tmp / "var").as_posix()}"\n'
                   f"[assistant]\n{assistant}", encoding="utf-8")
    d = deploy.load(cfg, env={})
    db = d.path("dashboard_db")
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    schema.migrate(conn, db, deploy=d)
    conn.close()
    return cfg


def connect(cfg: Path) -> sqlite3.Connection:
    d = deploy.load(cfg, env={})
    conn = sqlite3.connect(d.path("dashboard_db"), timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


@pytest.fixture
def db(tmp_path):
    conn = connect(install(tmp_path))
    yield conn
    conn.close()


def cli(cfg: Path, *args, stdin: str | None = None, env: dict | None = None, timeout: int = 60):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("AFFUT_", "APPART_"))}
    e.update(env or {})
    r = subprocess.run([sys.executable, "-m", "appart", "--config", str(cfg), "assistant", *args], cwd=APP,
                       input=stdin, capture_output=True, text=True, timeout=timeout, env=e)
    try:
        doc = json.loads(r.stdout) if r.stdout.strip().startswith("{") else None
    except ValueError:
        doc = None
    return r, doc


def states(conn) -> dict:
    return {r["id"]: r["state"] for r in conn.execute("SELECT id, state FROM assistant_messages WHERE role = 'user'")}


def answers(conn, msg_id) -> list[str]:
    return [r["body"] for r in conn.execute("SELECT body FROM assistant_messages WHERE role = 'assistant' AND "
                                            "reply_to = ?", (msg_id,))]


# ------------------------------------------------------------------------------------------------ the queue
def test_round_trip_and_never_two_answers(db):
    m = q.post(db, "p1", "  Bonjour\r\nnous cherchons\x07 un 3 pièces  ")
    assert m["state"] == "pending" and m["text"] == "Bonjour\nnous cherchons un 3 pièces"
    w1, w2 = q.register(db, "attached"), q.register(db, "attached")
    got = q.take(db, w1)
    assert got["message"]["id"] == m["id"] and got["message"]["state"] == "taken" and got["context"] == []
    assert q.take(db, w2) is None                                   # taken once
    with pytest.raises(q.QueueError) as e:
        q.answer(db, w2, m["id"], "moi aussi")
    assert e.value.code == "not_yours"
    q.progress(db, w1, m["id"], "Je regarde…")
    out = q.answer(db, w1, m["id"], "Voici.")
    assert out["role"] == "assistant" and out["reply_to"] == m["id"]
    with pytest.raises(q.QueueError) as e:
        q.answer(db, w1, m["id"], "encore")
    assert e.value.code == "closed"
    assert states(db) == {m["id"]: "answered"} and answers(db, m["id"]) == ["Voici."]
    # the next message carries the conversation before it
    m2 = q.post(db, "p1", "Et ensuite ?")
    got = q.take(db, w2)
    assert got["message"]["id"] == m2["id"]
    assert [c["role"] for c in got["context"]] == ["user", "assistant"]      # progress lines are not context


def test_lease_runs_out_back_to_pending_and_late_answer(db):
    t0 = q.now_utc()
    m = q.post(db, "p1", "Bonjour", now=t0)
    w1, w2 = q.register(db, "attached", now=t0), q.register(db, "attached", now=t0)
    assert q.take(db, w1, now=t0)["message"]["id"] == m["id"]
    later = t0 + timedelta(seconds=q.LEASE_S + 1)
    assert q.requeue_expired(db, now=later) == [m["id"]] and states(db)[m["id"]] == "pending"
    # nobody took it since: its first worker may still answer (no work is lost)
    q.answer(db, w1, m["id"], "En retard mais là.", now=later)
    assert states(db)[m["id"]] == "answered"
    # taken again by someone else after the lease: the first worker's answer is refused
    m2 = q.post(db, "p1", "Deuxième", now=later)
    q.take(db, w1, now=later)
    much_later = later + timedelta(seconds=q.LEASE_S + 1)
    assert q.take(db, w2, now=much_later)["message"]["id"] == m2["id"]
    with pytest.raises(q.QueueError) as e:
        q.answer(db, w1, m2["id"], "trop tard", now=much_later)
    assert e.value.code == "not_yours"
    q.answer(db, w2, m2["id"], "ok", now=much_later)
    assert answers(db, m2["id"]) == ["ok"]


def test_heartbeat_and_progress_extend_the_lease(db):
    t0 = q.now_utc()
    m = q.post(db, "p1", "Long travail", now=t0)
    w = q.register(db, "attached", now=t0)
    q.take(db, w, now=t0)
    t1 = t0 + timedelta(seconds=q.LEASE_S - 10)
    assert q.heartbeat(db, w, now=t1)
    t2 = t1 + timedelta(seconds=q.LEASE_S - 10)
    q.progress(db, w, m["id"], "encore un peu", now=t2)
    assert q.requeue_expired(db, now=t2 + timedelta(seconds=q.LEASE_S - 10)) == []
    assert states(db)[m["id"]] == "taken"


def test_failed_after_max_attempts_with_a_notice(db):
    t = q.now_utc()
    m = q.post(db, "p1", "Personne ne répond", now=t)
    for i in range(q.MAX_ATTEMPTS):
        w = q.register(db, "attached", now=t)
        assert q.take(db, w, now=t)["message"]["attempts"] == i + 1
        t += timedelta(seconds=q.LEASE_S + 1)
    q.requeue_expired(db, now=t)
    assert states(db)[m["id"]] == "failed"
    notice = db.execute("SELECT body FROM assistant_messages WHERE role = 'notice' AND reply_to = ?",
                        (m["id"],)).fetchone()["body"]
    assert "essais" in notice


def test_stop_returns_messages_and_a_stopped_worker_takes_nothing(db):
    m = q.post(db, "p1", "Bonjour")
    w = q.register(db, "attached")
    q.take(db, w)
    assert q.stop(db, w) == 1 and states(db)[m["id"]] == "pending"
    with pytest.raises(q.QueueError) as e:
        q.take(db, w)
    assert e.value.code == "unknown"
    assert not q.heartbeat(db, w)


def test_cancel(db):
    m = q.post(db, "p1", "Annule-moi")
    w = q.register(db, "attached")
    q.take(db, w)
    assert q.cancel(db, m["id"])["state"] == "cancelled"
    for fn in (lambda: q.answer(db, w, m["id"], "x"), lambda: q.progress(db, w, m["id"], "x")):
        with pytest.raises(q.QueueError) as e:
            fn()
        assert e.value.code == "cancelled"
    with pytest.raises(q.QueueError) as e:
        q.cancel(db, m["id"])
    assert e.value.code == "closed"
    with pytest.raises(q.QueueError) as e:
        q.cancel(db, 999)
    assert e.value.code == "unknown"
    assert q.take(db, w) is None                                    # a cancelled message is never handed out


def test_limits(db):
    for bad, code in (("", "empty"), ("   \n ", "empty"), ("x" * (q.MAX_USER_CHARS + 1), "too_long"), (42, "invalid")):
        with pytest.raises(q.QueueError) as e:
            q.post(db, "p1", bad)
        assert e.value.code == code
    for i in range(q.MAX_OPEN):
        q.post(db, "p1", f"m{i}")
    with pytest.raises(q.QueueError) as e:
        q.post(db, "p1", "un de trop")
    assert e.value.code == "busy"
    w = q.register(db, "attached")
    with pytest.raises(q.QueueError) as e:
        q.answer(db, w, 1, "x" * (q.MAX_REPLY_CHARS + 1))
    assert e.value.code == "too_long"


def test_rate_limit_per_hour(db):
    t = q.now_utc()
    w = q.register(db, "attached", now=t)
    for i in range(q.RATE_PER_HOUR):
        m = q.post(db, "p1", f"m{i}", now=t)
        q.take(db, w, now=t)
        q.answer(db, w, m["id"], "ok", now=t)
    with pytest.raises(q.QueueError) as e:
        q.post(db, "p1", "encore", now=t)
    assert e.value.code == "rate_limited"
    q.post(db, "p1", "une heure plus tard", now=t + timedelta(hours=1, seconds=1))


def test_presence(db):
    t = q.now_utc()
    assert q.presence(db, now=t)["connected"] is False
    w = q.register(db, "attached", "session de test", now=t)
    p = q.presence(db, now=t)
    assert p["connected"] and p["mode"] == "attached" and p["label"] == "session de test"
    later = t + timedelta(seconds=q.PRESENCE_S + 1)
    assert q.presence(db, now=later)["connected"] is False
    # silent while it works on a message whose lease runs: still connected, and the page knows which message
    m = q.post(db, "p1", "travail", now=later)
    q.take(db, w, now=later)
    p = q.presence(db, now=later + timedelta(seconds=q.PRESENCE_S + 1))
    assert p["connected"] and p["working_on"] == m["id"]
    q.stop(db, w, now=later)
    assert q.presence(db, now=later)["connected"] is False


def test_concurrent_workers_take_each_message_once(tmp_path):
    cfg = install(tmp_path)
    conn = connect(cfg)
    ids = [q.post(conn, "p1", f"m{i}")["id"] for i in range(q.MAX_OPEN)]
    got: list[int] = []
    lock = threading.Lock()

    def run():
        c = connect(cfg)
        w = q.register(c, "attached")
        while True:
            x = q.take(c, w)
            if x is None:
                break
            q.answer(c, w, x["message"]["id"], "ok")
            with lock:
                got.append(x["message"]["id"])
        c.close()
    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(got) == ids
    assert all(len(answers(conn, i)) == 1 for i in ids)
    conn.close()


# ------------------------------------------------------------------------------------------------ configuration
def test_enabled_by_settings_over_config(tmp_path):
    d = deploy.load(install(tmp_path, "enabled = false\n"), env={})
    assert q.effective_enabled(d, None) == (False, "default")
    assert q.effective_enabled(d, {"assistant": {"enabled": True}}) == (True, "settings")
    d = deploy.load(install(tmp_path / "b", "enabled = true\n"), env={})
    assert q.effective_enabled(d, {"assistant": {"enabled": None}}) == (True, "config")
    assert q.effective_enabled(d, {"assistant": {"enabled": False}}) == (False, "settings")


@pytest.mark.parametrize("assistant, url, env, refused", [
    ("enabled = true\n", "https://homes.example.org/", {}, "no [assistant] command"),
    ('command = "agent"\n', "http://localhost:8767/", {}, "not https"),
    ('command = "agent"\n', "https://homes.example.org/", {"AFFUT_AUTH_MODE": "none"}, "demo"),
    ('command = "agent"\nallow_insecure = true\n', "http://localhost:8767/", {"AFFUT_AUTH_MODE": "none"}, None),
    ('command = "agent"\n', "https://homes.example.org/", {}, None),
])
def test_spawn_refusal(tmp_path, assistant, url, env, refused):
    d = deploy.load(install(tmp_path, assistant, url), env=env)
    why = q.spawn_refusal(d)
    assert (why is None) if refused is None else (refused in why)


# ------------------------------------------------------------------------------------------------ attached mode, CLI
def test_cli_round_trip_with_the_fake_agent(tmp_path):
    cfg = install(tmp_path)
    conn = connect(cfg)
    m = q.post(conn, "p1", "Bonjour, nous louons à deux")
    e = {k: v for k, v in os.environ.items() if not k.startswith(("AFFUT_", "APPART_"))}
    r = subprocess.run([sys.executable, str(FAKE), "attached", "--config", str(cfg), "--say", "--timeout", "20"],
                       cwd=APP, capture_output=True, text=True, timeout=120, env=e)
    assert r.returncode == 0, r.stderr
    assert states(conn)[m["id"]] == "answered"
    assert "Vous avez écrit : « Bonjour, nous louons à deux »" in answers(conn, m["id"])[0]
    roles = [x["role"] for x in q.history(conn)]
    assert roles == ["user", "progress", "assistant"]
    assert q.presence(conn)["connected"] is False                    # `assistant done`: away at once
    conn.close()


def test_cli_wait_keepalive_new_worker_and_status(tmp_path):
    cfg = install(tmp_path)
    r, doc = cli(cfg, "wait", "--timeout", "1")
    assert r.returncode == 0 and doc["type"] == "keepalive" and doc["enabled"] is True
    wid = doc["worker"]
    assert wid.startswith("aw_")
    r, doc = cli(cfg, "wait", "--worker", wid, "--timeout", "1")
    assert doc["worker"] == wid                                      # the same session
    r, doc = cli(cfg, "status", "--json")
    assert doc["enabled"] is True and doc["presence"]["connected"] is True and doc["presence"]["mode"] == "attached"
    cli(cfg, "done", "--worker", wid)
    r, doc = cli(cfg, "wait", "--worker", wid, "--timeout", "1")
    assert doc["worker"] != wid                                      # a stopped session is not resumed


def test_cli_wait_while_off_hands_out_nothing(tmp_path):
    cfg = install(tmp_path, "enabled = false\n")
    conn = connect(cfg)
    m = q.post(conn, "p1", "posté avant la désactivation")
    r, doc = cli(cfg, "wait", "--timeout", "2")
    assert doc["type"] == "keepalive" and doc["enabled"] is False and "OFF" in doc["note"]
    assert states(conn)[m["id"]] == "pending"
    conn.close()


def test_cli_wait_idle_stop(tmp_path):
    cfg = install(tmp_path)
    conn = connect(cfg)
    wid = q.register(conn, "attached", now=q.now_utc() - timedelta(minutes=5))
    r, doc = cli(cfg, "wait", "--worker", wid, "--timeout", "3", "--max-idle", "1")
    assert doc["type"] == "idle_stop"
    assert q.worker(conn, wid)["stopped_at"] is not None
    conn.close()


def test_cli_refusals_and_redaction(tmp_path):
    cfg = install(tmp_path)
    conn = connect(cfg)
    m = q.post(conn, "p1", "Bonjour")
    r, doc = cli(cfg, "wait", "--timeout", "5")
    wid = doc["worker"]
    assert doc["type"] == "message" and doc["message"]["id"] == m["id"] and str(m["id"]) in doc["how"]["answer"]
    r, doc = cli(cfg, "reply", "--worker", "aw_autre", "--to", str(m["id"]), "--text", "non")
    assert r.returncode == 3 and doc["error"] == "not_yours"
    r, doc = cli(cfg, "reply", "--worker", wid, "--to", "999", "--text", "non")
    assert r.returncode == 3 and doc["error"] == "unknown"
    # a secret never reaches the page: the server's token files and the environment's secrets are masked
    d = deploy.load(cfg, env={})
    (d.path("var_dir") / "service.token").write_text(SERVICE_TOKEN + "\n", encoding="utf-8")
    secret = "motdepasse-de-la-boite-42"
    r, doc = cli(cfg, "reply", "--worker", wid, "--to", str(m["id"]),
                 stdin=f"jeton {SERVICE_TOKEN} et {secret}", env={"AFFUT_IMAP_PASSWORD": secret})
    assert r.returncode == 0, r.stderr
    body = answers(conn, m["id"])[0]
    assert SERVICE_TOKEN not in body and secret not in body and "***" in body
    r, doc = cli(cfg, "reply", "--worker", wid, "--to", str(m["id"]), "--text", "deux fois")
    assert r.returncode == 3 and doc["error"] == "closed"
    conn.close()


def test_cli_refuses_before_the_first_start(tmp_path):
    cfg = tmp_path / "affut.toml"
    cfg.write_text(f'schema = 1\n[paths]\nvar_dir = "{(tmp_path / "var").as_posix()}"\n', encoding="utf-8")
    r, _ = cli(cfg, "wait", "--timeout", "1")
    assert r.returncode == 1 and "household database missing" in r.stderr


# ------------------------------------------------------------------------------------------------ spawned mode
def spawned_cfg(tmp: Path, extra: str = "", url: str = "https://homes.example.org/") -> Path:
    cmd = f"{sys.executable} {FAKE.as_posix()} spawned"
    return install(tmp, f'enabled = true\ncommand = "{cmd}"\ntimeout_seconds = 60\n{extra}', url)


def test_serve_once_answers_with_a_scrubbed_environment(tmp_path):
    cfg = spawned_cfg(tmp_path, 'pass_env = ["FAKE_AGENT_SHOW_ENV", "FAKE_AGENT_SAY"]\n')
    conn = connect(cfg)
    m = q.post(conn, "p1", "Que pensez-vous du budget ?")
    r, _ = cli(cfg, "serve", "--once", env={"FAKE_AGENT_SHOW_ENV": "AFFUT_IMAP_PASSWORD,AFFUT_ASSISTANT_MESSAGE",
                                            "FAKE_AGENT_SAY": "1", "AFFUT_IMAP_PASSWORD": "secret-de-test-123"})
    assert r.returncode == 0, r.stderr
    assert states(conn)[m["id"]] == "answered"
    body = answers(conn, m["id"])[0]
    assert "« Que pensez-vous du budget ? »" in body
    assert "AFFUT_IMAP_PASSWORD=absent" in body                     # not passed on (not in pass_env)
    assert f"AFFUT_ASSISTANT_MESSAGE={m['id']}" in body
    assert [x["role"] for x in q.history(conn)] == ["user", "progress", "assistant"]   # `assistant say` from the child
    assert q.presence(conn)["connected"] is False                    # the serve process left
    conn.close()


def test_serve_failure_gives_a_notice(tmp_path):
    cfg = spawned_cfg(tmp_path, 'pass_env = ["FAKE_AGENT_EXIT"]\n')
    conn = connect(cfg)
    m = q.post(conn, "p1", "Bonjour")
    r, _ = cli(cfg, "serve", "--once", env={"FAKE_AGENT_EXIT": "5"})
    assert r.returncode == 0 and "failing on purpose" in r.stderr
    assert states(conn)[m["id"]] == "failed"
    notice = q.history(conn)[-1]
    assert notice["role"] == "notice" and "code 5" in notice["text"]
    conn.close()


def run_in_thread(cfg: Path, conn, env: dict, monkeypatch, timeout: int | None = None):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    d = deploy.load(cfg)
    if timeout is not None:
        d.raw["assistant"]["timeout_seconds"] = timeout
    wid = q.register(conn, "spawned")
    got = q.take(conn, wid)
    out = {}

    def run():
        c2 = connect(cfg)                                            # a connection per thread
        try:
            out["r"] = assistantcli.run_one(d, c2, wid, got, log=lambda m: None)
        finally:
            c2.close()
    t = threading.Thread(target=run)
    t.start()
    return t, out, got["message"]["id"]


def test_serve_cancel_stops_the_command(tmp_path, monkeypatch):
    cfg = spawned_cfg(tmp_path, 'pass_env = ["FAKE_AGENT_SLEEP"]\n')
    conn = connect(cfg)
    q.post(conn, "p1", "Une longue question")
    t, out, mid = run_in_thread(cfg, conn, {"FAKE_AGENT_SLEEP": "30"}, monkeypatch)
    time.sleep(1.5)
    start = time.monotonic()
    q.cancel(conn, mid)
    t.join(20)
    assert out["r"] == "cancelled" and time.monotonic() - start < 10
    assert states(conn)[mid] == "cancelled" and answers(conn, mid) == []
    conn.close()


def test_serve_timeout_stops_the_command(tmp_path, monkeypatch):
    cfg = spawned_cfg(tmp_path, 'pass_env = ["FAKE_AGENT_SLEEP"]\n')
    conn = connect(cfg)
    q.post(conn, "p1", "Une question trop longue")
    t, out, mid = run_in_thread(cfg, conn, {"FAKE_AGENT_SLEEP": "30"}, monkeypatch, timeout=1)
    t.join(20)
    assert out["r"] == "timeout" and states(conn)[mid] == "failed"
    assert "délai" in q.history(conn)[-1]["text"]
    conn.close()


@pytest.mark.parametrize("extra, url, env, why", [
    ("", "http://localhost:8767/", {}, "not https"),
    ("", "https://homes.example.org/", {"AFFUT_AUTH_MODE": "none"}, "demo"),
])
def test_serve_refusals(tmp_path, extra, url, env, why):
    cfg = spawned_cfg(tmp_path, extra, url)
    conn = connect(cfg)
    m = q.post(conn, "p1", "Bonjour")
    r, _ = cli(cfg, "serve", "--once", env=env)
    assert r.returncode == 2 and why in r.stderr
    assert states(conn)[m["id"]] == "pending"                       # nothing was run
    conn.close()


def test_serve_without_command_refused(tmp_path):
    cfg = install(tmp_path, "enabled = true\n", "https://homes.example.org/")
    r, _ = cli(cfg, "serve", "--once")
    assert r.returncode == 2 and "no [assistant] command" in r.stderr


def test_serve_allow_insecure_override(tmp_path):
    cfg = spawned_cfg(tmp_path, "allow_insecure = true\n", "http://localhost:8767/")
    conn = connect(cfg)
    m = q.post(conn, "p1", "Bonjour")
    r, _ = cli(cfg, "serve", "--once", env={"AFFUT_AUTH_MODE": "none"})
    assert r.returncode == 0, r.stderr
    assert states(conn)[m["id"]] == "answered"
    conn.close()


def test_spawn_input_and_argv(tmp_path):
    d = deploy.load(spawned_cfg(tmp_path, ""), env={})
    got = {"message": {"id": 7, "created_at": "2026-11-26T10:00:00Z", "text": "Et le budget ?"},
           "context": [{"role": "user", "created_at": "t", "text": "Bonjour"},
                       {"role": "assistant", "created_at": "t", "text": "Bonjour !"}]}
    text = assistantcli.spawn_input("PROMPT", got)
    assert text.startswith("PROMPT") and text.index("Bonjour !") < text.index("Et le budget ?")
    assert "## The message to answer now (id 7" in text
    argv = assistantcli.spawn_argv(d, 'agent --system "{prompt_file}" --dir {criteria_dir}')
    assert argv == ["agent", "--system", str(REPO / "prompts" / "assistant.md"), "--dir", str(d.path("criteria_dir"))]


def test_language_reaches_the_agent_input(tmp_path):
    """The page language of the message (fr or en, French when unknown) is stated to the agent, attached or spawned."""
    cfg = install(tmp_path)
    conn = connect(cfg)
    q.post(conn, "p1", "Hello", lang="en")
    r, doc = cli(cfg, "wait", "--timeout", "5")
    assert r.returncode == 0 and doc["type"] == "message" and doc["message"]["lang"] == "en"
    assert doc["language"] == "The user's interface language is English (en): answer in English."
    got = {"message": doc["message"], "context": doc["context"]}
    assert "## Language\n\nThe user's interface language is English (en): answer in English." in assistantcli.spawn_input(
        "PROMPT", got)
    cli(cfg, "reply", "--worker", doc["worker"], "--to", str(doc["message"]["id"]), stdin="Hi")
    q.post(conn, "p1", "Bonjour", lang="fr")
    q.post(conn, "p1", "Hallo", lang="de")                           # unsupported: stored as unknown, French
    r, doc = cli(cfg, "wait", "--worker", doc["worker"], "--timeout", "5")
    assert doc["message"]["lang"] == "fr" and "(fr): answer in French" in doc["language"]
    assert q.post(conn, "p1", "x")["lang"] is None and q.norm_lang("EN-gb") == "en" and q.norm_lang("de") is None
    assert "(fr): answer in French" in q.language_note(None)
    conn.close()


def test_schema_gains_the_lang_column_on_an_old_database(tmp_path):
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.executescript(q.DDL.replace("    lang        TEXT,\n", ""))
    assert "lang" not in {r[1] for r in conn.execute("PRAGMA table_info(assistant_messages)")}
    q.ensure_schema(conn)
    q.ensure_schema(conn)
    assert "lang" in {r[1] for r in conn.execute("PRAGMA table_info(assistant_messages)")}
    conn.close()


# ------------------------------------------------------------------------------------------------ setup status
def test_setup_status_shows_the_assistant(tmp_path):
    cfg = install(tmp_path, "enabled = false\n")
    rows = next(s for s in setupcli.status(str(cfg), env={})["steps"] if s["id"] == "criteria")["rows"]
    assert any(r["status"] == "todo" and r["text"].startswith("assistant: off") for r in rows)
    cfg = install(tmp_path / "on", "enabled = true\n")
    conn = connect(cfg)
    q.register(conn, "attached")
    conn.close()
    rows = next(s for s in setupcli.status(str(cfg), env={})["steps"] if s["id"] == "criteria")["rows"]
    assert any(r["status"] == "done" and "assistant: on (config)" in r["text"] and "attached session connected"
               in r["text"] for r in rows)
