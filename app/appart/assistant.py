"""The conversation with the household's assistant (docs/ARCHITECTURE.md §14): a durable queue in dashboard.db.

The owner writes in the page (web/dash/assistant_api.py); a coding agent that runs ON THE SERVER answers, either in a
session the installer keeps open (`python -m appart assistant wait` / `reply`, "attached") or launched once per message
by `python -m appart assistant serve` ("spawned", optional). Both go through the functions below, on the database
file: no network route is involved, and the web process never executes anything.

A message of the owner goes pending -> taken -> answered (or cancelled, or failed after MAX_ATTEMPTS). Taking a
message gives the worker a lease of LEASE_S seconds, extended by each progress line and heartbeat; a message whose
lease ran out goes back to pending (the next `take` does it), so a session that died loses nothing. Only the worker
holding a message may answer it, and only once: a second answer, or an answer after a cancellation, is refused.

    ensure_schema(conn)                               # tables, idempotent (also called by web/dash/schema.py)
    post(conn, member_id, text)                       # the owner's message -> dict (QueueError when refused)
    w = register(conn, "attached", label)             # a worker -> its id
    take(conn, w)                                     # the oldest pending message, now taken by w (or None)
    progress(conn, w, msg_id, text); answer(conn, w, msg_id, text)
    cancel(conn, member_id, msg_id); presence(conn); history(conn, after=0)

Standard library only (the web process imports it).
"""
from __future__ import annotations

import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

DDL = """
-- The conversation with the assistant (docs/ARCHITECTURE.md §14). role: user (the owner), assistant (an answer),
-- progress (a line while the assistant works), notice (a line written by Affût itself: failure, cancellation).
-- `state` only for role 'user': pending, taken, answered, cancelled, failed.
CREATE TABLE IF NOT EXISTS assistant_messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    role        TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'progress', 'notice')),
    body        TEXT NOT NULL,
    member_id   TEXT,
    reply_to    INTEGER,
    state       TEXT CHECK (state IS NULL OR state IN ('pending', 'taken', 'answered', 'cancelled', 'failed')),
    worker_id   TEXT,
    attempts    INTEGER NOT NULL DEFAULT 0,
    lang        TEXT,
    taken_at    TEXT,
    lease_until TEXT,
    created_at  TEXT NOT NULL,
    done_at     TEXT
);
CREATE INDEX IF NOT EXISTS assistant_messages_open ON assistant_messages(state, id);
CREATE INDEX IF NOT EXISTS assistant_messages_reply ON assistant_messages(reply_to);

-- The sessions that answer: one row per `assistant wait` session or `assistant serve` process.
CREATE TABLE IF NOT EXISTS assistant_workers (
    id           TEXT PRIMARY KEY,
    mode         TEXT NOT NULL CHECK (mode IN ('attached', 'spawned')),
    label        TEXT,
    pid          INTEGER,
    started_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    last_work_at TEXT,
    stopped_at   TEXT
);
"""

MAX_USER_CHARS = 4000          # one message of the owner
MAX_REPLY_CHARS = 20000        # one answer
MAX_PROGRESS_CHARS = 400       # one progress line
MAX_OPEN = 5                   # pending or taken messages at once
RATE_PER_HOUR = 30             # messages of one member per hour
LEASE_S = 600                  # a taken message without news for this long goes back to pending
MAX_ATTEMPTS = 3               # taken this many times without an answer: failed
PRESENCE_S = 90                # a worker seen within this delay is "connected"
CONTEXT_MESSAGES = 20          # earlier messages given with a message taken
HISTORY_SHOWN = 200            # messages served to the page
OPEN = ("pending", "taken")
FINAL = ("answered", "cancelled", "failed")
ROLES = ("user", "assistant", "progress", "notice")

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*(\x07|\x1b\\)")


class QueueError(Exception):
    """A refused operation. `code`: too_long, empty, busy, rate_limited, unknown, not_yours, cancelled, closed."""

    def __init__(self, code: str, message: str = "", **extra):
        super().__init__(message or code)
        self.code, self.message, self.extra = code, message or code, extra


# ------------------------------------------------------------------------------------------------ helpers
def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def clean_text(text: str) -> str:
    """Line ends normalised, terminal escapes and control characters removed (tabs and newlines kept), trimmed."""
    t = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = _ANSI.sub("", t)
    return _CONTROL.sub("", t).strip()


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)
    # added later (additive): the page language of the member when the message was sent (fr or en)
    if "lang" not in {r[1] for r in conn.execute("PRAGMA table_info(assistant_messages)")}:
        try:
            conn.execute("ALTER TABLE assistant_messages ADD COLUMN lang TEXT")
        except sqlite3.OperationalError:              # added meanwhile by another process
            pass


