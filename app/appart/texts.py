"""Texts the server writes for the page, in French and in English.

A `Bi` IS the French string everywhere (command line, logs, tests, database, JSON written without a language): it
only carries its English version along, in `.en`. The web server serves one language per request
(web/dash/lang.py): `in_lang(obj, lang)` gives back the JSON object with every `Bi` replaced by the text of that
language.

    msg = Bi(f"au plus {n} destinations", f"at most {n} destinations")
    msg == "au plus 8 destinations"                       # True: the French text, unchanged
    in_lang({"message": msg}, "en")                       # {"message": "at most 8 destinations"}

A `Bi` survives being stored in a dict or a list, copied (copy.deepcopy), pickled and sorted; any string operation
(f-string, +, strip, slicing) gives back plain French: build the `Bi` last, from both finished texts.

What a household writes (custom criteria, notes) and what a listing says (evidence quoted from it) are never a `Bi`.
"""
from __future__ import annotations

LANGS = ("fr", "en")


class Bi(str):
    """A French text that also holds its English version (`.en`). See the module docstring."""

    def __new__(cls, fr, en=None):
        obj = super().__new__(cls, fr)
        obj.en = str(fr) if en is None else str(en)
        return obj

    def __reduce__(self):
        return (Bi, (str(self), self.en))

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    def __repr__(self):
        return f"Bi({str(self)!r}, {self.en!r})"

    def get(self, lang: str) -> str:
        """The text in `lang` ("fr" or "en"; anything else: French)."""
        return self.en if lang == "en" else str(self)


def bi(fr: str, en: str) -> Bi:
    return Bi(fr, en)


def text(value, lang: str):
    """One value in `lang`: a Bi gives its text in that language, anything else is returned as it is."""
    if isinstance(value, Bi):
        return value.get(lang)
    return value


def has_bi(obj) -> bool:
    """Whether a JSON object holds at least one Bi."""
    if isinstance(obj, Bi):
        return True
    if isinstance(obj, dict):
        return any(has_bi(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return any(has_bi(v) for v in obj)
    return False


def in_lang(obj, lang: str):
    """The JSON object `obj` with every Bi in it replaced by its text in `lang`. French: `obj` itself (a Bi is already
    the French text). English: a copy of the containers that hold a Bi, the others shared (never modified here)."""
    if lang != "en":
        return obj
    return _en(obj)


def _en(obj):
    if isinstance(obj, Bi):
        return obj.en
    if isinstance(obj, dict):
        out, changed = {}, False
        for k, v in obj.items():
            w = _en(v)
            changed = changed or w is not v
            out[k] = w
        return out if changed else obj
    if isinstance(obj, (list, tuple)):
        items = [_en(v) for v in obj]
        if any(a is not b for a, b in zip(items, obj)):
            return items if isinstance(obj, list) else tuple(items)
        return obj
    return obj
