"""Custom criteria: properties the household describes in one sentence (docs/ARCHITECTURE.md §8.3).

    customcrit.entries(household, deploy)    # registry entries, already resolved (§9.3)
    customcrit.served(conn, household)       # {listing_id: {criterion id: value}} for the page (§8.9)
    customcrit.detail(conn, household, id)   # custom_detail of one listing (value, evidence…), for api/listing
    customcrit.add / update / archive        # writes of dashboard.db (routes and command line alike)
    customcrit.run(cfg, …)                   # `python -m appart criteria eval`: what is missing, capped
    customcrit.handle_job(cfg, kind, payload)  # jobs criteria-eval and criteria-test

Four methods. `keyword`, `field` and `poi` never call a model: they read the listing's columns, its features, the
enrichment sheet already stored and the context files (features/context.py). `model` asks the enrichment model
(llm.call, section `criteria`, no tool), five listings per call, each answer checked against the listing's own data
(`accept`). Without a model (`[enrich] enabled = false`) the `model` criteria are served `available: false`.

Storage: definitions in dashboard.db (custom_criteria, web/dash/schema.py), evaluations in appart.db
(criteria_evals, keyed by listing and version). A row is valid when status = 'ok' and, for `model`, its input_hash is
the listing's enrichments.input_hash today; the methods without a model are recomputed at every run (seconds), so a
stale row of theirs lives at most until the next run.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from .texts import Bi

log = logging.getLogger("appart.customcrit")

EVAL_VERSION = 1                         # changes every version: bump when the evaluation itself changes
ID_RE = re.compile(r"^x_[a-z0-9]+(_[a-z0-9]+)*$")
ID_MAX = 32
ANSWERS = ("tri", "scale", "number", "enum")
PAGE_ANSWERS = ("tri", "scale")          # origin `page`: custom_criteria's CHECK allows only these (schema.py)
POLARITIES = ("good", "bad")
METHODS = ("model", "keyword", "field", "poi", "module")
PAGE_METHODS = ("model", "keyword", "field", "poi")
MODES = ("weight", "like", "info")
ORIGINS = ("page", "disk")
GROUPS = ("Logement", "Quartier", "Prix", "Trajets")
STATES = ("active", "off")
# Columns of the custom_criteria table (web/dash/schema.py), the keys of household.load().custom
COLUMNS = ("id", "label", "phrase", "grp", "answer", "polarity", "method", "spec", "uses_photos", "cut_default",
           "default_weight", "version", "state", "position", "created_by", "created_at", "updated_at", "archived_at")
LABEL_MAX, PHRASE_MAX, EVIDENCE_MAX = 40, 200, 200
PURGE_DAYS = 30
COVERAGE_TTL = 60.0
DEFAULTS = {"max_active": 8, "batch_size": 5, "per_run_cap": 20, "timeout_seconds": 180, "min_confidence": 0.4,
            "tests_per_day": 20, "test_sample": 5, "max_description_chars": 6000, "model": "sonnet",
            # analysers (§8.8): photo calls, daily cap, photos per call, limits, module time
            "photo_per_run_cap": 10, "calls_per_day": 150, "max_photos": 4, "max_model": 8, "max_total": 30,
            "module_seconds": 120}
# Texts shown by the page carry their English version (appart.texts.Bi: French everywhere else)
PHOTOS_REFUSED = Bi("non disponible dans cette version (relecture des photos par critère)",
                    "not available in this version (photo reading per criterion)")
SCHOOL_REFUSED = Bi("la distance à une école n'est pas disponible dans cette version (aucune école dans les données "
                    "de la région) ; la méthode « model » lit seulement ce que l'annonce écrit",
                    "the distance to a school is not available in this version (no school in the region's data); "
                    "the “model” method only reads what the listing says")
METHOD_TEXT = {"model": Bi("lu par le modèle", "read by the model"),
               "keyword": Bi("mot-clé dans le texte", "keyword in the text"),
               "field": Bi("donnée de l'annonce", "listing data"), "poi": Bi("distance à un lieu", "distance to a place"),
               "photos": Bi("photos lues par le modèle", "photos read by the model"),
               "plan": Bi("plan lu par le modèle", "floor plan read by the model"),
               "module": Bi("calculé par un module du serveur", "computed by a server module"), "none": ""}
ANALYZER_TEXT = {"text": Bi("texte lu par le modèle", "text read by the model"),
                 "photos": Bi("photos lues par le modèle", "photos read by the model"),
                 "plan": Bi("plan lu par le modèle", "floor plan read by the model"),
                 "field": Bi("donnée de l'annonce", "listing data"),
                 "keyword": Bi("mot-clé dans le texte", "keyword in the text"),
                 "poi": Bi("distance à un lieu", "distance to a place")}
NUMBER_EXPECTED = Bi("nombre attendu", "number expected")
LETTER_EXPECTED = Bi("lettre de A à G attendue", "letter from A to G expected")

# ---- FIELD_PATHS (§8.5): path -> (type, origin) ---------------------------------------------------------------------
# types: int, num, bool, yesno ('yes'/'no'), letter (A < G), text. Origins: listing (its column), feature
# (features.data), sheet (enrichments.data[k].value), home (enrichments.data.home…). dest.<id>.minutes: features_dest.
FIELD_PATHS = {
    "floor": ("int", "listing"), "floors_in_building": ("int", "listing"),
    "elevator": ("bool", "listing"), "cellar": ("bool", "listing"), "balcony": ("bool", "listing"),
    "terrace": ("bool", "listing"), "air_conditioning": ("bool", "listing"), "parking": ("yesno", "listing"),
    "year_built": ("int", "listing"), "surface": ("num", "listing"), "rooms": ("int", "listing"),
    "bedrooms": ("int", "listing"), "dpe": ("letter", "listing"), "ges": ("letter", "listing"),
    "property_type": ("text", "listing"),
    "sheet.kitchen_layout": ("text", "sheet"), "sheet.kitchen_equipped": ("text", "sheet"),
    "sheet.cooling": ("text", "sheet"), "sheet.through": ("text", "sheet"), "sheet.top_floor": ("text", "sheet"),
    "sheet.under_roof": ("text", "sheet"),
    "sheet.building_period": ("text", "sheet"), "sheet.renovated_or_recent": ("text", "sheet"),
    "home.wc_separate": ("bool", "home"), "home.bathroom_count": ("int", "home"),
    "home.bedroom_count": ("int", "home"), "home.living_m2": ("num", "home"),
    "home.main_bedroom_m2": ("num", "home"), "home.has_entrance": ("bool", "home"),
    "home.heating_mode": ("text", "home"), "home.heating_energy": ("text", "home"),
    "home.outdoor.kind": ("text", "home"), "home.outdoor.m2": ("num", "home"),
}
DEST_PATH = re.compile(r"^dest\.([a-z][a-z0-9_]{0,40})\.minutes$")
OPS = ("==", "!=", ">=", "<=", ">", "<", "in")
LETTERS = "ABCDEFG"
UNKNOWN_WORDS = ("unknown", "inconnu", "inconnue", "")
# poi categories: grids of Context (features/context.py), `park` (polygons), `station` (features.data.stations)
POI_GRIDS = {"supermarket": "supermarket", "superette": "superette", "organic": "organic", "pharmacy": "pharmacy",
             "bakery": "bakery", "restaurant": "restaurants_cafes_bars", "fast_food": "fast_food", "market": "market",
             "culture": "culture", "sport": "sport", "pool": "pool", "pitch": "pitch"}
POI_CATEGORIES = tuple(POI_GRIDS) + ("park", "station")
POI_TEXT = {"supermarket": "un supermarché", "superette": "une supérette", "organic": "un magasin bio",
            "pharmacy": "une pharmacie", "bakery": "une boulangerie", "restaurant": "un restaurant, café ou bar",
            "fast_food": "une restauration rapide", "market": "un marché", "culture": "un lieu culturel",
            "sport": "un équipement sportif", "pool": "une piscine", "pitch": "un terrain de sport",
            "park": "un parc ou jardin", "station": "une gare"}
POI_TEXT_EN = {"supermarket": "a supermarket", "superette": "a convenience store", "organic": "an organic shop",
               "pharmacy": "a pharmacy", "bakery": "a bakery", "restaurant": "a restaurant, café or bar",
               "fast_food": "a fast-food outlet", "market": "a market", "culture": "a cultural venue",
               "sport": "a sports facility", "pool": "a swimming pool", "pitch": "a sports pitch",
               "park": "a park or garden", "station": "a station"}
SCHOOL_WORDS = ("school", "ecole", "école", "college", "collège", "lycee", "lycée", "creche", "crèche")
POI_SEARCH_KM = 8.0
PARK_SEARCH_KM = 3.0


class Refused(Exception):
    """A write refused: [{"path", "message"}] (nothing written)."""

    def __init__(self, errors: list[dict]):
        super().__init__("; ".join(f"{e['path'] or '(racine)'} : {e['message']}" for e in errors))
        self.errors = errors


class Limit(Exception):
    """More active custom criteria than [criteria] max_active."""

    def __init__(self, max_active: int):
        super().__init__(f"au plus {max_active} critères personnalisés actifs : désactivez-en un d'abord")
        self.max = max_active


class Stale(Exception):
    """The revision written against is not the household's any more."""

    def __init__(self, revision: int):
        super().__init__(f"révision périmée (actuelle : {revision})")
        self.revision = revision


class NotFound(Exception):
    """No custom criterion of this id (or an archived one)."""