LANGUAGES = {"fr": "French", "en": "English"}


def norm_lang(value) -> str | None:
    """'en', 'EN-gb' -> 'en'; anything but French or English -> None."""
    v = value.strip().lower()[:2] if isinstance(value, str) else ""
    return v if v in LANGUAGES else None


def language_note(lang) -> str:
    """The line given to the agent with each message: the language of the owner's page (French when unknown)."""
    code = norm_lang(lang) or "fr"
    if code == "en":
        return "The user's interface language is English (en): answer in English."
    return "The user's interface language is French (fr): answer in French."


def _tx(conn, work):
    """`work()` in one immediate transaction (rolled back on any error)."""
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    try:
        out = work()
        if own:
            conn.execute("COMMIT")
        return out
    except BaseException:
        if own and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def message_out(r) -> dict:
    """A row as served to the page and to the agent."""
    return {"id": r["id"], "role": r["role"], "text": r["body"], "author": r["member_id"], "reply_to": r["reply_to"],
            "state": r["state"], "attempts": r["attempts"], "lang": r["lang"], "created_at": r["created_at"], "done_at": r["done_at"]}


def _row(conn, msg_id):
    return conn.execute("SELECT * FROM assistant_messages WHERE id = ?", (msg_id,)).fetchone()


def _insert(conn, role: str, body: str, now: datetime, member_id=None, reply_to=None, state=None, lang=None) -> int:
    cur = conn.execute("INSERT INTO assistant_messages(role, body, member_id, reply_to, state, lang, created_at) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)", (role, body, member_id, reply_to, state, lang, iso(now)))
    return int(cur.lastrowid)


# ------------------------------------------------------------------------------------------------ the owner's side
def post(conn, member_id: str, text, now: datetime | None = None, lang: str | None = None) -> dict:
    """A message of the owner, pending, with the language of their page (fr or en). Refused: empty, too long, too
    many open, too many this hour."""
    now = now or now_utc()
    if not isinstance(text, str):
        raise QueueError("invalid", "texte attendu")
    body = clean_text(text)
    if not body:
        raise QueueError("empty", "Message vide.")
    if len(body) > MAX_USER_CHARS:
        raise QueueError("too_long", f"Message trop long : {MAX_USER_CHARS} caractères au plus.", max=MAX_USER_CHARS)

    def work():
        n_open = conn.execute("SELECT COUNT(*) FROM assistant_messages WHERE role = 'user' AND state IN "
                              "('pending', 'taken')").fetchone()[0]
        if n_open >= MAX_OPEN:
            raise QueueError("busy", f"{MAX_OPEN} messages attendent déjà une réponse : patientez ou arrêtez-en un.",
                             max=MAX_OPEN)
        n_hour = conn.execute("SELECT COUNT(*) FROM assistant_messages WHERE role = 'user' AND member_id = ? "
                              "AND created_at > ?", (member_id, iso(now - timedelta(hours=1)))).fetchone()[0]
        if n_hour >= RATE_PER_HOUR:
            raise QueueError("rate_limited", f"Trop de messages : {RATE_PER_HOUR} par heure au plus.", max=RATE_PER_HOUR)
        mid = _insert(conn, "user", body, now, member_id=member_id, state="pending", lang=norm_lang(lang))
        return message_out(_row(conn, mid))
    return _tx(conn, work)


def cancel(conn, msg_id: int, now: datetime | None = None) -> dict:
    """The owner stops a message that is pending or being worked on. A final message is left as it is (`closed`)."""
    now = now or now_utc()

    def work():
        r = _row(conn, msg_id)
        if r is None or r["role"] != "user":
            raise QueueError("unknown", "Message inconnu.")
        if r["state"] not in OPEN:
            raise QueueError("closed", "Ce message a déjà une réponse.", state=r["state"])
        conn.execute("UPDATE assistant_messages SET state = 'cancelled', done_at = ?, lease_until = NULL "
                     "WHERE id = ?", (iso(now), msg_id))
        _insert(conn, "notice", "Arrêté à votre demande.", now, reply_to=msg_id)
        return message_out(_row(conn, msg_id))
    return _tx(conn, work)


def history(conn, after: int = 0, limit: int = HISTORY_SHOWN) -> list[dict]:
    """Messages with an id above `after`, oldest first; at most `limit`, the latest ones."""
    rows = conn.execute("SELECT * FROM assistant_messages WHERE id > ? ORDER BY id DESC LIMIT ?",
                        (int(after), int(limit))).fetchall()
    return [message_out(r) for r in reversed(rows)]


