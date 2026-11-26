"""Periodic commands of Affût in a container, without cron (the `scheduler` service of deploy/compose.yaml).

    python deploy/scheduler.py                 # forever, schedule from $AFFUT_SCHEDULE or DEFAULT_SCHEDULE
    python deploy/scheduler.py --once          # run what is due now, then exit
    python deploy/scheduler.py --print         # print the schedule and the next runs, run nothing

Schedule: space-separated `command=interval` items, interval in s, m, h or d, e.g.
    AFFUT_SCHEDULE="jobs=5m collect=3h enrich=1h duel-reasons=6h answer-notes=6h criteria=1h"
Each command is `python -m appart <command>`, run from app/, one at a time (never two at once), with a time limit.
The last start of each command is kept in <var_dir>/scheduler.json, so a restart does not run everything again.
A command that exits with an error is logged and tried again at its next turn. Standard library only.
On a host with systemd, use the timers of deploy/systemd/ instead.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1] / "app"
DEFAULT_SCHEDULE = "jobs=5m collect=3h enrich=1h duel-reasons=6h answer-notes=6h criteria=1h"
UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
COMMAND_RE = re.compile(r"^[a-z][a-z0-9-]*$")
TIME_LIMIT_S = int(os.environ.get("AFFUT_SCHEDULE_TIME_LIMIT", 6 * 3600))
TICK_S = 15

log = logging.getLogger("affut.scheduler")
_stop = False
_child: subprocess.Popen | None = None


def parse(spec: str) -> dict[str, int]:
    """'jobs=5m collect=3h' -> {'jobs': 300, 'collect': 10800}. ValueError on a malformed item."""
    out: dict[str, int] = {}
    for item in spec.split():
        name, sep, every = item.partition("=")
        m = re.fullmatch(r"(\d+)([smhd])", every)
        if not sep or not COMMAND_RE.match(name) or not m or int(m.group(1)) == 0:
            raise ValueError(f"invalid schedule item: {item!r} (expected: command=5m, 3h, 1d...)")
        out[name] = int(m.group(1)) * UNITS[m.group(2)]
    if not out:
        raise ValueError("empty schedule")
    return out


def due(schedule: dict[str, int], last: dict[str, float], now: float) -> list[str]:
    """Commands whose interval has passed since their last start, most overdue first; never run: due at once."""
    late = {c: now - (last.get(c, 0.0) + every) for c, every in schedule.items()}
    return sorted((c for c, d in late.items() if d >= 0), key=lambda c: -late[c])


def state_file() -> Path:
    sys.path.insert(0, str(APP_DIR))
    from appart import deploy
    return deploy.get().path("var_dir") / "scheduler.json"


def load_state(path: Path) -> dict[str, float]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {k: float(v) for k, v in data.items()}
    except (OSError, ValueError, AttributeError):
        return {}


def save_state(path: Path, state: dict[str, float]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def run(command: str) -> int:
    global _child
    t0 = time.monotonic()
    log.info("start: appart %s", command)
    _child = subprocess.Popen([sys.executable, "-m", "appart", command], cwd=APP_DIR)
    try:
        code = _child.wait(timeout=TIME_LIMIT_S)
    except subprocess.TimeoutExpired:
        log.error("appart %s: time limit of %ss reached, stopped", command, TIME_LIMIT_S)
        _child.terminate()
        try:
            code = _child.wait(timeout=30)
        except subprocess.TimeoutExpired:
            _child.kill()
            code = _child.wait()
    finally:
        _child = None
    level = logging.INFO if code == 0 else logging.WARNING
    log.log(level, "end: appart %s, exit %s, %.0f s", command, code, time.monotonic() - t0)
    return code


def _on_signal(signum, _frame) -> None:
    global _stop
    _stop = True
    if _child is not None:
        _child.send_signal(signum)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true", help="run what is due now, then exit")
    ap.add_argument("--print", dest="show", action="store_true", help="print the schedule, run nothing")
    args = ap.parse_args(argv)
    try:                                    # no credential in a log line (the commands install it themselves too)
        from appart import logsafe
        logsafe.install()
    except ImportError:
        pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    try:
        schedule = parse(os.environ.get("AFFUT_SCHEDULE") or DEFAULT_SCHEDULE)
    except ValueError as e:
        log.error("%s", e)
        return 2
    path = state_file()
    state = load_state(path)
    if args.show:
        now = time.time()
        for c, every in schedule.items():
            nxt = max(0.0, state.get(c, 0.0) + every - now)
            print(f"{c:<16} every {every:>6} s, next in {nxt:>6.0f} s")
        return 0
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    log.info("schedule: %s (state: %s)", " ".join(f"{c}={s}s" for c, s in schedule.items()), path)
    while not _stop:
        for command in due(schedule, state, time.time()):
            if _stop:
                break
            state[command] = time.time()
            save_state(path, state)
            run(command)
        if args.once:
            break
        for _ in range(TICK_S):
            if _stop:
                break
            time.sleep(1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
