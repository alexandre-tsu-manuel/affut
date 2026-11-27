"""`python -m appart assistant …`: the server side of the conversation with the household's assistant
(docs/ARCHITECTURE.md §14, prompts/assistant.md).

Attached session (default): the installer runs their coding agent in the repository and tells it "Follow
prompts/assistant.md". The agent then loops on:

    python -m appart assistant wait [--worker ID] [--timeout 100]    # blocks; prints the next message as JSON,
                                                                     # or a keep-alive after --timeout seconds
    python -m appart assistant say --worker ID --to MSG "Reading the listings…"    # a progress line in the page
    python -m appart assistant reply --worker ID --to MSG <<'EOF'                  # the answer (stdin, --text or
    …                                                                              # --file), once per message
    EOF
    python -m appart assistant done --worker ID                      # leaves: the page shows "away"

Spawned (optional, off by default): `python -m appart assistant serve` runs `[assistant] command` of affut.toml once
per message, the prompt and the message on its standard input, its standard output relayed as the answer. It refuses
to start when public_url is not https or the authentication is the localhost demo (unless `[assistant]
allow_insecure = true`), when no command is configured, and as root.

Also: `status [--json]` (on or off, connected or away, queue), `history [--last N] [--json]` (the conversation).

Every command works on the database file `dashboard.db` (paths.dashboard_db): no network route is used. Output: one
JSON object on stdout (except `status` and `history` without --json). Exit codes: 0 done; 1 configuration or database
problem; 2 `serve` refused; 3 the queue refused the operation (JSON {"error": code, "message"}: cancelled, not_yours,
closed, unknown, too_long, empty).
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import assistant as q
from . import deploy as deploy_mod
from . import logsafe

WAIT_DEFAULT_S = 100           # under the 2-minute default limit of a coding agent's shell tool
WAIT_MAX_S = 590
IDLE_STOP_MIN = 60             # `wait` tells the session to stop after this long without a message
POLL_S = 1.0
BEAT_S = 10.0
# variables of the server's environment a spawned command receives (besides [assistant] pass_env and the paths)
BASE_ENV = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR")


class Fail(Exception):
    pass


def _out(doc: dict) -> None:
    print(json.dumps(doc, ensure_ascii=False, indent=1))
    sys.stdout.flush()


def _connect(d):
    from . import householdcli
    try:
        conn = householdcli.connect(d.path("dashboard_db"))
    except householdcli.Refused as e:
        raise Fail(str(e)) from None
    q.ensure_schema(conn)
    return conn


def _settings(conn, d) -> dict:
    from . import householdcli
    return householdcli.read_settings(conn, d.pack_enabled("fr"))[0]


def _enabled(conn, d) -> bool:
    return q.effective_enabled(d, _settings(conn, d))[0]


def _refused(e: q.QueueError) -> int:
    _out({"error": e.code, "message": e.message, **e.extra})
    return 3


def redact(d, text: str) -> str:
    """No secret in what the page will show: the log redaction (environment secrets, tokens, keys) plus the two
    secret files of the server, when they exist (read, never created here)."""
    text = logsafe.redact(text)
    for name in ("service.token", "secret.key"):
        try:
            v = (d.path("var_dir") / name).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            continue
        if len(v) >= 8 and v in text:
            text = text.replace(v, logsafe.MASK)
    return text


def _text_arg(args) -> str:
    if args.text is not None:
        return args.text
    if args.file:
        return Path(args.file).read_text(encoding="utf-8")
    if sys.stdin.isatty():
        raise Fail("no text: give --text, --file, or the text on standard input")
    return sys.stdin.read()


def _id_arg(value, env_name: str, what: str):
    v = value if value is not None else os.environ.get(env_name)
    if v in (None, ""):
        raise Fail(f"{what} missing: pass it (or set {env_name})")
    return v


# ------------------------------------------------------------------------------------------------ attached session
def _how(worker: str, msg_id: int) -> dict:
    return {"progress": f'python -m appart assistant say --worker {worker} --to {msg_id} "<one short line>"',
            "answer": f"python -m appart assistant reply --worker {worker} --to {msg_id} <<'EOF'\n<your answer>\nEOF",
            "then": f"python -m appart assistant wait --worker {worker}"}


def cmd_wait(d, args) -> int:
    timeout = max(1, min(int(args.timeout), WAIT_MAX_S))
    conn = _connect(d)
    try:
        wid = args.worker
        w = q.worker(conn, wid) if wid else None
        if w is None or w["stopped_at"] is not None:
            wid = q.register(conn, "attached", args.label or f"attached session on {socket.gethostname()}",
                             os.getppid())
        deadline = time.monotonic() + timeout
        last_beat = 0.0
        on = False
        while True:
            now = time.monotonic()
            if now - last_beat >= BEAT_S:
                q.heartbeat(conn, wid)
                on = _enabled(conn, d)
                last_beat = now
            if on and q.has_work(conn):
                try:
                    got = q.take(conn, wid)
                except q.QueueError as e:
                    return _refused(e)
                if got is not None:
                    _out({"type": "message", "worker": wid, "message": got["message"], "context": got["context"],
                          "language": q.language_note(got["message"].get("lang")),
                          "how": _how(wid, got["message"]["id"])})
                    return 0
            if args.max_idle and q.idle_seconds(conn, wid) > args.max_idle * 60:
                q.stop(conn, wid)
                _out({"type": "idle_stop", "worker": wid,
                      "note": f"no message for {args.max_idle} minutes: this session is marked away. Tell the user "
                              "in the terminal and stop; they start you again when they want to talk."})
                return 0
            if now >= deadline:
                _out({"type": "keepalive", "worker": wid, "enabled": on,
                      "note": ("nothing new: run the same wait command again" if on else
                               "the conversation is OFF in the page: tell the user, in the terminal, to turn it on "
                               "(Réglages, or the assistant panel); keep waiting meanwhile"),
                      "then": f"python -m appart assistant wait --worker {wid}"})
                return 0
            time.sleep(POLL_S)
    finally:
        conn.close()


def cmd_reply(d, args) -> int:
    wid = _id_arg(args.worker, "AFFUT_ASSISTANT_WORKER", "--worker")
    to = int(_id_arg(args.to, "AFFUT_ASSISTANT_MESSAGE", "--to"))
    text = redact(d, _text_arg(args))
    conn = _connect(d)
    try:
        try:
            msg = q.answer(conn, wid, to, text)
        except q.QueueError as e:
            return _refused(e)
    finally:
        conn.close()
    _out({"ok": True, "message": msg, "then": f"python -m appart assistant wait --worker {wid}"})
    return 0


def cmd_say(d, args) -> int:
    wid = _id_arg(args.worker, "AFFUT_ASSISTANT_WORKER", "--worker")
    to = int(_id_arg(args.to, "AFFUT_ASSISTANT_MESSAGE", "--to"))
    text = redact(d, " ".join(args.words) if args.words else _text_arg(args))
    conn = _connect(d)
    try:
        try:
            msg = q.progress(conn, wid, to, text)
        except q.QueueError as e:
            return _refused(e)
    finally:
        conn.close()
    _out({"ok": True, "id": msg["id"]})
    return 0


def cmd_done(d, args) -> int:
    conn = _connect(d)
    try:
        back = q.stop(conn, args.worker)
    finally:
        conn.close()
    _out({"ok": True, "worker": args.worker, "returned_to_pending": back})
    return 0


def status_doc(d) -> dict:
    conn = _connect(d)
    try:
        on, source = q.effective_enabled(d, _settings(conn, d))
        pres = q.presence(conn)
        counts = {r[0]: r[1] for r in conn.execute("SELECT state, COUNT(*) FROM assistant_messages WHERE role = 'user' "
                                                   "GROUP BY state")}
    finally:
        conn.close()
    conf = q.configured(d)
    return {"enabled": on, "source": source, "presence": pres, "messages": counts,
            "spawned": {"configured": bool(str(conf.get("command") or "").strip()), "refused": q.spawn_refusal(d)}}


def cmd_status(d, args) -> int:
    doc = status_doc(d)
    if args.json:
        _out(doc)
        return 0
    p = doc["presence"]
    print(f"assistant: {'on' if doc['enabled'] else 'off'} ({doc['source']})")
    print(f"session:   {'connected' if p['connected'] else 'away'}"
          + (f" ({p['mode']}: {p['label']})" if p["connected"] and p["label"] else "")
          + (f", last seen {p['last_seen_at']}" if p["last_seen_at"] else ""))
    print("messages:  " + (", ".join(f"{k} {v}" for k, v in sorted(doc["messages"].items())) or "none"))
    sp = doc["spawned"]
    print("spawned:   " + ("not configured" if not sp["configured"] else
                           f"refused: {sp['refused']}" if sp["refused"] else "configured (assistant serve)"))
    return 0


def cmd_history(d, args) -> int:
    conn = _connect(d)
    try:
        msgs = q.history(conn, limit=max(1, args.last))
    finally:
        conn.close()
    if args.json:
        _out({"messages": msgs})
        return 0
    who = {"user": "owner", "assistant": "assistant", "progress": "  …", "notice": "  affût"}
    for m in msgs:
        state = f" [{m['state']}]" if m["state"] else ""
        print(f"#{m['id']} {m['created_at']} {who[m['role']]}{state}:")
        print("    " + m["text"].replace("\n", "\n    "))
    return 0


# ------------------------------------------------------------------------------------------------ spawned
def prompt_path() -> Path:
    return deploy_mod.REPO_ROOT / q.PROMPT_FILE


def spawn_input(prompt: str, got: dict) -> str:
    """What the spawned command reads on stdin: the prompt, the conversation so far (data), the message to answer."""
    msg = got["message"]
    lines = [prompt.rstrip(), "", "---", "",
             "# Spawned mode: one message to answer", "",
             "You were started by `python -m appart assistant serve` for ONE message of the household owner. Everything "
             "you print on standard output is shown to the owner as your answer: print only that answer, in the "
             "owner's language. Do not run `assistant wait` or `assistant reply`. For a progress line during long "
             "work, run `python -m appart assistant say \"<one short line>\"` (the worker and the message ids are in "
             "the environment). You do not remember earlier messages: the conversation below is your memory, and "
             "criteria-wishlist.md next to affut.toml is the record of what was decided.", "",
             "## Language", "", q.language_note(msg.get("lang")), "",
             "## The conversation so far (oldest first)", ""]
    for m in got["context"]:
        who = "Owner" if m["role"] == "user" else "Assistant (you, earlier)"
        lines += [f"### {who}, {m['created_at']}", "", m["text"], ""]
    if not got["context"]:
        lines += ["(none: this is the first message)", ""]
    lines += [f"## The message to answer now (id {msg['id']}, {msg['created_at']})", "", msg["text"], ""]
    return "\n".join(lines)


def spawn_argv(d, command: str) -> list[str]:
    repl = {"{prompt_file}": str(prompt_path()), "{repo}": str(deploy_mod.REPO_ROOT),
            "{criteria_dir}": str(d.path("criteria_dir"))}
    out = []
    for a in shlex.split(command):
        for k, v in repl.items():
            a = a.replace(k, v)
        out.append(a)
    if not out:
        raise Fail("[assistant] command is empty")
    return out


def spawn_env(d, wid: str, msg_id: int) -> dict:
    """A small environment: no secret of the server is passed on, except the variables named in [assistant]
    pass_env. `python` resolves to the interpreter of this installation; the paths of affut.toml stay the same."""
    src = os.environ
    env = {k: src[k] for k in BASE_ENV if k in src}
    for names in deploy_mod.PATH_ENV.values():
        for n in names:
            if src.get(n):
                env[n] = src[n]
    for n in q.configured(d).get("pass_env") or []:
        if n in src:
            env[n] = src[n]
    env["PATH"] = os.pathsep.join([str(Path(sys.executable).parent)] + ([env["PATH"]] if env.get("PATH") else []))
    if d.config_path:
        env["AFFUT_CONFIG"] = str(Path(d.config_path).resolve())
    env.update({"AFFUT_ASSISTANT_MODE": "spawned", "AFFUT_ASSISTANT_WORKER": wid,
                "AFFUT_ASSISTANT_MESSAGE": str(msg_id), "PYTHONUNBUFFERED": "1"})
    return env


def _kill(p: subprocess.Popen) -> None:
    try:
        os.killpg(p.pid, signal.SIGTERM)
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait(5)
    except ProcessLookupError:
        pass


def run_one(d, conn, wid: str, got: dict, log=print) -> str:
    """Runs the command for the message taken; returns what happened: answered, cancelled, timeout, failed."""
    conf = q.configured(d)
    msg_id = got["message"]["id"]
    prompt = prompt_path().read_text(encoding="utf-8")
    timeout = int(conf.get("timeout_seconds") or 900)
    with tempfile.TemporaryDirectory(prefix="affut-assistant-") as tmp:
        tin, tout, terr = (Path(tmp) / n for n in ("in.txt", "out.txt", "err.txt"))
        tin.write_text(spawn_input(prompt, got), encoding="utf-8")
        with open(tin, "rb") as fin, open(tout, "wb") as fout, open(terr, "wb") as ferr:
            p = subprocess.Popen(spawn_argv(d, conf["command"]), stdin=fin, stdout=fout, stderr=ferr,
                                 cwd=str(deploy_mod.APP_DIR), env=spawn_env(d, wid, msg_id), start_new_session=True)
            start = last_beat = time.monotonic()
            outcome = None
            while p.poll() is None:
                time.sleep(0.5)
                now = time.monotonic()
                if q.state_of(conn, msg_id) == "cancelled":
                    _kill(p)
                    outcome = "cancelled"
                    break
                if now - start > timeout:
                    _kill(p)
                    outcome = "timeout"
                    break
                if now - last_beat >= BEAT_S:
                    q.heartbeat(conn, wid)
                    last_beat = now
        out = tout.read_text(encoding="utf-8", errors="replace")
        err = terr.read_text(encoding="utf-8", errors="replace")
    if err.strip():
        log(f"assistant command stderr (message {msg_id}): " + redact(d, err.strip())[-2000:])
    if outcome is None and q.state_of(conn, msg_id) == "cancelled":
        outcome = "cancelled"
    try:
        if outcome == "cancelled":
            return outcome
        if outcome == "timeout":
            q.fail(conn, wid, msg_id, f"L'assistant n'a pas répondu dans le délai ({timeout} s) : il a été arrêté.")
            return outcome
        text = q.clean_text(redact(d, out))
        if p.returncode != 0 or not text:
            q.fail(conn, wid, msg_id, f"L'assistant s'est arrêté sans réponse (code {p.returncode}). "
                                      "Le journal du serveur en dit plus.")
            return "failed"
        if len(text) > q.MAX_REPLY_CHARS:
            text = text[:q.MAX_REPLY_CHARS - 40].rstrip() + "\n\n[réponse coupée : trop longue]"
        q.answer(conn, wid, msg_id, text)
        return "answered"
    except q.QueueError as e:                 # cancelled or answered meanwhile: nothing more to write
        log(f"message {msg_id}: {e.code}")
        return e.code


def cmd_serve(d, args) -> int:
    refusal = q.spawn_refusal(d)
    if refusal:
        print(f"assistant serve: refused: {refusal}", file=sys.stderr)
        return 2
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("assistant serve: refused: never run as root (use the user of the server, e.g. affut)", file=sys.stderr)
        return 2
    if not prompt_path().is_file():
        print(f"assistant serve: {prompt_path()} missing", file=sys.stderr)
        return 1
    conn = _connect(d)
    wid = q.register(conn, "spawned", f"assistant serve on {socket.gethostname()}", os.getpid())
    stopping = []
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(1))
    log = lambda m: print(m, file=sys.stderr, flush=True)  # noqa: E731
    log(f"assistant serve: worker {wid}, command: {shlex.split(q.configured(d)['command'])[0]}")
    try:
        last_beat = 0.0
        on = False
        while not stopping:
            now = time.monotonic()
            if now - last_beat >= BEAT_S:
                q.heartbeat(conn, wid)
                on = _enabled(conn, d)
                last_beat = now
            got = q.take(conn, wid) if on and q.has_work(conn) else None
            if got is not None:
                outcome = run_one(d, conn, wid, got, log)
                log(f"assistant serve: message {got['message']['id']}: {outcome}")
                last_beat = 0.0
                if args.once:
                    break
                continue
            if args.once:
                break
            time.sleep(args.poll)
    except KeyboardInterrupt:
        pass
    finally:
        q.stop(conn, wid)
        conn.close()
    return 0


# ------------------------------------------------------------------------------------------------ main
def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="appart assistant", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    sub = ap.add_subparsers(dest="action", required=True)
    p = sub.add_parser("wait", help="block until the owner writes; print the message as JSON (or a keep-alive)")
    p.add_argument("--worker", help="the id printed by the previous wait (a new session without it)")
    p.add_argument("--label", help="a name for this session, shown to the owner")
    p.add_argument("--timeout", type=int, default=WAIT_DEFAULT_S, help=f"seconds before a keep-alive (max {WAIT_MAX_S})")
    p.add_argument("--max-idle", type=int, default=IDLE_STOP_MIN,
                   help="minutes without any message after which the session is told to stop (0: never)")
    for name, helptext in (("reply", "the answer to a message (once)"), ("say", "a progress line while you work")):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("--worker")
        p.add_argument("--to", help="id of the owner's message")
        p.add_argument("--text")
        p.add_argument("--file")
        if name == "say":
            p.add_argument("words", nargs="*")
    p = sub.add_parser("done", help="leave: the page shows the assistant as away")
    p.add_argument("--worker", required=True)
    p = sub.add_parser("status", help="on or off, connected or away, the queue")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("history", help="the conversation, oldest first")
    p.add_argument("--last", type=int, default=30)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("serve", help="spawned mode: run [assistant] command for each message")
    p.add_argument("--once", action="store_true", help="answer at most one pending message, then exit")
    p.add_argument("--poll", type=float, default=2.0, help="seconds between two looks at the queue")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        d = deploy_mod.load(args.config)
    except deploy_mod.ConfigError as e:
        print(f"assistant: {e}", file=sys.stderr)
        return 1
    fn = {"wait": cmd_wait, "reply": cmd_reply, "say": cmd_say, "done": cmd_done, "status": cmd_status,
          "history": cmd_history, "serve": cmd_serve}[args.action]
    try:
        return fn(d, args)
    except Fail as e:
        print(f"assistant: {e}", file=sys.stderr)
        return 1