# ------------------------------------------------------------------------------------------------------------- pure
def slug_id(label: str, taken=()) -> str:
    """`x_` + the label in ASCII, lower case, words joined by `_`, 32 characters at most; `_2`, `_3`… when the id is
    already taken (an archived id stays taken: an id is never reused). A label without any letter or digit gives
    `x_critere`."""
    text = unicodedata.normalize("NFKD", str(label or "")).encode("ascii", "ignore").decode("ascii").lower()
    words = re.findall(r"[a-z0-9]+", text)
    base = "x_" + "_".join(words) if words else "x_critere"
    base = _cut(base, ID_MAX)
    taken = set(taken or ())
    if base not in taken:
        return base
    n = 2
    while True:
        suffix = f"_{n}"
        cand = _cut(base, ID_MAX - len(suffix)) + suffix
        if cand not in taken:
            return cand
        n += 1


def _cut(ident: str, size: int) -> str:
    """At most `size` characters, never ending on `_`."""
    return ident[:size].rstrip("_")


def normalize_phrase(phrase: str) -> str:
    """The phrase as it enters the version: NFC, spaces collapsed, lower case, trailing dot dropped."""
    text = " ".join(unicodedata.normalize("NFC", str(phrase or "")).split()).lower()
    return text.rstrip(" .")


def version(crit) -> str:
    """sha256(json([EVAL_VERSION, method, answer, normalised phrase, spec, uses_photos]))[:16] (§8.3). The phrase
    only counts for `model`; label, polarity, cut, weight, group, position and state never change it. `crit`: a row of
    custom_criteria (spec as JSON text) or a dict of the API (spec as an object)."""
    method = crit.get("method") or "model"
    spec = crit.get("spec")
    if isinstance(spec, str):
        try:
            spec = json.loads(spec) if spec.strip() else {}
        except ValueError:
            spec = {}
    phrase = normalize_phrase(crit.get("phrase", "")) if method == "model" else None
    doc = [EVAL_VERSION, method, crit.get("answer") or "tri", phrase, spec or {}, bool(crit.get("uses_photos"))]
    blob = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------------------------------------ settings
def conf(cfg=None) -> dict:
    """[criteria] as it applies: defaults.toml, then [advanced.criteria] of affut.toml. `cfg`: an app Config (its raw
    already layered), a Deploy, or None (the current deploy)."""
    out = dict(DEFAULTS)
    if cfg is not None and not hasattr(cfg, "service_enabled"):
        raw = getattr(cfg, "raw", None) or {}
        if isinstance(raw.get("criteria"), dict):
            out.update(raw["criteria"])
            return _aliases(out, raw["criteria"])
    try:
        from . import deploy as deploy_mod
        out.update(deploy_mod.read_toml(deploy_mod.DEFAULTS_FILE).get("criteria", {}))
        d = cfg if cfg is not None and hasattr(cfg, "service_enabled") else deploy_mod.get()
        given = dict(deploy_mod.read_toml(deploy_mod.DEFAULTS_FILE).get("criteria", {}))
        given.update(((d.raw.get("advanced") or {}).get("criteria")) or {})
        out.update(((d.raw.get("advanced") or {}).get("criteria")) or {})
        return _aliases(out, given)
    except Exception:  # noqa: BLE001 - no readable configuration: the defaults
        pass
    return out


def _aliases(out: dict, given: dict) -> dict:
    """`max_model` is the new name of `max_active` (§8.4): the one given wins, both are set."""
    if "max_model" not in given and "max_active" in given:
        out["max_model"] = given["max_active"]
    elif "max_model" in given and "max_active" not in given:
        out["max_active"] = given["max_model"]
    return out


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_text(value, size: int) -> str:
    """Control and format characters removed, spaces collapsed, at most `size` characters."""
    text = "".join(ch if unicodedata.category(ch)[0] != "C" else " "
                   for ch in unicodedata.normalize("NFC", str(value or "")))
    return " ".join(text.split())[:size]


def _spec_obj(spec):
    if spec is None:
        return {}
    if isinstance(spec, str):
        try:
            spec = json.loads(spec) if spec.strip() else {}
        except ValueError:
            return None
    return spec if isinstance(spec, dict) else None


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


# ------------------------------------------------------------------------------------------------ validation
def _path_type(path) -> str | None:
    if not isinstance(path, str):
        return None
    if path in FIELD_PATHS:
        return FIELD_PATHS[path][0]
    return "num" if DEST_PATH.match(path) else None


def _num_of(v, kind):
    """A comparable number: letters A..G -> 1..7; None when not comparable."""
    if kind == "letter":
        if isinstance(v, str) and len(v.strip()) == 1 and v.strip().upper() in LETTERS:
            return LETTERS.index(v.strip().upper()) + 1
        return None
    return float(v) if _is_num(v) else None


def spec_errors(method: str, answer: str, spec) -> list[dict]:
    """Errors of a method's parameters (paths under `spec`). `model` takes {}."""
    errs: list[dict] = []

    def e(path, msg):
        errs.append({"path": "spec" + (f".{path}" if path else ""), "message": msg})

    if not isinstance(spec, dict):
        e("", Bi("objet JSON attendu", "JSON object expected"))
        return errs
    if method == "model":
        if spec:
            e("", Bi("la méthode « model » ne prend aucun paramètre ({})", "the “model” method takes no parameter ({})"))
    elif method == "keyword":
        for k in spec:
            if k not in ("any", "none", "absent"):
                e(k, Bi("clé inconnue (any, none, absent)", "unknown key (any, none, absent)"))
        for k in ("any", "none"):
            v = spec.get(k, [])
            if not isinstance(v, list) or len(v) > 20 or not all(isinstance(x, str) and fold(x) for x in v):
                e(k, Bi("liste de 20 expressions au plus, chacune avec au moins une lettre ou un chiffre",
                         "list of at most 20 expressions, each with at least one letter or digit"))
            elif any(len(x) > 80 for x in v):
                e(k, Bi("80 caractères au plus par expression", "at most 80 characters per expression"))
        if not (spec.get("any") or spec.get("none")):
            e("any", Bi("au moins une expression dans « any » ou « none »", "at least one expression in “any” or “none”"))
        if spec.get("absent", "unknown") not in ("unknown", "no"):
            e("absent", Bi("« unknown » ou « no »", "“unknown” or “no”"))
    elif method == "field":
        kind = _path_type(spec.get("path"))
        if kind is None:
            e("path", Bi("chemin inconnu : voir customcrit.FIELD_PATHS (floor, dpe, sheet.kitchen_layout, "
                         "dest.<id>.minutes…)",
                         "unknown path: see customcrit.FIELD_PATHS (floor, dpe, sheet.kitchen_layout, dest.<id>.minutes…)"))
            return errs
        for k in spec:
            if k not in ("path", "op", "value", "zero", "full"):
                e(k, Bi("clé inconnue (path, op, value ; pour une note : zero, full)",
                         "unknown key (path, op, value; for a score: zero, full)"))
        if answer == "scale":
            if kind not in ("int", "num", "letter"):
                e("path", Bi("une note demande une valeur numérique ou une lettre (dpe, ges)",
                             "a score needs a numeric value or a letter (dpe, ges)"))
                return errs
            for k in ("zero", "full"):
                if _num_of(spec.get(k), kind) is None:
                    e(k, NUMBER_EXPECTED if kind != "letter" else LETTER_EXPECTED)
            if not errs and _num_of(spec["zero"], kind) == _num_of(spec["full"], kind):
                e("full", Bi("doit différer de « zero »", "must differ from “zero”"))
        else:
            op = spec.get("op")
            if op not in OPS:
                e("op", Bi("opérateur parmi " + ", ".join(OPS), "operator among " + ", ".join(OPS)))
            elif "value" not in spec:
                e("value", Bi("valeur attendue", "value expected"))
            elif op == "in":
                if not isinstance(spec["value"], list) or not spec["value"]:
                    e("value", Bi("liste attendue avec « in »", "list expected with “in”"))
            elif op in (">=", "<=", ">", "<") and _num_of(spec["value"], kind) is None:
                e("value", NUMBER_EXPECTED if kind != "letter" else LETTER_EXPECTED)
    elif method == "poi":
        cat = str(spec.get("category") or "")
        if any(w in cat.lower() for w in SCHOOL_WORDS):
            e("category", SCHOOL_REFUSED)
            return errs
        if cat not in POI_CATEGORIES:
            e("category", Bi("catégorie parmi " + ", ".join(POI_CATEGORIES), "category among " + ", ".join(POI_CATEGORIES)))
        for k in spec:
            if k not in ("category", "max_walk_min", "full_min", "zero_min"):
                e(k, Bi("clé inconnue (category, max_walk_min ; pour une note : full_min, zero_min)",
                         "unknown key (category, max_walk_min; for a score: full_min, zero_min)"))
        if answer == "scale":
            full, zero = spec.get("full_min"), spec.get("zero_min")
            if not _is_num(full) or not _is_num(zero) or not 0 <= full < zero <= 120:
                e("zero_min", Bi("minutes à pied : 0 ≤ full_min < zero_min ≤ 120", "walking minutes: 0 ≤ full_min < zero_min ≤ 120"))
        elif not _is_num(spec.get("max_walk_min")) or not 0 < spec["max_walk_min"] <= 120:
            e("max_walk_min", Bi("minutes à pied, de 1 à 120", "walking minutes, from 1 to 120"))
    return errs


