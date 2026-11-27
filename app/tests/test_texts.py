"""appart.texts: a text the page shows, French with its English version (Bi), and in_lang."""
import copy
import json
import pickle

from appart import criteria, customcrit, deploy
from appart.texts import Bi, has_bi, in_lang


def test_bi_is_the_french_string_and_carries_english():
    b = Bi("au plus 8 destinations", "at most 8 destinations")
    assert b == "au plus 8 destinations" and isinstance(b, str) and b.en == "at most 8 destinations"
    assert json.dumps({"m": b}, ensure_ascii=False) == '{"m": "au plus 8 destinations"}'
    assert b.upper() == "AU PLUS 8 DESTINATIONS" and not isinstance(b.upper(), Bi)
    assert copy.deepcopy(b).en == b.en and pickle.loads(pickle.dumps(b)).en == b.en and sorted([b, "a"])[0] == "a"
    assert Bi("seul").en == "seul"


def test_in_lang_replaces_every_bi_and_shares_the_rest():
    b = Bi("oui", "yes")
    other = {"x": [1, 2], "y": "non"}
    obj = {"a": b, "l": [b, {"m": b}], "t": (b,), "o": other}
    assert in_lang(obj, "fr") is obj
    en = in_lang(obj, "en")
    assert en == {"a": "yes", "l": ["yes", {"m": "yes"}], "t": ("yes",), "o": other} and en["o"] is other
    assert not has_bi(en) and has_bi(obj) and obj["a"].en == "yes"       # the original is untouched


def test_registry_labels_and_messages_have_both_languages():
    for c in criteria.registry():
        assert isinstance(c["label"], Bi) and c["label"].en, c["id"]
    assert not has_bi(in_lang(criteria.registry(), "en"))
    errs = deploy.schema_errors({"search": 3}, deploy.schema("household"))
    mine = [e for e in errs if e["path"] == "search"][0]["message"]
    assert mine.startswith("doit être de type") and in_lang(mine, "en").startswith("must be of type")
    spec = customcrit.spec_errors("keyword", "tri", {"any": []})
    assert spec and in_lang(spec, "en")[0]["message"] != spec[0]["message"]
