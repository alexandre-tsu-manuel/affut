"""Dashboard server. Start:  uv run uvicorn dash.app:app --host 127.0.0.1 --port 8765

Every URL of the page is relative, so the app works at / and behind a stripping reverse proxy (/appart/).
Who may call each route: dash/auth.py (POLICY, checked before every route). The member a write is made for is the
member of the session; a `profile` field still sent by a page may only repeat it.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
import mimetypes

from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from pydantic import BaseModel, Field, StrictInt

from . import adapter, auth, lang, market, userdb
from appart import texts  # noqa: E402
from appart.texts import Bi  # noqa: E402 (after adapter: it puts the backend on sys.path)
from .auth import Actor
from .langjson import JSONResponse, LangScope, http_exception_handler, request_lang

STATIC = Path(__file__).resolve().parent.parent / "static"
mimetypes.add_type("application/manifest+json", ".webmanifest")
CACHE_SECONDS = 5.0
REUSE_SECONDS = 60.0      # the database files have not changed: the listings read less than a minute ago are served again


_versions: dict = {}


def _db_sig(path: str):
    """SQLite's own change counter of the database (PRAGMA data_version, on a read-only connection kept open): it
    moves whenever another program commits a write. None when it cannot be read: the listings are then read again."""
    import os
    import sqlite3
    try:
        ino = os.stat(path).st_ino                     # a database file replaced by another one is another database
        conn, seen = _versions.get(path) or (None, None)
        if conn is None or seen != ino:
            if conn is not None:
                conn.close()
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False, timeout=1)
            _versions[path] = (conn, ino)
        return (ino, conn.execute("PRAGMA data_version").fetchone()[0])
    except (OSError, sqlite3.Error):
        c = _versions.pop(path, None)
        if c is not None:
            c[0].close()
        return None


class StateIn(BaseModel):
    source: str = Field(min_length=1, max_length=64)
    source_id: str = Field(min_length=1, max_length=256)
    status: str | None = None
    profile: str | None = None            # with `favourite`: whose star; with `status`: who changes it (history)
    favourite: bool | None = None
    undo: bool = False                    # with `status`: cancels the last change (its history row is dropped)
    notes: str | None = Field(default=None, max_length=20000)   # old shape: appended to the thread when not empty


class FavIn(BaseModel):
    profile: str | None = None
    source: str = Field(min_length=1, max_length=64)
    source_id: str = Field(min_length=1, max_length=256)
    on: bool


class NoteIn(BaseModel):
    profile: str | None = None
    source: str = Field(min_length=1, max_length=64)
    source_id: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=1, max_length=5000)


class Ref(BaseModel):
    source: str = Field(min_length=1, max_length=64)
    source_id: str = Field(min_length=1, max_length=256)


class RatingIn(BaseModel):
    profile: str | None = None                    # who sets it (kept for display); the rating itself is shared
    items: list[Ref] = Field(min_length=1, max_length=60)      # every publication of the flat
    rating: StrictInt = Field(ge=0, le=5)         # 0 clears it
    at: str | None = Field(default=None, pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$")   # undo: the former date


class DuelIn(BaseModel):
    profile: str | None = None
    a_key: str = Field(min_length=1, max_length=400)
    b_key: str = Field(min_length=1, max_length=400)
    choice: str
    snapshot: dict = Field(default_factory=dict)


class ReasonIn(BaseModel):
    profile: str | None = None
    text: str = Field(default="", max_length=2000)
    chips: list[str] = Field(default_factory=list, max_length=12)


class MapItem(BaseModel):
    criterion: str | None = None          # one of the scoring criteria (drive, paris, rent, ...) when the text maps to one
    theme: str | None = Field(default=None, max_length=60)   # otherwise a short label of something the formula does not see
    polarity: int = 1                     # +1: an advantage of the chosen listing, -1: a drawback
    confidence: float = Field(default=1.0, ge=0, le=1)


class MappingIn(BaseModel):
    mapping: list[MapItem] = Field(default_factory=list, max_length=20)


def _resolved() -> list[dict]:
    from appart import criteria, deploy, household
    d = deploy.get()
    return criteria.resolved(household.load(d), d)


def criteria_keys() -> list[str]:
    """The criteria a duel reason can map to (docs/ARCHITECTURE.md §8.1): the `weight_key` of every enabled criterion
    of the resolved registry, destinations of role `score` and the household's own criteria included, in the
    registry's order."""
    return [c["weight_key"] for c in _resolved() if c["weight_key"] and c["enabled"]]


