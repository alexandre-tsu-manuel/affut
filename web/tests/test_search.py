"""Server side of the search box: the descriptions (api/search) and the references sent with the list (dash/adapter.py)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dash import adapter  # noqa: E402

L = [{"key": "a:1", "title": "Bel appartement", "city": "Saint-Germain-en-Laye", "description": "Près de l'église, cœur de ville"},
     {"key": "b:2", "title": "Studio", "city": "Guyancourt", "description": "Jardin privatif"}]


def test_search_ignores_case_accents_hyphens():
    for q in ("st germain", "saint-germain", "SAINT GERMAIN EN laye", "eglise", "coeur de ville", "près"):
        assert adapter.search(L, q) == ["a:1"], q
    assert adapter.search(L, "jardin guyanc") == ["b:2"]
    assert adapter.search(L, "jardin germain") == [] and adapter.search(L, "") == []


def test_fold_matches_the_page():
    assert adapter.fold("Cœur d'Île-de-France, 1er ÉTAGE") == "coeur d ile de france 1er etage"     # tests/search.test.js


def test_reference_sent_only_when_the_site_id_does_not_hold_it():
    assert adapter._ref_beyond("SNI_0000_900655", "mgc-ancien-SNI_0000_900655") is None
    assert adapter._ref_beyond("EXE1-D00-0MO", "99X9Z99EXE01") == "EXE1-D00-0MO"
    assert adapter._ref_beyond("L0000-000-L001", "109403625", "L0000-000-L001") is None
    assert adapter._ref_beyond("  ", "x") is None and adapter._ref_beyond(None, "x") is None
    assert "ref" in adapter.SLIM_KEYS and "origin_id" in adapter.SLIM_KEYS


N = [{"key": "t:1", "title": "T3 de 90m2", "description": "Loyer 1 450 € CC, 2 chambres"},
     {"key": "t:2", "title": "Grand 1900", "description": "à 190 m du RER"}]


def test_a_number_is_a_whole_number_of_the_text():
    assert adapter.search(N, "90") == ["t:1"]                 # "90m2", not "1900" nor "190"
    assert adapter.search(N, "1450") == ["t:1"]               # "1 450" with its thousands separator
    assert adapter.search(N, "145") == [] and adapter.search(N, "19") == []
    assert adapter.search(N, "190") == ["t:2"] and adapter.search(N, "1900") == ["t:2"]
    assert adapter.search(N, "2 chambres") == ["t:1"] and adapter.search(N, "3 chambres") == []
    assert adapter.num_text("loyer 1 450 et 12 345 678") == "loyer 1450 et 12345678"


def test_search_words_answers_per_word():
    assert adapter.search_words(N, "chambres 1900 zzz") == {"chambres": ["t:1"], "1900": ["t:2"], "zzz": []}
    assert adapter.search_words(N, "") == {}
