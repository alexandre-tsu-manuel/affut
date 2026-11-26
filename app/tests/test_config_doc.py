"""docs/CONFIGURATION.md carries the reference table generated from the real schema (scripts/config_reference.py)."""
import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _ref():
    spec = importlib.util.spec_from_file_location("config_reference", REPO / "scripts" / "config_reference.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_every_key_of_the_schema_has_a_role():
    assert [r[0] for r in _ref().rows() if not r[4]] == []


def test_the_documented_table_is_the_generated_one():
    ref = _ref()
    text = (REPO / "docs" / "CONFIGURATION.md").read_text(encoding="utf-8")
    assert ref.block() in text, "run: cd app && uv run python ../scripts/config_reference.py --write"