def open_states(conn, limit: int = 50) -> dict[int, str]:
    """{id: state} of the latest messages of the owner (states change after the page first saw them)."""
    rows = conn.execute("SELECT id, state FROM assistant_messages WHERE role = 'user' ORDER BY id DESC LIMIT ?",
                        (limit,)).fetchall()
    return {r["id"]: r["state"] for r in rows}


# ------------------------------------------------------------------------------------------------ workers
def register(conn, mode: str, label: str | None = None, pid: int | None = None, now: datetime | None = None) -> str:
    now = now or now_utc()
    wid = "aw_" + secrets.token_hex(6)
    conn.execute("INSERT INTO assistant_workers(id, mode, label, pid, started_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?)",
                 (wid, mode, (label or "")[:80] or None, pid, iso(now), iso(now)))
    conn.commit()
    return wid


def worker(conn, worker_id: str):
    return conn.execute("SELECT * FROM assistant_workers WHERE id = ?", (worker_id,)).fetchone()


def heartbeat(conn, worker_id: str, now: datetime | None = None) -> bool:
    """The worker is alive: its last_seen_at, and the lease of the messages it holds. False: unknown or stopped."""
    now = now or now_utc()

    def work():
        n = conn.execute("UPDATE assistant_workers SET last_seen_at = ? WHERE id = ? AND stopped_at IS NULL",
                         (iso(now), worker_id)).rowcount
        if n:
            conn.execute("UPDATE assistant_messages SET lease_until = ? WHERE state = 'taken' AND worker_id = ?",
                         (iso(now + timedelta(seconds=LEASE_S)), worker_id))
        return bool(n)
    return _tx(conn, work)


def stop(conn, worker_id: str, now: datetime | None = None) -> int:
    """The worker leaves: marked stopped; the messages it held go back to pending. Returns how many."""
    now = now or now_utc()

    def work():
        conn.execute("UPDATE assistant_workers SET stopped_at = COALESCE(stopped_at, ?), last_seen_at = ? WHERE id = ?",
                     (iso(now), iso(now), worker_id))
        return conn.execute("UPDATE assistant_messages SET state = 'pending', lease_until = NULL "
                            "WHERE state = 'taken' AND worker_id = ?", (worker_id,)).rowcount
    return _tx(conn, work)


def requeue_expired(conn, now: datetime | None = None) -> list[int]:
    """Taken messages whose lease ran out: back to pending, or failed after MAX_ATTEMPTS (with a notice)."""
    now = now or now_utc()

    def work():
        rows = conn.execute("SELECT id, attempts FROM assistant_messages WHERE state = 'taken' AND "
                            "(lease_until IS NULL OR lease_until < ?)", (iso(now),)).fetchall()
        for r in rows:
            if r["attempts"] >= MAX_ATTEMPTS:
                conn.execute("UPDATE assistant_messages SET state = 'failed', done_at = ?, lease_until = NULL "
                             "WHERE id = ?", (iso(now), r["id"]))
                _insert(conn, "notice", f"Abandonné : l'assistant n'a pas répondu après {MAX_ATTEMPTS} essais. "
                                        "Renvoyez le message quand un assistant est connecté.", now, reply_to=r["id"])
            else:
                conn.execute("UPDATE assistant_messages SET state = 'pending', lease_until = NULL WHERE id = ?",
                             (r["id"],))
        return [r["id"] for r in rows]
    return _tx(conn, work)


def has_work(conn, now: datetime | None = None) -> bool:
    """A pending message, or a taken one whose lease ran out (a read only: cheap enough to poll every second)."""
    now = now or now_utc()
    return conn.execute("SELECT 1 FROM assistant_messages WHERE state = 'pending' OR (state = 'taken' AND "
                        "(lease_until IS NULL OR lease_until < ?)) LIMIT 1", (iso(now),)).fetchone() is not None


