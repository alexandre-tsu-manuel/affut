"""deploy/scheduler.py: schedule parsing and the choice of the commands due (no command is run)."""
import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _sched():
    spec = importlib.util.spec_from_file_location("affut_scheduler", REPO / "deploy" / "scheduler.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_parse_reads_the_intervals():
    s = _sched()
    assert s.parse("jobs=5m collect=3h enrich=1d x=30s") == {"jobs": 300, "collect": 10800, "enrich": 86400, "x": 30}
    assert s.parse(s.DEFAULT_SCHEDULE)["jobs"] == 300


@pytest.mark.parametrize("bad", ["", "jobs", "jobs=5", "jobs=0m", "Jobs=5m", "jobs;rm=5m", "jobs=5w"])
def test_parse_refuses_a_malformed_schedule(bad):
    with pytest.raises(ValueError):
        _sched().parse(bad)


def test_due_runs_the_never_run_and_the_overdue_first():
    s = _sched()
    sched = {"jobs": 300, "collect": 10800}
    assert set(s.due(sched, {}, 1_000_000.0)) == {"jobs", "collect"}
    now = 1_000_000.0
    assert s.due(sched, {"jobs": now - 100, "collect": now - 100}, now) == []
    assert s.due(sched, {"jobs": now - 301, "collect": now - 20000}, now) == ["collect", "jobs"]