FIELD_KEYS = ("id", "label", "phrase", "answer", "polarity", "method", "spec", "cut", "weight", "group",
              "uses_photos", "state", "position")


def clean_fields(fields: dict, partial: bool = False) -> tuple[dict, list[dict]]:
    """The API / command-line body of a criterion, checked: (clean, errors). Keys: FIELD_KEYS. `partial`: only the
    keys given (an update; the merged whole is checked again)."""
    errs: list[dict] = []
    out: dict = {}
    if not isinstance(fields, dict):
        return {}, [{"path": "", "message": Bi("objet JSON attendu", "JSON object expected")}]
    for k in fields:
        if k not in FIELD_KEYS:
            errs.append({"path": k, "message": Bi("clé inconnue", "unknown key")})
    for key, size in (("label", LABEL_MAX), ("phrase", PHRASE_MAX)):
        if key in fields or not partial:
            text = _clean_text(fields.get(key), 10_000)
            if not text:
                errs.append({"path": key, "message": Bi("vide", "empty")})
            elif len(text) > size:
                errs.append({"path": key, "message": Bi(f"{size} caractères au plus", f"at most {size} characters")})
            out[key] = text[:size]
    for key, allowed, default in (("answer", PAGE_ANSWERS, "tri"), ("polarity", POLARITIES, "good"),
                                  ("method", PAGE_METHODS, "model"), ("group", GROUPS, "Logement"),
                                  ("state", STATES, "active")):
        if key in fields or not partial:
            v = fields.get(key)
            v = default if v is None else v
            if v not in allowed:
                server = v in ANSWERS + METHODS
                more = (" (« number », « enum » et « module » : critère écrit sur le serveur, "
                        "python -m appart criteria new)") if server else ""
                more_en = (" (“number”, “enum” and “module”: a criterion written on the server, "
                           "python -m appart criteria new)") if server else ""
                errs.append({"path": key, "message": Bi("valeur parmi " + ", ".join(allowed) + more,
                                                        "value among " + ", ".join(allowed) + more_en)})
            out[key] = v
    if "spec" in fields or not partial:
        spec = _spec_obj(fields.get("spec"))
        if spec is None:
            errs.append({"path": "spec", "message": Bi("objet JSON attendu", "JSON object expected")})
            spec = {}
        out["spec"] = spec
    for key in ("cut", "uses_photos"):
        if key in fields or not partial:
            v = fields.get(key)
            v = False if v is None else v
            if not isinstance(v, bool):
                errs.append({"path": key, "message": Bi("vrai ou faux", "true or false")})
            out[key] = v is True
    if out.get("uses_photos"):
        errs.append({"path": "uses_photos", "message": PHOTOS_REFUSED})
    if "weight" in fields or not partial:
        w = fields.get("weight")
        w = 4 if w is None else w
        if not _is_num(w) or not 0 <= w <= 100:
            errs.append({"path": "weight", "message": Bi("nombre de 0 à 100", "number from 0 to 100")})
            w = 4
        out["weight"] = float(w)
    if "position" in fields:
        p = fields["position"]
        if not isinstance(p, int) or isinstance(p, bool) or p < 0:
            errs.append({"path": "position", "message": Bi("entier positif ou nul", "integer, zero or more")})
        else:
            out["position"] = p
    if fields.get("id") is not None:
        cid = fields["id"]
        if not isinstance(cid, str) or not ID_RE.match(cid) or len(cid) > ID_MAX:
            errs.append({"path": "id", "message": Bi("x_ suivi de minuscules, chiffres et _ (32 caractères au plus)",
                                                     "x_ followed by lower-case letters, digits and _ (at most 32 characters)")})
        else:
            out["id"] = cid
    if not partial and not any(e["path"] in ("method", "answer", "spec") for e in errs):
        errs += spec_errors(out["method"], out["answer"], out["spec"])
    return out, errs


def _row_to_fields(row: dict) -> dict:
    return {"label": row["label"], "phrase": row["phrase"], "answer": row["answer"], "polarity": row["polarity"],
            "method": row["method"], "spec": _spec_obj(row.get("spec")) or {}, "cut": bool(row["cut_default"]),
            "weight": float(row["default_weight"]), "group": row["grp"], "uses_photos": bool(row["uses_photos"]),
            "state": row["state"]}


def public(row: dict) -> dict:
    """A custom_criteria row as the API and the command line show it."""
    out = {"id": row["id"], **_row_to_fields(row), "position": row.get("position"),
           "version": row.get("version") or version(row), "method_text": METHOD_TEXT.get(row["method"], ""),
           "explain": explain(row)}
    for k in ("created_by", "created_at", "updated_at", "archived_at"):
        if k in row:
            out[k] = row[k]
    return out


# ------------------------------------------------------------------------------------------------ writes
def rows(conn, archived: bool = True) -> list[dict]:
    """custom_criteria rows (spec as JSON text), by position."""
    sql = "SELECT * FROM custom_criteria" + ("" if archived else " WHERE archived_at IS NULL") + " ORDER BY position, id"
    return [dict(r) for r in conn.execute(sql)]


def revision(conn) -> int:
    r = conn.execute("SELECT revision FROM household_settings WHERE id = 1").fetchone()
    return int(r[0]) if r is not None else 0


def _bump(conn, by: str, now: str) -> int:
    """household_settings.revision + 1 (the row written with the defaults when missing), updated_by = `by`."""
    rev = revision(conn)
    if conn.execute("SELECT 1 FROM household_settings WHERE id = 1").fetchone() is None:
        from . import household as household_mod
        data = household_mod.default_settings(True)
        conn.execute("INSERT INTO household_settings(id, data, revision, updated_at, updated_by) VALUES (1, ?, ?, ?, ?)",
                     (json.dumps(data, ensure_ascii=False, separators=(",", ":")), rev + 1, now, by))
    else:
        conn.execute("UPDATE household_settings SET revision = revision + 1, updated_at = ?, updated_by = ? "
                     "WHERE id = 1", (now, by))
    return rev + 1


def _transaction(conn, work):
    conn.execute("BEGIN IMMEDIATE")
    try:
        out = work()
        if conn.in_transaction:
            conn.execute("COMMIT")
        return out
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _enqueue_eval(conn, criterion_id: str, by: str) -> list[dict]:
    """Job criteria-eval of one criterion (jobs.enqueue commits the transaction): [{id, kind}]."""
    from . import jobs as jobs_mod
    payload = {"criterion_id": criterion_id}
    jid = jobs_mod.enqueue(conn, "criteria-eval", payload, by)
    if jid is None:
        r = conn.execute("SELECT id FROM jobs WHERE dedup_key = ? AND state = 'pending'",
                         (jobs_mod.dedup_key("criteria-eval", payload),)).fetchone()
        jid = r[0] if r is not None else None
    return [{"id": jid, "kind": "criteria-eval"}]


def _check_revision(conn, expect) -> None:
    if expect is None:
        return
    rev = revision(conn)
    if str(expect).strip('"') != str(rev):
        raise Stale(rev)


def _active_count(rs, but: str | None = None) -> int:
    return sum(1 for r in rs if r["archived_at"] is None and r["state"] == "active" and r["id"] != but)


def _renumber(conn, order: list[str]) -> None:
    for i, cid in enumerate(order):
        conn.execute("UPDATE custom_criteria SET position = ? WHERE id = ? AND position != ?", (i, cid, i))


def _max(max_active) -> int:
    return int(max_active if max_active is not None else conf().get("max_active", 8))


def add(conn, fields: dict, by: str, *, expect_revision=None, max_active: int | None = None,
        now: str | None = None) -> dict:
    """Create a custom criterion in dashboard.db (`conn`), revision + 1, job criteria-eval when active:
    {"criterion", "revision", "jobs"}. Raises Refused (invalid, nothing written), Limit, Stale."""
    clean, errs = clean_fields(fields)
    if errs:
        raise Refused(errs)
    now = now or _now()
    limit = _max(max_active)

    def work():
        _check_revision(conn, expect_revision)
        rs = rows(conn)
        taken = {r["id"] for r in rs}
        if clean.get("id"):
            if clean["id"] in taken:
                raise Refused([{"path": "id", "message": Bi(f"identifiant déjà pris (jamais réutilisé) : {clean['id']}",
                                                        f"identifier already taken (never reused): {clean['id']}")}])
            cid = clean["id"]
        else:
            cid = slug_id(clean["label"], taken)
        if clean["state"] == "active" and _active_count(rs) >= limit:
            raise Limit(limit)
        live = [r for r in rs if r["archived_at"] is None]
        row = {"id": cid, "label": clean["label"], "phrase": clean["phrase"], "grp": clean["group"],
               "answer": clean["answer"], "polarity": clean["polarity"], "method": clean["method"],
               "spec": json.dumps(clean["spec"], ensure_ascii=False, sort_keys=True),
               "uses_photos": int(clean["uses_photos"]), "cut_default": int(clean["cut"]),
               "default_weight": clean["weight"], "version": None, "state": clean["state"], "position": len(live),
               "created_by": by, "created_at": now, "updated_at": now, "archived_at": None}
        row["version"] = version(row)
        conn.execute(f"INSERT INTO custom_criteria({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
                     [row[k] for k in COLUMNS])
        if "position" in clean and clean["position"] < len(live):
            order = [r["id"] for r in live]
            order.insert(clean["position"], cid)
            _renumber(conn, order)
            row["position"] = clean["position"]
        rev = _bump(conn, by, now)
        jobs = _enqueue_eval(conn, cid, by) if row["state"] == "active" else []
        return {"criterion": public(row), "revision": rev, "jobs": jobs}

    return _transaction(conn, work)


