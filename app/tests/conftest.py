import atexit
import copy
import itertools
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

# The tests never read a local installation: reference files (communes, stations, workplace) and the configuration
# come from the deterministic demo generator (scripts/make_demo_data.py), written once per session to a temp dir.
_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "scripts"))
import make_demo_data  # noqa: E402

_DEMO = Path(tempfile.mkdtemp(prefix="affut-test-ref-"))
atexit.register(shutil.rmtree, _DEMO, True)
make_demo_data.build_reference(_DEMO)
os.environ["AFFUT_CONFIG"] = str(make_demo_data.write_config(_DEMO))

from appart.config import APP_DIR, Config, load_config  # noqa: E402
from appart.db import connect
from appart.sources.base import Check, Item, SearchResult, Source
from appart.store import signature

FIXTURES = Path(__file__).parent / "fixtures"


def read_fixture(name: str) -> str:
    return (FIXTURES / name).read_bytes().decode("utf-8", "replace")


@pytest.fixture
def cfg(tmp_path):
    base_cfg = load_config()
    raw = copy.deepcopy(base_cfg.raw)
    raw["paths"].update(db=str(tmp_path / "t.db"), log_dir=str(tmp_path / "log"),
                        lock_file=str(tmp_path / "collect.lock"), cache_dir=str(tmp_path / "cache"))
    raw["enrich"]["photo_dir"] = str(tmp_path / "photos")
    # the mail channel never reaches a real mailbox in tests
    raw["mail"] = {"host": "imap.invalid", "port": 993, "env_file": str(tmp_path / "imap.env"),
                   "folders": ["INBOX", "Spam"], "authserv_id": "mx.example.invalid", "dir": str(tmp_path / "mail"), "sites": ["leboncoin", "seloger"]}
    # browser captures: never the live capture files nor the dashboard's database
    # ... nor the live capture configuration (the owner's declared searches): absent file = nothing declared
    raw["captures"] = {"dir": str(tmp_path / "captures"), "dashboard_db": str(tmp_path / "dashboard.db"),
                       "capture_config": str(tmp_path / "capture_config.json")}
    raw["routing"] = {"enabled": False}          # tests never depend on the routing engine
    raw["journeys"] = {"enabled": False}         # ... nor on the real timetable (tests/test_journeys.py builds a tiny one)
    raw.setdefault("dedup", {})["enabled"] = True  # whatever the kill switch of the live config says
    raw["dedup"]["fetch_photos"] = False          # no test ever downloads a picture
    raw["dedup"]["kind_ai"] = False               # ... nor asks the model what a picture is
    return Config(raw=raw, base=base_cfg.base)


@pytest.fixture
def conn(cfg):
    c = connect(cfg.db_path)
    yield c
    c.close()


@pytest.fixture
def clock():
    n = itertools.count()
    return lambda: f"2026-11-12T{next(n) // 60:02d}:{next(n) % 60:02d}:00Z"


class FakeClient:
    requests_made = 0


# long enough for the enrichment to have something to read (enrich.MIN_DESCRIPTION_CHARS)
DESCRIPTION = "Bel appartement de trois pièces au deuxième étage, séjour lumineux, cuisine séparée et deux chambres."


def record(**kw):
    base = {"url": "https://example.invalid/x", "title": "Appartement 3 pièces", "rent_cc": 1500.0, "charges": 150.0,
            "surface": 70.0, "rooms": 3, "city": "Trappes", "postal_code": "78190", "lat": 48.92, "lon": 2.185,
            "geo_precision_m": 0.0, "description": DESCRIPTION}
    base.update(kw)
    return base


class FakeSource(Source):
    """In-memory source driven by the test: `listings` is what the search shows."""
    name = "fake"

    def __init__(self, cfg, has_detail=False):
        super().__init__(cfg)
        self.has_detail = has_detail
        self.listings: dict[str, dict] = {}
        self.complete = True
        self.search_error = None
        self.checks: dict[str, Check] = {}
        self.detail_calls: list[str] = []
        self.check_calls: list[str] = []

    def search(self, client):
        if self.search_error:
            raise self.search_error
        res = SearchResult(complete=self.complete)
        if not self.complete:
            res.errors.append("page 2: HTTP 500")
        for sid, rec in self.listings.items():
            from appart.sources.base import scope_check
            scope, reason = scope_check(self.cfg, rec)
            res.items.append(Item(sid, dict(rec), {"id": sid}, signature(rec), scope, reason))
        return res

    def fetch_detail(self, client, source_id, record):
        self.detail_calls.append(source_id)
        return {"description": f"detail of {source_id}", "parking": "yes"}, {"page": source_id}

    def check_removed(self, client, listing):
        self.check_calls.append(listing["source_id"])
        return self.checks.get(listing["source_id"], Check("inconclusive", "detail_http_500"))
