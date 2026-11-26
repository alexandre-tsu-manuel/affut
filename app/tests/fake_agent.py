"""A fake coding agent for the tests of the assistant's conversation (appart/assistantcli.py). It never calls a model.

Attached mode, as a coding agent following prompts/assistant.md would (through the CLI, in subprocesses):

    python fake_agent.py attached --config affut.toml [--messages N] [--timeout S] [--say]

  loops on `assistant wait`, sends a progress line, answers each message with a fixed text that quotes it, and
  leaves (`assistant done`) after N messages or on a message saying "au revoir".

Spawned mode, as `[assistant] command` (reads the prompt and the message on stdin, prints the answer):

    python fake_agent.py spawned

  Environment knobs for the tests: FAKE_AGENT_SLEEP (seconds before answering), FAKE_AGENT_EXIT (exit code, nothing
  printed), FAKE_AGENT_SAY=1 (a progress line through `assistant say` first), FAKE_AGENT_SHOW_ENV=NAME (prints
  "NAME=<value or absent>" in the answer, to check what the command receives).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
MARK = "## The message to answer now"


def answer_for(text: str) -> str:
    first = text.strip().splitlines()[0] if text.strip() else ""
    return (f"Bonjour ! Vous avez écrit : « {first[:200]} ».\n\n"
            "**Compris.** Voici ce que je propose :\n\n"
            "- regarder la zone et le budget ;\n"
            "- écrire vos critères dans `criteria-wishlist.md`.\n\n"
            "<b>ceci reste du texte</b>")


def appart(config: str | None, *args: str, stdin: str | None = None) -> tuple[int, dict | None]:
    cmd = [sys.executable, "-m", "appart"] + (["--config", config] if config else []) + ["assistant", *args]
    r = subprocess.run(cmd, cwd=APP, input=stdin, capture_output=True, text=True, timeout=700)
    try:
        doc = json.loads(r.stdout) if r.stdout.strip() else None
    except ValueError:
        doc = None
    return r.returncode, doc


def attached(args) -> int:
    worker = None
    answered = 0
    while answered < args.messages:
        rc, doc = appart(args.config, "wait", *(["--worker", worker] if worker else []), "--timeout", str(args.timeout),
                         "--label", "fake agent")
        if rc != 0 or doc is None:
            print(f"fake agent: wait failed ({rc})", file=sys.stderr)
            return 1
        worker = doc["worker"]
        if doc["type"] == "idle_stop":
            return 0
        if doc["type"] != "message":
            continue
        msg = doc["message"]
        if args.say:
            appart(args.config, "say", "--worker", worker, "--to", str(msg["id"]), "Je lis votre message…")
            time.sleep(args.pause)
        rc, out = appart(args.config, "reply", "--worker", worker, "--to", str(msg["id"]), stdin=answer_for(msg["text"]))
        if rc == 0:
            answered += 1
        if "au revoir" in msg["text"].lower():
            break
    if worker:
        appart(args.config, "done", "--worker", worker)
    return 0


def spawned() -> int:
    data = sys.stdin.read()
    if "prompts/assistant.md" not in data and "Affût" not in data:
        print("fake agent: the prompt is missing from stdin", file=sys.stderr)
        return 4
    text = data.split(MARK, 1)[1].split("\n", 2)[2] if MARK in data else ""
    if os.environ.get("FAKE_AGENT_SAY"):
        subprocess.run([sys.executable, "-m", "appart", "assistant", "say", "Je cherche…"], cwd=APP, timeout=60,
                       capture_output=True)
    time.sleep(float(os.environ.get("FAKE_AGENT_SLEEP") or 0))
    code = int(os.environ.get("FAKE_AGENT_EXIT") or 0)
    if code:
        print("fake agent: failing on purpose", file=sys.stderr)
        return code
    out = answer_for(text)
    show = os.environ.get("FAKE_AGENT_SHOW_ENV")
    if show:
        for name in show.split(","):
            out += f"\n{name}={os.environ.get(name, 'absent')}"
    print(out)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("attached")
    p.add_argument("--config")
    p.add_argument("--messages", type=int, default=1)
    p.add_argument("--timeout", type=int, default=30)
    p.add_argument("--say", action="store_true")
    p.add_argument("--pause", type=float, default=0.0, help="seconds between the progress line and the answer")
    sub.add_parser("spawned")
    args = ap.parse_args()
    return attached(args) if args.mode == "attached" else spawned()


if __name__ == "__main__":
    sys.exit(main())