# Ids of the duel-reasons job before the registry existed that name no registry criterion but a plain fact of the
# listing: still accepted in a mapping (one analysed back then is sent again unchanged by the job), never offered.
FORMER_FACT_CRITERIA = ("rent", "bedrooms", "cellar", "life")


def legacy_criteria() -> set[str]:
    """Also accepted in a mapping, never offered: the weight key and the id of every criterion of the resolved
    registry, enabled or not (a mapping analysed while a criterion was on is sent again unchanged by the job), and
    FORMER_FACT_CRITERIA."""
    return {k for c in _resolved() for k in (c.get("weight_key"), c.get("id")) if k} | set(FORMER_FACT_CRITERIA)


class AnswerIn(BaseModel):
    profile: str | None = None
    question: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    value: StrictInt | str | None = None  # euros a month, "must" (indispensable), "skip", or null to forget the answer


class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)


UNKNOWN_CODE_PAGE = """<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Affût</title><style>body{{margin:0;min-height:100vh;display:grid;place-items:center;font:16px/1.5 system-ui,sans-serif;background:#F6F6FB;color:#1A1A36;padding:24px}}
main{{max-width:34rem;text-align:center}}h1{{font-size:1.6rem;margin:0 0 .5rem}}a{{display:inline-block;margin-top:1rem;padding:.7rem 1.2rem;border-radius:999px;background:#4B3FD6;color:#fff;text-decoration:none;font-weight:600}}
@media (prefers-color-scheme: dark){{body{{background:#0F0F28;color:#EEEEFB}}a{{background:#A39BFF;color:#0F0F28}}}}</style></head>
<body><main><h1>{title}</h1><p>{text} <code>a/k3f9zq</code>.</p>
<a href="../">{back}</a></main></body></html>"""
UNKNOWN_CODE_TEXTS = {
    "fr": {"title": "Ce lien ne mène à aucune annonce", "back": "Voir toutes les annonces",
           "text": "Le code est peut-être incomplet ou mal recopié. Les liens courts d'Affût ressemblent à"},
    "en": {"title": "This link leads to no listing", "back": "See all the listings",
           "text": "The code may be incomplete or mistyped. Affût's short links look like"},
}


def basic_user(request: Request) -> str | None:
    """Login of the HTTP basic auth forwarded by nginx (transition: only api/capture uses it, see dash/auth.py)."""
    return auth.basic_login(request.headers)


class NoCacheStatic(StaticFiles):
    async def get_response(self, path, scope):
        r = await super().get_response(path, scope)
        r.headers["Cache-Control"] = "no-cache"
        return r


def migrate_main_db() -> None:
    """At start-up: the additive migrations of an existing appart.db (appart.db.migrate_existing), so that the
    one-time copies of §2.4 (legacy_fields_v1) run with the server's own, not at the first command that writes. The
    server otherwise reads appart.db read-only. A failure is logged and the server still starts."""
    try:
        from appart.db import migrate_existing
        migrate_existing(adapter.main_db_path())
    except Exception:  # noqa: BLE001
        logging.getLogger("affut.migrate").exception("Affût: migration of appart.db failed at start-up")