def update(conn, criterion_id: str, fields: dict, by: str, *, expect_revision=None, max_active: int | None = None,
           now: str | None = None) -> dict:
    """Change a custom criterion (the keys given, `state` and `position` included). A new version enqueues
    criteria-eval; label, polarity, cut, weight, group, position and state never do. {"criterion", "revision",
    "jobs"}. Raises NotFound, Refused, Limit, Stale."""
    part, errs = clean_fields(fields, partial=True)
    if "id" in part and part["id"] != criterion_id:
        errs.append({"path": "id", "message": Bi("l'identifiant ne change pas", "the identifier cannot change")})
    if errs:
        raise Refused(errs)
    now = now or _now()
    limit = _max(max_active)

    def work():
        rs = rows(conn)
        old = next((r for r in rs if r["id"] == criterion_id), None)
        if old is None or old["archived_at"] is not None:
            raise NotFound(criterion_id)
        _check_revision(conn, expect_revision)
        merged = {**_row_to_fields(old), **{k: v for k, v in part.items() if k not in ("position", "id")}}
        clean, errs2 = clean_fields(merged)
        if errs2:
            raise Refused(errs2)
        if clean["state"] == "active" and old["state"] != "active" and _active_count(rs, criterion_id) >= limit:
            raise Limit(limit)
        new = dict(old, label=clean["label"], phrase=clean["phrase"], grp=clean["group"], answer=clean["answer"],
                   polarity=clean["polarity"], method=clean["method"],
                   spec=json.dumps(clean["spec"], ensure_ascii=False, sort_keys=True),
                   uses_photos=int(clean["uses_photos"]), cut_default=int(clean["cut"]),
                   default_weight=clean["weight"], state=clean["state"], updated_at=now)
        new["version"] = version(new)
        conn.execute("UPDATE custom_criteria SET label = ?, phrase = ?, grp = ?, answer = ?, polarity = ?, "
                     "method = ?, spec = ?, uses_photos = ?, cut_default = ?, default_weight = ?, version = ?, "
                     "state = ?, updated_at = ? WHERE id = ?",
                     (new["label"], new["phrase"], new["grp"], new["answer"], new["polarity"], new["method"],
                      new["spec"], new["uses_photos"], new["cut_default"], new["default_weight"], new["version"],
                      new["state"], now, criterion_id))
        if "position" in part:
            order = [r["id"] for r in rs if r["archived_at"] is None and r["id"] != criterion_id]
            pos = min(part["position"], len(order))
            order.insert(pos, criterion_id)
            _renumber(conn, order)
            new["position"] = pos
        rev = _bump(conn, by, now)
        changed = new["version"] != old["version"] or (new["state"] == "active" and old["state"] != "active")
        jobs = _enqueue_eval(conn, criterion_id, by) if changed and new["state"] == "active" else []
        return {"criterion": public(new), "revision": rev, "jobs": jobs}

    return _transaction(conn, work)


def archive(conn, criterion_id: str, by: str, *, expect_revision=None, now: str | None = None) -> dict:
    """Archive a custom criterion (its id is never reused; its keys in the formulas are then ignored). No job.
    {"archived", "revision"}. Raises NotFound, Stale."""
    now = now or _now()

    def work():
        rs = rows(conn)
        old = next((r for r in rs if r["id"] == criterion_id), None)
        if old is None or old["archived_at"] is not None:
            raise NotFound(criterion_id)
        _check_revision(conn, expect_revision)
        conn.execute("UPDATE custom_criteria SET archived_at = ?, updated_at = ? WHERE id = ?",
                     (now, now, criterion_id))
        _renumber(conn, [r["id"] for r in rs if r["archived_at"] is None and r["id"] != criterion_id])
        return {"archived": criterion_id, "revision": _bump(conn, by, now)}

    return _transaction(conn, work)


# ------------------------------------------------------------------------------------------------ text helpers
_QUOTES = str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'", "«": '"', "»": '"', "“": '"', "”": '"', "„": '"',
                         " ": " ", " ": " ", "–": "-", "—": "-"})


def fold(text) -> str:
    """Lower case, accents removed, every non-alphanumeric character a space, spaces collapsed (keyword matching)."""
    t = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii").lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def norm_evidence(text) -> str:
    """Case, spaces and quotes normalised (evidence matching)."""
    t = unicodedata.normalize("NFKC", str(text or "")).translate(_QUOTES).lower()
    return " ".join(t.split())


def _short_hash(*parts) -> str:
    blob = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------------------------------------ listings
def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def group_rows(conn) -> dict[int, dict]:
    """{listing id: {"group", "kind", "flat"}} of every listing in a duplicate group (`listing_dups`, `dup_groups`,
    written by features/dedup.py): `group` "dup-<group id>" (the label of `features.dup_group`), `kind` "same" (one
    home published several times) or "lots" (twin lots of one programme, each lot its own flat), `flat`
    "flat-<smallest listing id of the flat>" (None for a lot of an older database without `flat_id`). {} without
    the tables."""
    if not {"listing_dups", "dup_groups"} <= _tables(conn):
        return {}
    has_flat = "flat_id" in {r[1] for r in conn.execute("PRAGMA table_info(listing_dups)")}
    out = {}
    for r in conn.execute("SELECT d.listing_id, d.group_id, g.kind, " + ("d.flat_id" if has_flat else "NULL")
                          + " FROM listing_dups d JOIN dup_groups g ON g.group_id = d.group_id"):
        lid, gid, kind, flat = r[0], r[1], r[2] if r[2] in ("same", "lots") else "same", r[3]
        if flat is None and kind == "same":
            flat = gid                                   # one home: the group is the flat
        out[lid] = {"group": f"dup-{gid}", "kind": kind, "flat": None if flat is None else f"flat-{flat}"}
    return out


def programme_rows(conn) -> dict[int, dict]:
    """{listing id: {"id", "lots", "listings"}} of the listings that belong to a new-build programme (table
    `programmes`, features/programme.py); {} without the table."""
    from .features import programme
    try:
        rows = programme.load_rows(conn)
    except (ValueError, TypeError):                      # an unreadable row: no programme rather than a failed run
        return {}
    return {lid: programme.of(row) for lid, row in rows.items() if isinstance(row, dict) and row.get("id")}


def relatives(conn, ids) -> list[int]:
    """The listings, whatever their status, that share a duplicate group or a programme with one of `ids` and are
    not among them (what `consolidate` receives besides the listings evaluated), in id order."""
    ids = {int(i) for i in ids}
    groups, progs = group_rows(conn), programme_rows(conn)
    g_of = {groups[i]["group"] for i in ids if i in groups}
    p_of = {progs[i]["id"] for i in ids if i in progs}
    more = {i for i, g in groups.items() if g["group"] in g_of} | {i for i, p in progs.items() if p["id"] in p_of}
    return sorted(more - ids)


def legacy_rows(conn) -> dict[int, dict]:
    """{listing id: frozen legacy data} (table legacy_fields, db.migrate_legacy_fields); {} without the table."""
    if "legacy_fields" not in _tables(conn):
        return {}
    out = {}
    for lid, data in conn.execute("SELECT listing_id, data FROM legacy_fields"):
        try:
            d = json.loads(data)
        except (TypeError, ValueError):
            continue
        if isinstance(d, dict) and d:
            out[lid] = d
    return out


def load_listings(conn, ids=None, limit: int | None = None) -> list[dict]:
    """Active listings (or the ids given, whatever their status, in that order), most recent first, each with
    `_sheet` (the enrichment sheet when its status is ok), `_enrich_hash`, `_features`, `_dup` (group_rows: its
    duplicate group and flat, None when published once), `_programme` (programme_rows: its new-build programme,
    None outside any) and `_legacy` (legacy_rows: frozen legacy data, None for a listing collected since)."""
    have = _tables(conn)
    joins, cols = "", "l.*"
    if "enrichments" in have:
        joins += " LEFT JOIN enrichments e ON e.listing_id = l.id"
        cols += ", e.status AS _e_status, e.input_hash AS _e_hash, e.data AS _e_data"
    if "features" in have:
        joins += " LEFT JOIN features f ON f.listing_id = l.id"
        cols += ", f.data AS _f_data"
    if ids is not None:
        ids = [int(i) for i in ids]
        if not ids:
            return []
        where, args = f"l.id IN ({','.join('?' * len(ids))})", ids
    else:
        where, args = "l.status = 'active'", []
    sql = f"SELECT {cols} FROM listings l{joins} WHERE {where} ORDER BY l.first_seen_at DESC, l.id DESC"
    if limit:
        sql += f" LIMIT {int(limit)}"
    out = []
    groups, progs, legacy = group_rows(conn), programme_rows(conn), legacy_rows(conn)
    for r in conn.execute(sql, args):
        x = dict(r)
        x["_dup"], x["_programme"] = groups.get(x["id"]), progs.get(x["id"])
        x["_legacy"] = legacy.get(x["id"])
        sheet = None
        if x.pop("_e_status", None) == "ok" and x.get("_e_data"):
            try:
                sheet = json.loads(x["_e_data"])
            except ValueError:
                sheet = None
        x.pop("_e_data", None)
        x["_sheet"] = sheet if isinstance(sheet, dict) else None
        ehash = x.pop("_e_hash", None)
        x["_enrich_hash"] = ehash if x["_sheet"] is not None else None
        try:
            feat = json.loads(x.pop("_f_data", None) or "null")
        except ValueError:
            feat = None
        x["_features"] = feat if isinstance(feat, dict) else {}
        out.append(x)
    if ids is not None:
        order = {i: n for n, i in enumerate(ids)}
        out.sort(key=lambda x: order.get(x["id"], 0))
    return out