def take(conn, worker_id: str, now: datetime | None = None) -> dict | None:
    """The oldest pending message, now taken by `worker_id` (lease LEASE_S), with the conversation before it; None
    when nothing is pending. Raises QueueError('unknown') for a worker that does not exist or was stopped."""
    now = now or now_utc()
    requeue_expired(conn, now)

    def work():
        w = worker(conn, worker_id)
        if w is None or w["stopped_at"] is not None:
            raise QueueError("unknown", "unknown or stopped worker: run `assistant wait` without --worker")
        conn.execute("UPDATE assistant_workers SET last_seen_at = ? WHERE id = ?", (iso(now), worker_id))
        r = conn.execute("SELECT * FROM assistant_messages WHERE role = 'user' AND state = 'pending' "
                         "ORDER BY id LIMIT 1").fetchone()
        if r is None:
            return None
        n = conn.execute("UPDATE assistant_messages SET state = 'taken', worker_id = ?, taken_at = ?, lease_until = ?, "
                         "attempts = attempts + 1 WHERE id = ? AND state = 'pending'",
                         (worker_id, iso(now), iso(now + timedelta(seconds=LEASE_S)), r["id"])).rowcount
        if n != 1:
            return None
        conn.execute("UPDATE assistant_workers SET last_work_at = ? WHERE id = ?", (iso(now), worker_id))
        msg = message_out(_row(conn, r["id"]))
        before = conn.execute("SELECT * FROM assistant_messages WHERE id < ? AND role IN ('user', 'assistant') "
                              "ORDER BY id DESC LIMIT ?", (r["id"], CONTEXT_MESSAGES)).fetchall()
        return {"message": msg, "context": [message_out(x) for x in reversed(before)]}
    return _tx(conn, work)


def _held(conn, worker_id: str, msg_id: int):
    """The message `msg_id` if `worker_id` may still answer it: taken by it, or back to pending after its lease ran
    out and not taken by anyone since. QueueError otherwise."""
    r = _row(conn, msg_id)
    if r is None or r["role"] != "user":
        raise QueueError("unknown", f"no message {msg_id}")
    if r["state"] == "cancelled":
        raise QueueError("cancelled", f"message {msg_id} was cancelled by the user: stop working on it")
    if r["state"] in ("answered", "failed"):
        raise QueueError("closed", f"message {msg_id} is already {r['state']}: send nothing more for it")
    if r["worker_id"] != worker_id:
        raise QueueError("not_yours", f"message {msg_id} is held by another session: drop your answer")
    return r


def progress(conn, worker_id: str, msg_id: int, text: str, now: datetime | None = None) -> dict:
    """A progress line shown while the assistant works; extends the lease."""
    now = now or now_utc()
    body = clean_text(text)
    if not body:
        raise QueueError("empty", "empty progress line")
    body = body[:MAX_PROGRESS_CHARS]

    def work():
        _held(conn, worker_id, msg_id)
        conn.execute("UPDATE assistant_messages SET state = 'taken', lease_until = ? WHERE id = ?",
                     (iso(now + timedelta(seconds=LEASE_S)), msg_id))
        conn.execute("UPDATE assistant_workers SET last_seen_at = ?, last_work_at = ? WHERE id = ?",
                     (iso(now), iso(now), worker_id))
        return message_out(_row(conn, _insert(conn, "progress", body, now, reply_to=msg_id)))
    return _tx(conn, work)


def answer(conn, worker_id: str, msg_id: int, text: str, now: datetime | None = None) -> dict:
    """The answer to `msg_id`: the message becomes answered. Refused when another session holds it, when it was
    cancelled or already answered (never two answers), when the text is empty or longer than MAX_REPLY_CHARS."""
    now = now or now_utc()
    body = clean_text(text)
    if not body:
        raise QueueError("empty", "empty answer")
    if len(body) > MAX_REPLY_CHARS:
        raise QueueError("too_long", f"answer longer than {MAX_REPLY_CHARS} characters: shorten it",
                         max=MAX_REPLY_CHARS)

    def work():
        _held(conn, worker_id, msg_id)
        conn.execute("UPDATE assistant_messages SET state = 'answered', done_at = ?, lease_until = NULL WHERE id = ?",
                     (iso(now), msg_id))
        conn.execute("UPDATE assistant_workers SET last_seen_at = ?, last_work_at = ? WHERE id = ?",
                     (iso(now), iso(now), worker_id))
        return message_out(_row(conn, _insert(conn, "assistant", body, now, reply_to=msg_id)))
    return _tx(conn, work)


def fail(conn, worker_id: str, msg_id: int, notice: str, now: datetime | None = None) -> dict:
    """The worker gives up on `msg_id` (spawned command failed): failed, with a notice for the page."""
    now = now or now_utc()

    def work():
        _held(conn, worker_id, msg_id)
        conn.execute("UPDATE assistant_messages SET state = 'failed', done_at = ?, lease_until = NULL WHERE id = ?",
                     (iso(now), msg_id))
        return message_out(_row(conn, _insert(conn, "notice", clean_text(notice)[:MAX_PROGRESS_CHARS] or "Échec.",
                                              now, reply_to=msg_id)))
    return _tx(conn, work)


def state_of(conn, msg_id: int) -> str | None:
    r = conn.execute("SELECT state FROM assistant_messages WHERE id = ?", (msg_id,)).fetchone()
    return r["state"] if r is not None else None