def create_app() -> FastAPI:
    from appart import logsafe
    logsafe.install()        # every record, uvicorn's access and error logs included: no Authorization, no token
    app = FastAPI(title="Appart", docs_url=None, redoc_url=None, openapi_url=None,
                  dependencies=[Depends(auth.enforce)],          # the policy of every route (dash/auth.py)
                  default_response_class=JSONResponse)           # the texts of the page in the request's language (dash/langjson.py)
    app.add_middleware(GZipMiddleware, minimum_size=2000)
    app.add_middleware(LangScope)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    cache = {"at": 0.0, "key": None, "data": None}
    lock = threading.Lock()

    def data() -> dict:
        with lock:
            key = str(adapter.main_db_path())
            now, sig = time.monotonic(), _db_sig(key)
            # reading and adapting every listing takes 1.5 s with 1 200 of them: not done again while nothing was written
            known = cache["data"] is not None and cache["key"] == key
            unchanged = (known and sig is not None and cache.get("sig") == sig and now - cache.get("loaded", 0.0) <= REUSE_SECONDS
                         and not cache["data"]["db"].get("stale") and not cache["data"]["db"].get("error"))
            # another database file under the same name (or one that was absent a moment ago): read at once
            other = known and (not cache["data"]["db"].get("present") or (sig is not None and cache.get("sig") is not None and sig[0] != cache["sig"][0]))
            if not known or other or (now - cache["at"] > CACHE_SECONDS and not unchanged):
                d = adapter.load()
                d["generated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                good = cache.get("good")
                if d["db"]["error"] and good and good[0] == key:
                    # a read that fails (database being migrated by the collector...) must not blank the page:
                    # keep the last good answer and say so
                    d = {**good[1], "db": {**good[1]["db"], "stale": d["db"]["error"]}}
                elif not d["db"]["error"]:
                    cache["good"] = (key, d)
                d["count"] = len(d["listings"])
                if d["listings"] and "code" not in d["listings"][0]:
                    codes = userdb.ensure_codes(adapter.dash_db_path(), [(l["source"], l["source_id"]) for l in d["listings"]])
                    for l in d["listings"]:
                        l["code"] = codes[(l["source"], l["source_id"])]        # short link a/<code>
                # the list endpoint serves the slim shape; the full objects stay here for the detail and the search
                cache.update(at=time.monotonic(), key=key, data=d, by_key={l["key"]: l for l in d["listings"]},
                             slim={**d, "listings": [adapter.slim(l) for l in d["listings"]]}, sig=sig, loaded=now, slim_enc={})
            return cache["data"]

    @app.get("/")
    def index(request: Request):
        """The page itself (its data needs a session: on a 401 the page goes to auth/login), in the language of the
        request (dash/lang.py, written in <html lang>). Without any SSO provider configured, a page that says what to
        configure instead (never the application without authentication)."""
        if not auth.configured() and not auth.demo():
            return auth.setup_page("", request)
        html = auth.fonts_html(lang.html((STATIC / "index.html").read_text(encoding="utf-8"), lang.for_request(request)))
        return HTMLResponse(html, headers={"Cache-Control": "no-cache", "Vary": "Cookie, Accept-Language"})

    @app.get("/marque")
    def brand_redirect():
        return RedirectResponse("marque/")            # relative: stays under the /appart/ prefix

    @app.get("/marque/")
    def brand_page():
        """The brand showcase (self-contained copy of brand/index.html)."""
        html = auth.fonts_html((STATIC / "brand" / "index.html").read_text(encoding="utf-8"))
        return auth.html_with_hashes(html, headers={"Cache-Control": "no-cache"})

    def encode(o, language: str = "fr") -> bytes:
        """The JSON of `o` in `language` (the texts of the page are appart.texts.Bi: French as they are, English
        when asked: a copy of the containers that hold one)."""
        import json
        return json.dumps(texts.in_lang(o, language), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")

    def lean_ready(language: str = "fr") -> dict:
        """The lean list of the listings in the cache (adapter.py, "lean list"), encoded and compressed once per
        reload, per split and per language: {"tag", "first": (body, gz), "hubs": (body, gz)}; the second parts are kept by
        tag (cache["lean_rest"]; the tag differs between languages) for the pages that got their first part a moment
        before a reload. Called under the lock."""
        import gzip, hashlib
        dash, listings_ = adapter.dash_db_path(), cache["slim"]["listings"]
        later = frozenset(adapter.deferred_keys(listings_, userdb.stored_formulas(dash), userdb.stated_keys(dash)))
        key = (cache["at"], later)
        if cache.get("lean_key") != key:
            cache.update(lean_key=key, lean_by={})
        if language not in cache["lean_by"]:
            parts = adapter.lean_parts(listings_, later)
            first, rest = encode(parts["first"], language), encode(parts["rest"], language)
            tag = hashlib.sha1(first + b"|" + rest).hexdigest()[:12]      # same listings, same split: same tag
            head = texts.in_lang({k: v for k, v in cache["slim"].items() if k != "listings"}, language)
            head.update(v=adapter.LEAN_VERSION, shape=parts["shape"], rest={"count": len(parts["rest"]), "tag": tag} if parts["rest"] else None,
                        hubs="lazy" if parts["hubs"] else None)
            body = encode(head)[:-1] + b',"listings":' + first + b"}"
            later_body = encode({"v": adapter.LEAN_VERSION, "part": "rest", "tag": tag})[:-1] + b',"listings":' + rest + b"}"
            hubs = encode({"v": adapter.LEAN_VERSION, "part": "hubs", "hubs": parts["hubs"]}, language)
            kept = cache.setdefault("lean_rest", {})
            kept.pop(tag, None)                                # (the newest last)
            kept[tag] = (later_body, gzip.compress(later_body, 6))
            for old in list(kept)[:-8]:
                del kept[old]
            cache["lean_by"][language] = {"tag": tag, "first": (body, gzip.compress(body, 6)), "hubs": (hubs, gzip.compress(hubs, 6))}
        return cache["lean_by"][language]

    def packed(request: Request, body: bytes, gz: bytes, status: int = 200):
        if "gzip" in request.headers.get("accept-encoding", ""):
            return Response(gz, status_code=status, media_type="application/json", headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
        return Response(body, status_code=status, media_type="application/json", headers={"Vary": "Accept-Encoding"})

    @app.get("/api/listings")
    def listings(request: Request, v: int = 0, part: str = "", tag: str = ""):
        """The list (list, map, scoring). The full object of one listing: /api/listing?key=source:source_id.
        ?v=4 (the page): the LEAN list, in parts (adapter.py, "lean list"): the first payload, small; `part=rest&tag=`
        the flats no profile sees by default (asked right after the first paint; 409 when the listings changed since
        that first part: the page then reads everything again); `part=hubs` the minutes to every hub.
        Without `v` (a page loaded before the lean list, any other reader): every listing in the slim shape, as before.
        The answers are encoded and compressed once per reload, not at every request (0.7 s each before)."""
        data()
        language = request_lang(request)
        with lock:
            if v >= adapter.LEAN_VERSION:
                try:
                    ready = lean_ready(language)
                    if part == "rest":
                        hit = cache["lean_rest"].get(tag or ready["tag"])
                        if hit is None:
                            return JSONResponse({"stale": True, "tag": ready["tag"]}, status_code=409)
                        return packed(request, *hit)
                    return packed(request, *ready["hubs" if part == "hubs" else "first"])
                except (TypeError, ValueError):
                    pass                                       # something json cannot encode: the slim list below, which the page also reads
            if cache.get("slim_enc", {}).get(language) is None:
                import gzip
                try:
                    body = encode(cache["slim"], language)
                    cache.setdefault("slim_enc", {})[language] = (body, gzip.compress(body, 6))
                except (TypeError, ValueError):
                    return cache["slim"]                       # something json cannot encode: the framework's encoder, as before
            body, gz = cache["slim_enc"][language]
        return packed(request, body, gz)

    def keep_ready():
        """Runs under the real server only (start-up event): reads the listings at once, then again within 15 s of
        any change of the database, and prepares the answer of /api/listings. A visitor finds it ready."""
        while True:
            try:
                data()
                with lock:
                    if cache.get("slim") is not None:
                        lean_ready()
            except Exception:  # noqa: BLE001  never let the keeper die: the requests still work without it
                pass
            time.sleep(15)

    app.router.on_startup.append(lambda: threading.Thread(target=keep_ready, name="affut-keep-ready", daemon=True).start())

    @app.get("/api/listing")
    def listing(key: str):
        data()
        l = cache["by_key"].get(key)
        if not l:
            raise HTTPException(404, Bi("annonce introuvable", "listing not found"))
        if "custom" in l:                     # the evidence of the custom criteria, in the detail only (§8.9)
            detail = adapter.custom_detail(l["source"], l["source_id"])
            if detail:
                return {**l, "custom_detail": detail}
        return l

    @app.get("/api/search")
    def search(q: str = ""):
        # keys: the listings matching every word; words: per word (the page matches a rent or a reference itself)
        words = adapter.search_words(data()["listings"], q[:200])
        keys = set.intersection(*(set(v) for v in words.values())) if words else set()
        return {"q": q, "keys": [l["key"] for l in data()["listings"] if l["key"] in keys], "words": words}

    @app.get("/api/market")
    def market_stats():
        d = data()
        return {"generated_at": d["generated_at"], "db": d["db"], **market.stats(d["listings"])}

    @app.get("/api/reference")
    def reference():
        return adapter.reference()

    @app.get("/api/bus-lines")
    def bus_lines(ids: str = ""):
        """Course of a few bus lines (GTFS route ids, comma separated): the map's \"bus près du logement\" layer."""
        return adapter.bus_lines([i for i in ids[:2000].split(",") if i])

    @app.get("/api/geo/{kind}")
    def geo(kind: str):
        if kind not in adapter.GEO_FILES and kind not in adapter.DATA_GEO_FILES:
            raise HTTPException(404, Bi("calque inconnu", "unknown overlay"))
        return adapter.geo(kind)

    @app.get("/api/settings")
    def get_settings():
        return userdb.get_settings(adapter.dash_db_path())

    @app.put("/api/settings")
    def put_settings(body: dict, actor: Actor = Depends(auth.require_role("owner"))):
        settings = body.get("settings")
        if not isinstance(settings, dict) or not isinstance(settings.get("weights"), dict):
            raise HTTPException(422, Bi("settings: objet attendu avec 'weights'", "settings: object with 'weights' expected"))
        return userdb.put_settings(adapter.dash_db_path(), settings)

    def known_member(pid: str | None) -> str:
        if pid not in userdb.all_member_ids(adapter.dash_db_path()):
            raise HTTPException(422, Bi(f"profil inconnu: {pid}", f"unknown profile: {pid}"))
        return pid

    me = auth.current_actor

    @app.get("/api/formula")
    def get_formula(profile: str | None = None):
        """One scoring formula per profile, fully independent (weights, curves, likes, hard cuts). Without `profile`:
        {"formulas": {profile id: {settings, base, state, updated_at}}}; with it, that profile's entry alone.
        api/settings above is the former shared formula: kept for pages loaded before this version, never blended in."""
        formulas = userdb.get_formulas(adapter.dash_db_path())
        if profile is not None and profile not in formulas:
            raise HTTPException(422, Bi(f"profil inconnu: {profile}", f"unknown profile: {profile}"))
        return {"formulas": formulas} if profile is None else {"profile": profile, **formulas[profile]}

    @app.put("/api/formula")
    def put_formula(body: dict, profile: str | None = None, actor: Actor = Depends(me)):
        settings, state, expect = body.get("settings"), body.get("state"), body.get("expect")
        if not isinstance(settings, dict) or not isinstance(settings.get("weights"), dict):
            raise HTTPException(422, Bi("settings: objet attendu avec 'weights'", "settings: object with 'weights' expected"))
        if state is not None and state not in userdb.FORMULA_STATES or expect is not None and expect not in userdb.FORMULA_STATES:
            raise HTTPException(422, Bi(f"state / expect : {', '.join(userdb.FORMULA_STATES)}", f"state / expect: {', '.join(userdb.FORMULA_STATES)}"))
        return userdb.put_formula(adapter.dash_db_path(), auth.own_profile(actor, profile), settings, state, expect)

    @app.get("/api/state")
    def get_state():
        return {"statuses": list(userdb.STATUSES), "states": userdb.get_states(adapter.dash_db_path())}

    @app.put("/api/state")
    def put_state(s: StateIn, actor: Actor = Depends(me)):
        """Shared status of a listing (its history names the member of the session). The old shape (favourite: the
        star of that member only; notes) is still accepted."""
        path, out = adapter.dash_db_path(), {}
        who = auth.own_profile(actor, s.profile)
        if s.status is not None and s.status not in userdb.STATUSES:
            raise HTTPException(422, Bi(f"statut inconnu: {s.status}", f"unknown status: {s.status}"))
        if s.status is not None:
            out.update(userdb.put_status(path, s.source, s.source_id, s.status, who, s.undo))
        if s.favourite is not None:
            userdb.set_favourite(path, who, s.source, s.source_id, s.favourite)
            out["favourite"] = s.favourite
        if s.notes and s.notes.strip():
            out["note"] = userdb.add_note(path, who, s.source, s.source_id, s.notes.strip())
        return out

    @app.get("/api/status-history")
    def get_status_history():
        """Who changed each status and when, per publication, in a small answer of its own (never in the list)."""
        return userdb.get_status_history(adapter.dash_db_path())

    @app.put("/api/favourite")
    def put_favourite(f: FavIn, actor: Actor = Depends(me)):
        return userdb.set_favourite(adapter.dash_db_path(), auth.own_profile(actor, f.profile), f.source, f.source_id, f.on)

    # ---- contact rating: one rating out of 5 per flat, common to both profiles
    @app.get("/api/contact")
    def get_contact():
        """The contact ratings, in a small answer of their own (never in the list of the listings)."""
        return userdb.get_contact(adapter.dash_db_path())

    @app.put("/api/contact/rating")
    def put_rating(r: RatingIn, actor: Actor = Depends(me)):
        return userdb.set_rating(adapter.dash_db_path(), auth.own_profile(actor, r.profile),
                                 list(dict.fromkeys((i.source, i.source_id) for i in r.items)), r.rating, r.at)

    @app.post("/api/notes")
    def post_note(n: NoteIn, actor: Actor = Depends(me)):
        who = auth.own_profile(actor, n.profile)
        if not n.text.strip():
            raise HTTPException(422, Bi("note vide", "empty note"))
        return userdb.add_note(adapter.dash_db_path(), who, n.source, n.source_id, n.text.strip())

    @app.delete("/api/notes/{note_id}")
    def delete_note(note_id: int, actor: Actor = Depends(me)):
        """Its author, or an owner (a note without author, carried over from the first version: an owner only)."""
        note = userdb.get_note(adapter.dash_db_path(), note_id)
        if note is None:
            raise HTTPException(404, Bi("note introuvable", "note not found"))
        auth.require_self_or_owner(note["profile"], actor)
        if not userdb.delete_note(adapter.dash_db_path(), note_id):
            raise HTTPException(404, Bi("note introuvable", "note not found"))
        return {"deleted": note_id}

    @app.get("/api/profiles")
    def get_profiles(actor: Actor = Depends(me)):
        """Former shape, for the pages loaded before the accounts: the members, and the member of the session."""
        return {"profiles": userdb.get_profiles(adapter.dash_db_path()), "login": actor.login,
                "suggested": actor.member_id}

    @app.put("/api/profiles/{pid}")
    def put_profile(pid: str, body: NameIn, actor: Actor = Depends(me)):
        known_member(pid)
        auth.require_self_or_owner(pid, actor)
        if not body.name.strip():
            raise HTTPException(422, Bi("nom vide", "empty name"))
        return userdb.rename_profile(adapter.dash_db_path(), pid, body.name.strip())

    @app.get("/api/answers")
    def get_answers():
        """Answers of the Questions page, per profile. The page derives each profile's own formula from its answers alone."""
        return {"answers": userdb.get_answers(adapter.dash_db_path())}

    @app.put("/api/answers")
    def put_answer(a: AnswerIn, actor: Actor = Depends(me)):
        v = a.value
        if isinstance(v, bool) or not (v is None or v in ("must", "skip") or (isinstance(v, int) and 0 <= v <= 10000)):
            raise HTTPException(422, Bi("valeur attendue : euros par mois (0 à 10000), 'must', 'skip' ou null", "expected value: euros a month (0 to 10000), 'must', 'skip' or null"))
        return userdb.set_answer(adapter.dash_db_path(), auth.own_profile(actor, a.profile), a.question, v)

    # The duels are no longer in the page (replaced by the Questions page); their endpoints and tables are kept.
    @app.get("/api/duels")
    def get_duels():
        return {"duels": userdb.get_duels(adapter.dash_db_path())}

    @app.post("/api/duels")
    def post_duel(d: DuelIn, actor: Actor = Depends(me)):
        who = auth.own_profile(actor, d.profile)
        if d.choice not in userdb.DUEL_CHOICES:
            raise HTTPException(422, Bi(f"choix inconnu: {d.choice}", f"unknown choice: {d.choice}"))
        return userdb.add_duel(adapter.dash_db_path(), who, d.a_key, d.b_key, d.choice, d.snapshot)

    @app.put("/api/duels/{duel_id}/reason")
    def put_duel_reason(duel_id: int, r: ReasonIn, actor: Actor = Depends(me)):
        d = userdb.set_duel_reason(adapter.dash_db_path(), duel_id, auth.own_profile(actor, r.profile), r.text.strip(), [c[:40] for c in r.chips])
        if not d:
            raise HTTPException(404, Bi("duel introuvable pour ce profil", "duel not found for this profile"))
        return d

    @app.get("/api/duel-reasons")
    def duel_reasons(pending: bool = False):
        """For the analysis job run outside the dashboard (the dashboard never interprets the text itself).
        Every duel that has a free-text reason: who, the choice, both listings as they were, the raw text, the chips,
        and the mapping already written (null when not analysed yet). `?pending=true` keeps only the unanalysed ones.
        The job answers with PUT /api/duels/{id}/mapping {"mapping": [{"criterion" | "theme", "polarity", "confidence"}]}."""
        names = {m["id"]: m["display_name"] for m in userdb.get_members(adapter.dash_db_path())}
        out = [{"id": d["id"], "profile": d["profile"], "profile_name": names.get(d["profile"]), "at": d["at"], "choice": d["choice"],
                "a_key": d["a_key"], "b_key": d["b_key"], "a": d["snapshot"].get("a"), "b": d["snapshot"].get("b"),
                "text": d["reason_text"], "chips": d["chips"], "mapping": d["mapping"]}
               for d in userdb.get_duels(adapter.dash_db_path()) if d["reason_text"]]
        return {"criteria": criteria_keys(), "reasons": [r for r in out if not pending or r["mapping"] is None]}

    @app.put("/api/duels/{duel_id}/mapping")
    def put_duel_mapping(duel_id: int, m: MappingIn):
        items, known = [], set(criteria_keys()) | legacy_criteria()
        for it in m.mapping:
            if it.criterion and it.criterion not in known:
                raise HTTPException(422, Bi(f"critère inconnu: {it.criterion}", f"unknown criterion: {it.criterion}"))
            if not it.criterion and not (it.theme or "").strip():
                raise HTTPException(422, Bi("chaque élément a un `criterion` ou un `theme`", "each item has a `criterion` or a `theme`"))
            items.append({"criterion": it.criterion, "theme": (it.theme or "").strip() or None, "polarity": 1 if it.polarity >= 0 else -1, "confidence": it.confidence})
        d = userdb.set_duel_mapping(adapter.dash_db_path(), duel_id, items)
        if not d:
            raise HTTPException(404, Bi("duel introuvable", "duel not found"))
        return d

    @app.delete("/api/duels/{duel_id}")
    def delete_duel(duel_id: int, profile: str | None = None, actor: Actor = Depends(me)):
        if not userdb.delete_duel(adapter.dash_db_path(), duel_id, auth.own_profile(actor, profile)):
            raise HTTPException(404, Bi("duel introuvable", "duel not found"))
        return {"deleted": duel_id}

    @app.get("/a/{code}")
    def short_link(code: str, request: Request):
        """Short link of a listing: redirects (relatively, so the /appart/ prefix is kept) to the page opened on it.
        Without a session the policy sends to the login first (next=a/<code>), whether the code exists or not."""
        if not code.isalnum() or len(code) > 16 or not userdb.resolve_code(adapter.dash_db_path(), code.lower()):
            lg = lang.for_request(request)
            return auth.html_with_hashes(UNKNOWN_CODE_PAGE.format(lang=lg, **UNKNOWN_CODE_TEXTS[lg]), status=404)
        return RedirectResponse(f"../#a:{code.lower()}", status_code=302)

    from . import notes; app.include_router(notes.router)          # free-text answers of the Questions page: api/answer-notes* (dash/notes.py)
    from . import capture; app.include_router(capture.router)      # extension captures: api/capture*, ext/ (dash/capture.py)
    app.router.on_startup.append(capture.startup)                 # capture tables, then capture_members_v1 (§2.4)
    app.router.on_startup.append(migrate_main_db)                 # appart.db migrations, legacy_fields_v1 (§2.4)
    from . import dups; app.include_router(dups.make_router(lambda: cache.update(data=None)))    # duplicates to review: api/dups/* (dash/dups.py)
    from . import members_api; app.include_router(members_api.router)    # api/me, api/household*, tokens, invitations
    from . import settings_api; app.include_router(settings_api.router)  # household settings, destinations, jobs
    from . import criteria_api; app.include_router(criteria_api.router)  # custom criteria (docs/ARCHITECTURE.md §8.9)
    from . import assistant_api; app.include_router(assistant_api.router)  # the assistant's conversation (§14)
    auth.install(app)                                                      # auth/*, healthz, origin check, headers
    app.mount("/static", NoCacheStatic(directory=STATIC), name="static")
    return app


app = create_app()