def _minutes_of(d):
    """Minutes of one features_dest row: its `minutes`, else the shortest `minutes` found one or two levels down."""
    if not isinstance(d, dict):
        return None
    if _is_num(d.get("minutes")):
        return float(d["minutes"])
    found = []
    for mode in d.values():
        if isinstance(mode, dict):
            if _is_num(mode.get("minutes")):
                found.append(float(mode["minutes"]))
            for part in mode.values():
                if isinstance(part, dict) and _is_num(part.get("minutes")):
                    found.append(float(part["minutes"]))
    return min(found) if found else None


class Ctx:
    """What one pass needs besides the listing: the minutes per destination, the context (poi), read when needed."""

    def __init__(self, conn, cfg=None):
        self.conn, self.cfg = conn, cfg
        self._dest: dict = {}
        self._context = False

    def dest(self, dest_id: str) -> dict:
        if dest_id not in self._dest:
            out = {}
            if "features_dest" in _tables(self.conn):
                for r in self.conn.execute("SELECT listing_id, data FROM features_dest WHERE destination_id = ?",
                                           (dest_id,)):
                    try:
                        m = _minutes_of(json.loads(r[1] or "null"))
                    except ValueError:
                        continue
                    if m is not None:
                        out[r[0]] = m
            self._dest[dest_id] = out
        return self._dest[dest_id]

    def context(self):
        if self._context is False:
            self._context = None
            if self.cfg is not None:
                try:
                    from .features.context import get_context
                    self._context = get_context(self.cfg)
                except Exception as e:  # noqa: BLE001 - no context files: the poi criteria answer unknown
                    log.warning("context not readable for the poi criteria (%s)", type(e).__name__)
        return self._context


def eligible(method: str, l: dict) -> bool:
    """Whether a method can evaluate a listing: model needs an enrichment sheet, keyword a description."""
    if method == "model":
        return l.get("_sheet") is not None
    if method == "keyword":
        return bool((l.get("description") or "").strip())
    return True


# ------------------------------------------------------------------------------------------------ methods without model
def read_path(path: str, l: dict, ctx: Ctx):
    """The value at a FIELD_PATHS path; None when absent or unknown."""
    m = DEST_PATH.match(path)
    if m:
        return ctx.dest(m.group(1)).get(l["id"])
    kind, origin = FIELD_PATHS[path]
    if origin == "listing":
        v = l.get(path)
    else:
        sheet = l.get("_sheet") or {}
        if origin == "sheet":
            node = sheet.get(path.split(".", 1)[1])
            v = node.get("value") if isinstance(node, dict) else node
        else:
            node = sheet.get("home")
            for part in path.split(".")[1:]:
                node = node.get(part) if isinstance(node, dict) else None
            v = node
    if v is None or (isinstance(v, str) and v.strip().lower() in UNKNOWN_WORDS):
        return None
    if kind == "bool" and isinstance(v, int) and not isinstance(v, bool):
        v = bool(v)
    if kind == "letter":
        v = str(v).strip().upper()[:1]
        return v if v in LETTERS else None
    return v


def _eq(kind: str, v, ref) -> bool:
    def yn(x):
        if isinstance(x, bool):
            return "yes" if x else "no"
        x = str(x).strip().lower()
        return {"true": "yes", "oui": "yes", "1": "yes", "false": "no", "non": "no", "0": "no"}.get(x, x)
    if kind in ("yesno", "bool"):
        return yn(v) == yn(ref)
    if kind == "letter":
        return _num_of(v, kind) is not None and _num_of(v, kind) == _num_of(ref, kind)
    if _is_num(v) and _is_num(ref):
        return float(v) == float(ref)
    return str(v).strip().lower() == str(ref).strip().lower()


def _cmp(kind: str, v, op: str, ref) -> bool | None:
    if op == "in":
        return any(_eq(kind, v, r) for r in (ref if isinstance(ref, list) else [ref]))
    if op in ("==", "!="):
        eq = _eq(kind, v, ref)
        return eq if op == "==" else not eq
    a, b = _num_of(v, kind), _num_of(ref, kind)
    if a is None or b is None:
        return None
    return {">=": a >= b, "<=": a <= b, ">": a > b, "<": a < b}[op]


def _linear(x: float, zero: float, full: float) -> float:
    return max(0.0, min(1.0, (x - zero) / (full - zero)))


def _out(value: str, score, evidence: str, hash_: str) -> dict:
    # a text of the method itself (Bi) keeps its English version for a trial (served at once, never stored as such)
    shown = evidence if isinstance(evidence, Bi) and len(evidence) <= EVIDENCE_MAX else str(evidence or "")[:EVIDENCE_MAX]
    return {"status": "ok", "value": value, "score": score, "confidence": 1.0 if value != "unknown" else 0.0,
            "evidence": shown, "input_hash": hash_, "error": None}


def _tri(ok, evidence: str, hash_: str) -> dict:
    if ok is None:
        return _out("unknown", None, evidence, hash_)
    return _out("yes" if ok else "no", 1.0 if ok else 0.0, evidence, hash_)


def _from_score(t, evidence: str, hash_: str) -> dict:
    t = round(max(0.0, min(1.0, float(t))), 4)
    return _out("yes" if t >= 0.5 else "no", t, evidence, hash_)


def eval_keyword(crit: dict, l: dict) -> dict | None:
    """Words of `any` -> yes, of `none` -> no, both -> unknown, neither -> `absent` (unknown by default). Title and
    description, accents and case ignored, whole words. None without a description (not eligible)."""
    spec = _spec_obj(crit.get("spec")) or {}
    title, desc = l.get("title") or "", l.get("description") or ""
    if not desc.strip():
        return None
    text = f" {fold(title + ' ' + desc)} "
    h = _short_hash(title, desc)

    def found(terms):
        return [t for t in terms if fold(t) and f" {fold(t)} " in text]
    yes, no = found(spec.get("any") or []), found(spec.get("none") or [])
    if yes and no:
        return _out("unknown", None, Bi(f"« {yes[0]} » et « {no[0]} »", f"“{yes[0]}” and “{no[0]}”"), h)
    if yes:
        return _tri(True, yes[0], h)
    if no:
        return _tri(False, no[0], h)
    if spec.get("absent") == "no":
        return _tri(False, Bi("aucune des expressions", "none of the expressions"), h)
    return _out("unknown", None, "", h)


def eval_field(crit: dict, l: dict, ctx: Ctx) -> dict:
    """A value of FIELD_PATHS compared (tri) or placed between `zero` and `full` (scale). Absent -> unknown."""
    spec = _spec_obj(crit.get("spec")) or {}
    path = spec["path"]
    kind = _path_type(path)
    v = read_path(path, l, ctx)
    h = _short_hash(path, v)
    if v is None:
        return _out("unknown", None, "", h)
    shown = f"{path} = {v}"
    if crit.get("answer") == "scale":
        x = _num_of(v, kind)
        if x is None:
            return _out("unknown", None, shown, h)
        return _from_score(_linear(x, _num_of(spec["zero"], kind), _num_of(spec["full"], kind)), shown, h)
    return _tri(_cmp(kind, v, spec["op"], spec.get("value")), shown, h)


def _walk_of(ctx: Ctx, category: str, l: dict):
    """(walk_min, walk_min_min, walk_min_max) to the nearest place of the category; walk_min = inf when nothing is
    within the search radius; None when not computable (no position, town-level position, no data)."""
    if l.get("lat") is None or l.get("lon") is None or l.get("geo_precision_m") is None:
        return None
    if category == "station":
        st = (l.get("_features") or {}).get("stations")
        slots = [s for s in (st.values() if isinstance(st, dict) else ()) if isinstance(s, dict)
                 and _is_num(s.get("walk_min"))]
        if not slots:
            return None
        best = min(slots, key=lambda s: s["walk_min"])
        return best["walk_min"], best.get("walk_min_min", best["walk_min"]), best.get("walk_min_max", best["walk_min"])
    c = ctx.context()
    if c is None:
        return None
    if l.get("insee") and getattr(c, "scope", None) and l["insee"] not in c.scope:
        return None                                    # outside the zone's communes: the data may not cover it
    lat, lon, prec = float(l["lat"]), float(l["lon"]), l.get("geo_precision_m")
    if category == "park":
        if not c.parks:
            return None
        hit = min(c._near_shapes(c.parks, lat, lon, PARK_SEARCH_KM), key=lambda t: t[0], default=None)
        radius = PARK_SEARCH_KM
    else:
        grid = c.grids.get(POI_GRIDS[category])
        if grid is None or not grid.cells:
            return None
        hit = grid.nearest(lat, lon, POI_SEARCH_KM)
        radius = POI_SEARCH_KM
    if hit is None:
        return math.inf, c._walk(max(0.0, radius - float(prec or 0) / 1000.0)), math.inf
    d = c._dist(hit[0], prec)
    return d["walk_min"], d["walk_min_min"], d["walk_min_max"]


