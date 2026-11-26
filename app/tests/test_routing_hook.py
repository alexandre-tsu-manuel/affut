"""The driving-time hook: local routing engine when it answers, straight-line estimate otherwise."""
import sys

import pytest

from appart.features.commute import drive_times
from appart.features.compute import FeatureComputer

PTS = [(48.9230, 2.1880), (48.946, 2.23)]

ENGINE = '''
import json, sys
a = sys.argv
pts = json.load(open(a[a.index("--json-in") + 1]))
rows = [{"rush_hour_min": 13.7, "free_flow_min": 8.1, "distance_km": 5.38, "snap_m": 41, "back_rush_hour_min": 14.0,
         "method": "valhalla+road_class"},
        {"rush_hour_min": 99.0, "method": "haversine_fallback"}][:len(pts)]
json.dump(rows, open(a[a.index("--json-out") + 1], "w"))
'''


def routing(cfg, tmp_path, body):
    script = tmp_path / "drive.py"
    script.write_text(body)
    cfg.raw["routing"] = {"enabled": True, "python": sys.executable, "script": str(script), "timeout_seconds": 20}
    return cfg


def test_engine_answer_is_used_and_unroutable_points_fall_back(cfg, tmp_path):
    rows = drive_times(PTS, routing(cfg, tmp_path, ENGINE))
    assert rows[0] == {"minutes": 13.7, "method": "valhalla+road_class", "free_flow_min": 8.1, "road_km": 5.38,
                       "back_minutes": 14.0, "snap_m": 41}
    assert rows[1]["method"] == "estimate" and rows[1]["minutes"] != 99.0
    w = FeatureComputer(cfg).compute({"lat": PTS[0][0], "lon": PTS[0][1], "geo_precision_m": 0.0}, rows[0])["workplace"]
    assert (w["drive_min"], w["drive_method"], w["drive_road_km"]) == (13.7, "valhalla+road_class", 5.38)


@pytest.mark.parametrize("body", ["raise SystemExit(3)", "import json,sys; open(sys.argv[4],'w').write('[]')"])
def test_failing_engine_falls_back_to_the_estimate(cfg, tmp_path, body):
    rows = drive_times(PTS, routing(cfg, tmp_path, body))
    assert [r["method"] for r in rows] == ["estimate", "estimate"]


def test_disabled_or_missing_engine(cfg, tmp_path):
    assert [r["method"] for r in drive_times(PTS, cfg)] == ["estimate", "estimate"]
    cfg.raw["routing"] = {"enabled": True, "python": sys.executable, "script": str(tmp_path / "nope.py")}
    assert [r["method"] for r in drive_times(PTS, cfg)] == ["estimate", "estimate"]


def test_the_fallback_is_never_silent(cfg, tmp_path, caplog):
    """A missing or failing engine logs a warning naming the cause and the straight-line fallback."""
    import logging
    caplog.set_level(logging.WARNING, logger="appart.commute")
    drive_times(PTS, routing(cfg, tmp_path, "import sys; sys.stderr.write('No module named valhalla'); sys.exit(1)"))
    assert any("No module named valhalla" in r.message and "straight-line estimate" in r.message for r in caplog.records)
    caplog.clear()
    cfg.raw["routing"] = {"enabled": True, "python": str(tmp_path / "venv" / "bin" / "python"),
                          "script": str(tmp_path / "drive.py")}
    drive_times(PTS, cfg)
    assert any("routing interpreter not found" in r.message and "straight-line estimate" in r.message
               for r in caplog.records)
