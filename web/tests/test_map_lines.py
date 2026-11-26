"""The map's emphasised lines: the household's, else the region's. A new installation (household seed of the
defaults, region preset without lines) emphasises none; nothing of a first installation is built in."""
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1] / "app"))

from dash import adapter  # noqa: E402


def _household(lines, source):
    return SimpleNamespace(settings={"map": {"center": None, "zoom": None, "emphasis_lines": lines}}, source=source)


def test_a_new_installation_emphasises_no_line(monkeypatch):
    monkeypatch.setattr(adapter, "MAP_LINES", None)
    monkeypatch.setattr(adapter, "_region", lambda: {"map": {"emphasis_lines": []}})
    assert adapter.map_lines(_household(None, "default")) == ()
    monkeypatch.setattr(adapter, "_region", lambda: {"map": {"emphasis_lines": ["Ligne 1"]}})
    assert adapter.map_lines(_household(None, "default")) == ("Ligne 1",)


def test_the_household_choice_wins(monkeypatch):
    monkeypatch.setattr(adapter, "MAP_LINES", None)
    monkeypatch.setattr(adapter, "_region", lambda: {"map": {"emphasis_lines": ["Ligne 1"]}})
    assert adapter.map_lines(_household(["RER A", "Transilien J"], "seed")) == ("RER A", "Transilien J")
    assert adapter.map_lines(_household([], "db")) == ()