def eval_poi(crit: dict, l: dict, ctx: Ctx) -> dict:
    """Walking minutes (estimate, both bounds of the position's blur) to the nearest place of a category. Tri: yes
    when even the far bound is within max_walk_min, no when even the near bound is beyond, else unknown. Scale: the
    degree at both bounds, unknown when they differ by more than 0.25."""
    spec = _spec_obj(crit.get("spec")) or {}
    cat = spec["category"]
    w = _walk_of(ctx, cat, l)
    h = _short_hash(cat, w)
    if w is None:
        return _out("unknown", None, "", h)
    mid, lo, hi = w
    lo = mid if lo is None else lo
    hi = mid if hi is None else hi
    what, what_en = POI_TEXT.get(cat, cat), POI_TEXT_EN.get(cat, cat)
    shown = (Bi(f"{what} à environ {round(mid)} min à pied (estimation)",
                f"{what_en} about {round(mid)} min away on foot (estimate)") if math.isfinite(mid)
             else Bi(f"{what} : aucun à portée", f"{what_en}: none within reach"))
    if crit.get("answer") == "scale":
        full, zero = float(spec["full_min"]), float(spec["zero_min"])
        a, b = _linear(lo, zero, full), _linear(hi, zero, full)
        if abs(a - b) > 0.25:
            return _out("unknown", None, shown, h)
        return _from_score((a + b) / 2, shown, h)
    limit = float(spec["max_walk_min"])
    if hi <= limit:
        return _tri(True, shown, h)
    if lo > limit:
        return _tri(False, shown, h)
    return _out("unknown", None, shown, h)


def evaluate_plain(crit: dict, l: dict, ctx: Ctx) -> dict | None:
    """One listing by a method without model: {status, value, score, confidence, evidence, input_hash, error}, or
    None when the method cannot evaluate it (keyword without a description)."""
    method = crit.get("method")
    if method == "keyword":
        return eval_keyword(crit, l)
    if method == "field":
        return eval_field(crit, l, ctx)
    if method == "poi":
        return eval_poi(crit, l, ctx)
    raise ValueError(f"not a method without model: {method}")


# ------------------------------------------------------------------------------------------------ model method
# moved to analyzers.py, re-exported here: the former callers and tests keep their names
from .analyzers import (EVAL_SCHEMA, SYSTEM_PROMPT, Rejected, _haystack, _SHEET_FIELDS, accept,  # noqa: E402,F401
                        build_prompt, call_batch, evidence_found, listing_data)


# ------------------------------------------------------------------------------------------------ storage
def _write(conn, listing_id: int, version_: str, method: str, row: dict, model: str | None, now: str) -> None:
    """One criteria_evals row; `num` (answer number) and `cat` (answer enum, the row's `choice` or `cat`)."""
    conn.execute(
        "INSERT OR REPLACE INTO criteria_evals(listing_id, version, input_hash, method, status, value, score, "
        "confidence, evidence, model, computed_at, error, num, cat) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (listing_id, version_, row.get("input_hash") or "", method, row["status"], row.get("value"), row.get("score"),
         row.get("confidence"), row.get("evidence"), model, now, row.get("error"), row.get("num"),
         row.get("cat", row.get("choice"))))


def _existing(conn, versions) -> dict:
    """{(listing_id, version): row} of criteria_evals for these versions."""
    versions = list(versions)
    if not versions or "criteria_evals" not in _tables(conn):
        return {}
    cur = conn.execute(f"SELECT * FROM criteria_evals WHERE version IN ({','.join('?' * len(versions))})", versions)
    return {(r["listing_id"], r["version"]): dict(r) for r in cur}