# ------------------------------------------------------------------------------------------------ presence
def presence(conn, now: datetime | None = None) -> dict:
    """What the page shows: connected (a worker seen within PRESENCE_S, or holding a message whose lease runs),
    mode of that worker, last time any worker was seen, the message being worked on, counts."""
    now = now or now_utc()
    live = conn.execute("SELECT * FROM assistant_workers WHERE stopped_at IS NULL AND last_seen_at >= ? "
                        "ORDER BY last_seen_at DESC", (iso(now - timedelta(seconds=PRESENCE_S)),)).fetchall()
    busy = conn.execute("SELECT id, worker_id, lease_until FROM assistant_messages WHERE state = 'taken' "
                        "AND lease_until >= ? ORDER BY id LIMIT 1", (iso(now),)).fetchone()
    holder = worker(conn, busy["worker_id"]) if busy is not None else None
    last = conn.execute("SELECT MAX(last_seen_at) FROM assistant_workers").fetchone()[0]
    pending = conn.execute("SELECT COUNT(*) FROM assistant_messages WHERE state = 'pending'").fetchone()[0]
    first = live[0] if live else holder
    return {"connected": bool(live) or (holder is not None and holder["stopped_at"] is None),
            "mode": first["mode"] if first is not None else None,
            "label": first["label"] if first is not None else None,
            "last_seen_at": last, "working_on": busy["id"] if busy is not None else None,
            "pending": int(pending)}


def idle_seconds(conn, worker_id: str, now: datetime | None = None) -> float:
    """Seconds since the worker last took or worked on a message (since it started, when never)."""
    now = now or now_utc()
    w = worker(conn, worker_id)
    if w is None:
        return 0.0
    t = parse_iso(w["last_work_at"]) or parse_iso(w["started_at"]) or now
    return (now - t).total_seconds()


# ------------------------------------------------------------------------------------------------ configuration
PROMPT_FILE = "prompts/assistant.md"
SAY_TO_AGENT = "Follow prompts/assistant.md"


def configured(d) -> dict:
    """[assistant] of affut.toml with its defaults (deploy.DEFAULTS)."""
    return dict(d.raw.get("assistant") or {})


def effective_enabled(d, settings: dict | None) -> tuple[bool, str]:
    """(on, where it is decided): the household setting `assistant.enabled` when the owner set it (true or false),
    else `[assistant] enabled` of affut.toml (default false)."""
    v = ((settings or {}).get("assistant") or {}).get("enabled")
    if isinstance(v, bool):
        return v, "settings"
    conf = configured(d)
    return bool(conf.get("enabled")), "config" if "enabled" in conf and conf.get("enabled") else "default"


def demo_auth(d) -> bool:
    """The authentication is the localhost demo (every visitor is an owner)."""
    mode = d.env.get("AFFUT_AUTH_MODE") or (d.raw.get("auth") or {}).get("mode")
    return str(mode or "").lower() == "none"


REFUSALS = {
    "no_command": ("no [assistant] command in affut.toml (spawned mode is optional; the attached session needs none)",
                   "aucune commande [assistant] command dans affut.toml (le lancement automatique est facultatif)"),
    "demo": ("the authentication is the localhost demo (AFFUT_AUTH_MODE=none): anyone reaching the page could run "
             "commands on the server; set [assistant] allow_insecure = true to override",
             "l'authentification est celle de la démonstration locale : n'importe qui atteignant la page pourrait "
             "lancer des commandes sur le serveur ([assistant] allow_insecure = true pour passer outre)"),
    "not_https": ("server.public_url is not https: a session cookie seen on the network would let anyone run commands "
                  "on the server; set [assistant] allow_insecure = true to override",
                  "l'adresse publique du serveur (server.public_url) n'est pas en https : un cookie de session intercepté "
                  "permettrait de lancer des commandes sur le serveur ([assistant] allow_insecure = true pour passer "
                  "outre)"),
}


def spawn_refusal_code(d) -> str | None:
    conf = configured(d)
    if not str(conf.get("command") or "").strip():
        return "no_command"
    if conf.get("allow_insecure"):
        return None
    if demo_auth(d):
        return "demo"
    if not str(d.public_url).startswith("https://"):
        return "not_https"
    return None


def spawn_refusal(d, lang: str = "en") -> str | None:
    """Why `assistant serve` must not start (None: it may), in English (logs, CLI) or French (`lang="fr"`, the page).
    The spawned command runs with the rights of the server's user for any message an owner's session sends: it needs
    a real sign-in over https, unless overridden."""
    code = spawn_refusal_code(d)
    return None if code is None else REFUSALS[code][1 if lang == "fr" else 0]