def purge(conn, keep_versions, now: datetime | None = None) -> int:
    """Deletes the rows computed more than 30 days ago whose version is no current criterion's."""
    limit = ((now or datetime.now(timezone.utc)) - timedelta(days=PURGE_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    keep = sorted(set(keep_versions))
    sql = "DELETE FROM criteria_evals WHERE computed_at < ?"
    if keep:
        sql += f" AND version NOT IN ({','.join('?' * len(keep))})"
    n = conn.execute(sql, [limit, *keep]).rowcount
    conn.commit()
    return n


# ------------------------------------------------------------------------------------------------ household side
def _prepared(rs) -> list[dict]:
    out = []
    for c in rs or []:
        if c.get("archived_at"):
            continue
        c = dict(c)
        c["spec"] = _spec_obj(c.get("spec")) or {}
        if c.get("origin", "page") == "page":
            c["version"] = c.get("version") or version(c)
        else:
            c["version"] = c.get("version") or ""          # a disk criterion never valid on disk: nothing served
        out.append(c)
    return out


def asks_of(c: dict) -> list[dict]:
    """The [[ask]] questions of a criterion, each with its `answer` and its fingerprint `fp`. A page criterion has one,
    whose id is the criterion's and whose fp IS its version (§8.6): `model` reads the text (`photos` with
    uses_photos), the other methods are the analyzers of the same name."""
    from .analyzers import ask_fp
    if c.get("origin", "page") == "disk":
        d = c.get("def") or {}
        ans = d.get("answer") or c.get("answer") or "tri"
        out = []
        for a in d.get("ask") or []:
            x = dict(a)
            x["answer"] = a.get("answer") or ans
            x["fp"] = ask_fp(a, ans)
            out.append(x)
        return out
    method = c.get("method") or "model"
    spec = _spec_obj(c.get("spec")) or {}
    analyzer = ("photos" if c.get("uses_photos") else "text") if method == "model" else method
    return [{**spec, "id": c["id"], "analyzer": analyzer, "question": c.get("phrase") or "",
             "answer": c.get("answer") or "tri", "fp": c.get("version") or version(c)}]


def needs_model(c: dict) -> bool:
    """A non-optional question of the criterion is asked to a model: without a model it is not served."""
    from .analyzers import MODEL_ANALYZERS
    return any(a.get("analyzer") in MODEL_ANALYZERS and not a.get("optional") for a in asks_of(c))


def bound(c: dict) -> bool:
    """Some question of the criterion is asked to a model: its rows carry the enrichment's input_hash and stay valid
    while it is unchanged (rule of the `model` method)."""
    from .analyzers import MODEL_ANALYZERS
    return any(a.get("analyzer") in MODEL_ANALYZERS for a in asks_of(c))


def household_now(cfg):
    """The custom criteria and settings as dashboard.db holds them now (a job runner may have started before the
    change): read again from jobs.dash_path(cfg); cfg.household when the base cannot be read."""
    from . import household as household_mod, jobs as jobs_mod
    from .db import connect_readonly
    try:
        path = jobs_mod.dash_path(cfg)
        if path.is_file():
            conn = connect_readonly(path)
            try:
                if {"custom_criteria", "local_criteria"} & _tables(conn):
                    custom = household_mod.read_custom(conn) + household_mod.read_local(conn)
                    settings = {}
                    if "household_settings" in _tables(conn):
                        r = conn.execute("SELECT data FROM household_settings WHERE id = 1").fetchone()
                        settings = json.loads(r[0]) if r is not None else {}
                    return SimpleNamespace(custom=custom, settings=settings)
            finally:
                conn.close()
    except Exception as e:  # noqa: BLE001 - the configuration's household instead
        log.warning("dashboard.db not readable for the custom criteria (%s)", type(e).__name__)
    h = getattr(cfg, "household", None)
    return h if h is not None else SimpleNamespace(custom=[], settings={})


def criteria_of(household, criterion_id: str | None = None, active_only: bool = True,
                origins: tuple[str, ...] = ("page", "disk")) -> list[dict]:
    """Non-archived criteria of a household (spec decoded, version set), of both origins (docs/ARCHITECTURE.md
    §8.2: `page` rows of custom_criteria, `disk` rows of local_criteria): the active ones (or every one with
    active_only=False), or the one of `criterion_id` whatever its state. `origins` narrows the list."""
    rs = [c for c in _prepared(getattr(household, "custom", None)) if c.get("origin", "page") in origins]
    if criterion_id is not None:
        return [c for c in rs if c["id"] == criterion_id]
    return [c for c in rs if c.get("state") == "active"] if active_only else rs


# ------------------------------------------------------------------------------------------------ run
def _valid(row: dict | None, crit: dict, l: dict) -> bool:
    if row is None or row["status"] != "ok":
        return False
    return not bound(crit) or row["input_hash"] == (l.get("_enrich_hash") or "")


def run(cfg, criterion_id: str | None = None, limit: int | None = None, retry_failed: bool = False,
        dry_run: bool = False) -> dict:
    """`python -m appart criteria eval`: critrun.run (docs/ARCHITECTURE.md §8.6), imported here only when
    called (the web server imports this module, never critrun nor critlocal)."""
    from . import critrun
    return critrun.run(cfg, criterion_id=criterion_id, limit=limit, retry_failed=retry_failed, dry_run=dry_run)


# ------------------------------------------------------------------------------------------------ trials
def sample_ids(conn, crit: dict, n: int = 5) -> list[int]:
    """Default sample of a trial: the n most recent active listings the method can evaluate (model: enriched)."""
    out = []
    for l in load_listings(conn):
        if eligible(crit.get("method", "model"), l):
            out.append(l["id"])
            if len(out) >= n:
                break
    return out


def ids_of_keys(conn, keys) -> list[int]:
    """Listing ids of keys `source:source_id`, in the order given (unknown keys skipped)."""
    out = []
    for k in keys or []:
        src, _, sid = str(k).partition(":")
        r = conn.execute("SELECT id FROM listings WHERE source = ? AND source_id = ?", (src, sid)).fetchone()
        if r is not None and r[0] not in out:
            out.append(r[0])
    return out


def _title(l: dict) -> str:
    city = [str(l["city"])] if l.get("city") else []
    if l.get("title"):
        return " · ".join([str(l["title"])] + city)[:120]
    return Bi(" · ".join(["Annonce"] + city)[:120], " · ".join(["Listing"] + city)[:120])


def note_of(crit: dict, score):
    """The criterion's note 0..1 for a degree of truth (polarity bad: 1 - t); None when unknown."""
    if score is None:
        return None
    return round(1 - score, 4) if crit.get("polarity") == "bad" else round(score, 4)


def trial_plain(conn, crit: dict, listing_ids, cfg=None) -> list[dict]:
    """A trial of a method without model, computed at once, nothing stored: [{key, title, value, score,
    confidence, evidence, note, state}]."""
    crit = dict(crit, spec=_spec_obj(crit.get("spec")) or {})
    ctx = Ctx(conn, cfg)
    out = []
    for l in load_listings(conn, ids=listing_ids):
        r = evaluate_plain(crit, l, ctx)
        base = {"key": f"{l['source']}:{l['source_id']}", "title": _title(l)}
        if r is None:
            out.append({**base, "value": None, "score": None, "confidence": None, "evidence": "", "note": None,
                        "state": "not_eligible"})
        else:
            out.append({**base, "value": r["value"], "score": r["score"], "confidence": r["confidence"],
                        "evidence": r["evidence"], "note": note_of(crit, r["score"]), "state": "done"})
    return out


def trial_rows(conn, crit: dict, listing_ids) -> list[dict]:
    """A `model` trial as criteria_evals holds it (the criterion's version): state done / failed / pending."""
    ver = crit.get("version") or version(crit)
    existing = _existing(conn, [ver])
    out = []
    for l in load_listings(conn, ids=listing_ids):
        row = existing.get((l["id"], ver))
        base = {"key": f"{l['source']}:{l['source_id']}", "title": _title(l), "value": None, "score": None,
                "confidence": None, "evidence": "", "note": None}
        if l.get("_sheet") is None:
            out.append({**base, "state": "not_eligible"})
        elif row is None or row["input_hash"] != l.get("_enrich_hash"):
            out.append({**base, "state": "pending"})
        elif row["status"] == "failed":
            out.append({**base, "state": "failed", "error": (row["error"] or "")[:200]})
        else:
            out.append({**base, "value": row["value"], "score": row["score"], "confidence": row["confidence"],
                        "evidence": row["evidence"] or "", "note": note_of(crit, row["score"]), "state": "done",
                        **({"error": row["error"]} if row["error"] else {})})
    return out


def trial_model(cfg, crit: dict, listing_ids) -> dict:
    """A `model` trial now (command line, job criteria-test): calls for the listings without a valid row of the
    criterion's version, rows stored under it. {"calls", "results"}. Raises LLMStop."""
    from .db import connect
    crit = dict(crit, spec=_spec_obj(crit.get("spec")) or {})
    crit["version"] = crit.get("version") or version(crit)
    crit["id"] = crit.get("id") or "x_essai"           # a trial of a criterion not saved yet
    c = conf(cfg)
    conn = connect(cfg.db_path)
    try:
        existing = _existing(conn, [crit["version"]])
        need = [(l, [crit]) for l in load_listings(conn, ids=listing_ids)
                if l.get("_sheet") is not None and not _valid(existing.get((l["id"], crit["version"])), crit, l)]
        size = max(1, int(c.get("batch_size", 5)))
        calls = 0
        for i in range(0, len(need), size):
            call_batch(cfg, conn, need[i:i + size], c)
            calls += 1
        return {"calls": calls, "results": trial_rows(conn, crit, listing_ids)}
    finally:
        conn.close()


def handle_job(cfg, kind: str, payload: dict) -> str:
    """Run a job `criteria-eval` {"criterion_id"} or `criteria-test` {"version", "criterion", "listing_ids"} for
    jobs._handle; returns a short note for the log, raises on failure."""
    from . import llm
    if kind == "criteria-eval":
        res = run(cfg, criterion_id=payload.get("criterion_id"))
        stopped = res.get("stopped")
        if stopped and stopped != llm.DISABLED and not stopped.startswith("plafond"):
            raise RuntimeError(f"criteria stopped: {stopped}")
        return f"{res['evaluated']} evaluated, {res['calls']} call(s)" + (f" ({stopped})" if stopped else "")
    if kind == "criteria-test":
        crit = dict(payload["criterion"])
        crit["version"] = payload.get("version") or version(crit)
        if crit.get("method") != "model":
            return "trial without model: computed by the request"
        if not llm.enabled(cfg):
            raise RuntimeError(llm.DISABLED)
        res = trial_model(cfg, crit, payload.get("listing_ids") or [])
        return f"trial {crit['version']}: {res['calls']} call(s)"
    raise ValueError(f"unknown kind {kind}")


# ------------------------------------------------------------------------------------------------ reading
_EMPTY = {"eligible": 0, "evaluated": 0, "known": 0, "pending": False, "failed": 0}


def coverage(conn, household, crit=None) -> dict:
    """{criterion id: {"eligible", "evaluated", "known", "pending", "failed"}} (§8.7) of the non-archived
    criteria, or the counts of one criterion when `crit` is given. eligible: active listings the method can evaluate
    (model: enriched; keyword: with a description); evaluated: with a valid row; known: whose answer is not unknown;
    pending: some eligible listing has no row yet (failed ones excepted)."""
    have = _tables(conn)
    lot_k = "criteria_evals" in have and {"num", "cat"} <= _columns(conn, "criteria_evals")

    def one(c: dict) -> dict:
        if "criteria_evals" not in have or "listings" not in have:
            return dict(_EMPTY)
        ver = c.get("version") or (version(c) if c.get("origin", "page") == "page" else "")
        method = c.get("method", "model")
        if method == "model" or (c.get("origin") == "disk" and bound(c)):
            if "enrichments" not in have:
                return dict(_EMPTY)
            base = ("FROM listings l JOIN enrichments e ON e.listing_id = l.id AND e.status = 'ok' "
                    "LEFT JOIN criteria_evals ce ON ce.listing_id = l.id AND ce.version = ? WHERE l.status = 'active'")
            valid = "ce.status = 'ok' AND ce.input_hash = e.input_hash"
            failed = "ce.status = 'failed' AND ce.input_hash = e.input_hash"
        else:
            base = ("FROM listings l LEFT JOIN criteria_evals ce ON ce.listing_id = l.id AND ce.version = ? "
                    "WHERE l.status = 'active'"
                    + (" AND TRIM(COALESCE(l.description, '')) != ''" if method == "keyword" else ""))
            valid, failed = "ce.status = 'ok'", "ce.status = 'failed'"
        known = "ce.score IS NOT NULL" + (" OR ce.num IS NOT NULL OR ce.cat IS NOT NULL" if lot_k else "")
        r = conn.execute(f"SELECT COUNT(*), SUM(CASE WHEN {valid} THEN 1 ELSE 0 END), "
                         f"SUM(CASE WHEN {valid} AND ({known}) THEN 1 ELSE 0 END), "
                         f"SUM(CASE WHEN {failed} THEN 1 ELSE 0 END) {base}", (ver,)).fetchone()
        n, evaluated, known, n_failed = (int(x or 0) for x in r)
        return {"eligible": n, "evaluated": evaluated, "known": known, "pending": evaluated + n_failed < n,
                "failed": n_failed}

    if crit is not None:
        return one(dict(crit, spec=_spec_obj(crit.get("spec")) or {}))
    return {c["id"]: one(c) for c in criteria_of(household, active_only=False)}


_coverage_cache: dict = {}


def cached_coverage(household, deploy) -> dict | None:
    """coverage() of the household's criteria, read from appart.db at most once a minute (api/household is asked
    often). None when the database cannot be read."""
    try:
        path = deploy.path("db")
    except Exception:  # noqa: BLE001
        return None
    crits = criteria_of(household, active_only=False)
    key = (str(path), tuple(sorted((c["id"], c["version"], c.get("method")) for c in crits)))
    hit = _coverage_cache.get("v")
    if hit and hit[0] == key and time.monotonic() - hit[1] < COVERAGE_TTL:
        return hit[2]
    if not path.is_file():
        return None
    from .db import connect_readonly
    try:
        conn = connect_readonly(path)
        try:
            val = {c["id"]: coverage(conn, household, c) for c in crits}
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001 - a locked or older database: no rate shown
        log.warning("coverage of the custom criteria not readable (%s)", type(e).__name__)
        return None
    _coverage_cache["v"] = (key, time.monotonic(), val)
    return val


def _criteria_dir(deploy):
    try:
        return deploy.path("criteria_dir") if deploy is not None else None
    except Exception:  # noqa: BLE001 - an older Deploy without the path
        return None


def entries(household, deploy) -> list[dict]:
    """Registry entries of the custom criteria not archived, both origins, already resolved (`enabled`,
    `available`, `weight`, `custom`: §9.3, plus origin, mode, unit, curve, values, asks, error, path of
    docs/ARCHITECTURE.md §8.9), in position order. criteria.resolved appends them after the destinations."""
    rs = criteria_of(household, active_only=False)
    if not rs:
        return []
    enrich_on = True
    if deploy is not None:
        try:
            enrich_on = bool(deploy.service_enabled("enrich"))
        except Exception:  # noqa: BLE001
            enrich_on = True
    weights = (getattr(household, "settings", None) or {}).get("default_weights") or {}
    cov = cached_coverage(household, deploy) if deploy is not None else None
    cdir = _criteria_dir(deploy)
    out = []
    for c in rs:
        method = c["method"]
        origin = c.get("origin", "page")
        d = c.get("def") or {} if origin == "disk" else {}
        asks = asks_of(c)
        reason = None
        if origin == "disk" and (c.get("error") or not c.get("version")):
            reason = "invalid"
        elif needs_model(c) and not enrich_on:
            reason = "enrich_disabled"
        w = weights.get(c["id"])
        model = needs_model(c)
        out.append({
            "id": c["id"], "label": c["label"], "group": c.get("grp") or "Logement", "kind": "custom", "pack": None,
            "weight_key": c["id"], "default_weight": float(c.get("default_weight", 4)), "parent": None,
            "cuts": [c["id"]], "questions": [c["id"]], "likes": [],
            "requires": ["enrich"] if model else ["context"] if any(a.get("analyzer") == "poi" for a in asks) else [],
            "features": [f"custom.{c['id']}"], "prompt": None,
            "enabled": c.get("state") == "active", "available": reason is None,
            "weight": float(w) if _is_num(w) else float(c.get("default_weight", 4)),
            "custom": {"phrase": c["phrase"], "answer": c["answer"], "polarity": c["polarity"], "method": method,
                       "method_text": METHOD_TEXT.get(method, ""), "explain": explain(c), "spec": c["spec"],
                       "uses_photos": bool(c.get("uses_photos")), "cut": bool(c.get("cut_default")),
                       "version": c["version"], "coverage": (cov or {}).get(c["id"]),
                       "unavailable_reason": reason,
                       "origin": origin, "mode": d.get("mode") or "weight", "unit": d.get("unit"),
                       "curve": d.get("curve"), "values": d.get("values"),
                       "asks": [{"id": a.get("id"), "analyzer": a.get("analyzer"),
                                 "question": a.get("question") or ""} for a in asks],
                       "error": c.get("error"),
                       "path": str(cdir / c["slug"]) if origin == "disk" and cdir is not None and c.get("slug")
                       else None},
        })
    return out


def _columns(conn, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def served_value(answer: str, score, num, cat):
    """The served form of one value (§8.9): 0..1 for tri / scale, {"n": x} for number, {"c": v} for enum,
    None for unknown."""
    if answer == "number":
        return None if num is None else {"n": float(num)}
    if answer == "enum":
        return None if cat is None else {"c": str(cat)}
    return None if score is None else float(score)


def served(conn, household) -> dict:
    """{listing_id: {criterion id: value}} of the active custom criteria (both origins), in one query on
    criteria_evals (appart.db, `conn`) joined to their current versions: value as served_value; a key absent = not
    evaluated. A row of a criterion asking a model counts only while its input_hash is the listing's enrichment's."""
    crits = [c for c in criteria_of(household) if c.get("version")]
    have = _tables(conn)
    if not crits or "criteria_evals" not in have:
        return {}
    by_version: dict = {}
    for c in crits:
        by_version.setdefault(c["version"], []).append(c)
    vers = list(by_version)
    enr = "enrichments" in have
    nc = "ce.num, ce.cat" if {"num", "cat"} <= _columns(conn, "criteria_evals") else "NULL, NULL"
    sql = (f"SELECT ce.listing_id, ce.version, ce.score, {nc}, ce.method, ce.input_hash, "
           + ("e.input_hash, e.status" if enr else "NULL, NULL")
           + " FROM criteria_evals ce"
           + (" LEFT JOIN enrichments e ON e.listing_id = ce.listing_id" if enr else "")
           + f" WHERE ce.status = 'ok' AND ce.version IN ({','.join('?' * len(vers))})")
    tied = {c["id"]: bound(c) for c in crits}
    out: dict = {}
    for lid, ver, score, num, cat, method, ihash, ehash, estatus in conn.execute(sql, vers):
        for c in by_version[ver]:
            if c["method"] == "model" and c.get("origin", "page") == "page" and method != "model":
                continue
            if tied[c["id"]] and ihash != (ehash if estatus == "ok" else ""):
                continue
            out.setdefault(lid, {})[c["id"]] = served_value(c.get("answer") or "tri", score, num, cat)
    return out


def detail(conn, household, listing_id: int) -> dict:
    """`custom_detail` of one listing (§8.9): {id: {value, score, confidence, evidence, method, version, at, num,
    cat, origin, answers}} of the active criteria with a valid row; `answers`: [{id, analyzer, known, value,
    evidence, reason}] of its questions (analyzer_answers). For api/listing."""
    from .analyzers import as_answer, stored
    crits = [c for c in criteria_of(household) if c.get("version")]
    if not crits or "criteria_evals" not in _tables(conn):
        return {}
    ls = load_listings(conn, ids=[listing_id])
    if not ls:
        return {}
    existing = _existing(conn, {c["version"] for c in crits})
    asks = {c["id"]: asks_of(c) for c in crits}
    answers = stored(conn, {a["fp"] for x in asks.values() for a in x}) if "analyzer_answers" in _tables(conn) else {}
    out = {}
    for c in crits:
        row = existing.get((listing_id, c["version"]))
        if not _valid(row, c, ls[0]):
            continue
        lst = []
        for a in asks[c["id"]]:
            r = answers.get((listing_id, a["fp"]))
            ans = as_answer(r, a.get("answer") or "tri")
            lst.append({"id": a.get("id"), "analyzer": a.get("analyzer"), "known": ans.known, "value": ans.value,
                        "evidence": ans.evidence, "reason": ans.reason})
        out[c["id"]] = {"value": row["value"], "score": row["score"], "confidence": row["confidence"],
                        "evidence": row["evidence"] or "", "method": c["method"], "version": c["version"],
                        "at": row["computed_at"], "num": row.get("num"), "cat": row.get("cat"),
                        "origin": c.get("origin", "page"), "answers": lst}
    return out


def explain(crit: dict) -> str:
    """The method and its parameters in plain French (command line, page), with its English version (appart.texts.Bi)."""
    if crit.get("origin") == "disk":
        def ask(a, lang):
            name = ANALYZER_TEXT.get(a.get("analyzer"), a.get("analyzer"))
            name = name.get(lang) if isinstance(name, Bi) else name
            what = a.get("question") or a.get("path") or a.get("category") or ", ".join(a.get("any") or [])
            return f"{name} : {what}" if lang == "fr" else f"{name}: {what}"
        module = crit.get("method") == "module"
        fr = "critère écrit sur le serveur" + (", calculé par un module" if module else "")
        en = "criterion written on the server" + (", computed by a module" if module else "")
        asks = asks_of(crit)
        if asks:
            fr += " ; " + " ; ".join(ask(a, "fr") for a in asks)
            en += "; " + "; ".join(ask(a, "en") for a in asks)
        return Bi(fr, en)
    method = crit.get("method", "model")
    spec = _spec_obj(crit.get("spec")) or {}
    if method == "keyword":
        fr, en = [], []
        if spec.get("any"):
            fr.append("oui si le texte contient " + ", ".join(f"« {x} »" for x in spec["any"]))
            en.append("yes if the text contains " + ", ".join(f"“{x}”" for x in spec["any"]))
        if spec.get("none"):
            fr.append("non s'il contient " + ", ".join(f"« {x} »" for x in spec["none"]))
            en.append("no if it contains " + ", ".join(f"“{x}”" for x in spec["none"]))
        fr.append("sinon " + ("non" if spec.get("absent") == "no" else "inconnu"))
        en.append("otherwise " + ("no" if spec.get("absent") == "no" else "unknown"))
        return Bi("mot-clé dans le texte : " + " ; ".join(fr), "keyword in the text: " + "; ".join(en))
    if method == "field":
        if crit.get("answer") == "scale":
            return Bi(f"donnée de l'annonce : {spec.get('path')}, note 0 à {spec.get('zero')}, 1 à {spec.get('full')}",
                      f"listing data: {spec.get('path')}, score 0 at {spec.get('zero')}, 1 at {spec.get('full')}")
        value = json.dumps(spec.get("value"), ensure_ascii=False)
        return Bi(f"donnée de l'annonce : {spec.get('path')} {spec.get('op')} {value}",
                  f"listing data: {spec.get('path')} {spec.get('op')} {value}")
    if method == "poi":
        what = POI_TEXT.get(spec.get("category"), spec.get("category"))
        what_en = POI_TEXT_EN.get(spec.get("category"), spec.get("category"))
        if crit.get("answer") == "scale":
            return Bi(f"distance à un lieu : {what}, note 1 à {spec.get('full_min')} min à pied, 0 à "
                      f"{spec.get('zero_min')} min (estimation à vol d'oiseau)",
                      f"distance to a place: {what_en}, score 1 at {spec.get('full_min')} min on foot, 0 at "
                      f"{spec.get('zero_min')} min (estimate as the crow flies)")
        return Bi(f"distance à un lieu : {what} à {spec.get('max_walk_min')} min à pied au plus "
                  f"(estimation à vol d'oiseau)",
                  f"distance to a place: {what_en} within {spec.get('max_walk_min')} min on foot "
                  f"(estimate as the crow flies)")
    if crit.get("uses_photos"):
        return Bi("lu par le modèle sur les photos de l'annonce", "read by the model from the listing's photos")
    return Bi("lu par le modèle (texte de l'annonce et notes de la fiche), d'après le texte, pas d'après une carte",
              "read by the model (the listing's text and the sheet's notes), from the text, not from a map")
