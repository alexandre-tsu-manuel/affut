"""`python -m appart setup status [--json] [--online]`: where the installation stands, step by step
(docs/ARCHITECTURE.md §5.4, docs/INSTALL-WITH-AN-AGENT.md).

Seven lines, one per configuration step; each has one or more rows of status `done`, `missing` or `to do`. Read only:
the databases are opened read-only, no module of a local criterion is imported, and no network request is made
without --online (then: the read-only mailbox check of `mail check` and GET <internal_url>/healthz). A secret is
never printed: only "set" / "not set" (the IMAP user name is masked). Exit code 0 when nothing is missing, 1
otherwise, 2 when affut.toml is invalid.

`--json`: {"schema": 1, "config": path | null, "exit": 0 | 1 | 2, "errors": [...], "steps": [{"n", "id", "title",
"rows": [{"status": "done" | "missing" | "todo", "text"}]}]}; the seven steps are always present, in this order.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import sqlite3
import sys
import tomllib
import urllib.request
from datetime import date, timedelta
from pathlib import Path

DONE, MISSING, TODO = "done", "missing", "todo"
LABEL = {DONE: "done", MISSING: "missing", TODO: "to do"}
STEPS = ((1, "public_url", "Public URL"), (2, "sign_in", "Sign-in"), (3, "mailbox", "Alert mailbox"),
         (4, "search", "Search"), (5, "criteria", "Criteria"), (6, "region", "Region"), (7, "start", "Start"))
GUIDE = "docs/INSTALL-WITH-AN-AGENT.md"
WISHLIST = "criteria-wishlist.md"
REGION_FILES = ("stations.json", "lines.geojson", "communes_scope.json")
MAIL_SITES = ("leboncoin", "seloger", "pap")            # the runs of the mail source carry the site names
# words of the wish list (docs/INSTALL-WITH-AN-AGENT.md), English or French
DECISIONS = {"core": "core", "noyau": "core", "declarative": "declarative", "déclaratif": "declarative",
             "module": "module", "impossible": "impossible"}
STATES = {"requested": "requested", "demandé": "requested", "trial": "trial", "à l'essai": "trial",
          "active": "active", "actif": "active", "refused": "refused", "refusé": "refused",
          "abandoned": "abandoned", "abandonné": "abandoned"}


class Step:
    def __init__(self, n: int, key: str, title: str):
        self.n, self.id, self.title, self.rows = n, key, title, []

    def add(self, status: str, text: str) -> None:
        self.rows.append({"status": status, "text": text})


# ------------------------------------------------------------------------------------------------ helpers
def _ro(path: Path) -> sqlite3.Connection | None:
    """A database opened read-only (never created, never migrated); None when it does not exist."""
    if not Path(path).is_file():
        return None
    conn = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _is_local(url: str) -> bool:
    return bool(re.match(r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?(/|$)", url or ""))


def _quiet(e: Exception) -> str:
    return f"{type(e).__name__}: {e}"[:200]


# ------------------------------------------------------------------------------------------------ the steps
def step_public_url(s: Step, d, ctx) -> None:
    from .deploy import DEFAULTS
    if d.public_url == DEFAULTS["server"]["public_url"]:
        s.add(MISSING, f"[server] public_url is the default ({d.public_url}): write the public address of the "
                       "instance (https outside localhost), then `config check`")
    else:
        s.add(DONE, d.public_url)


def step_sign_in(s: Step, d, ctx) -> None:
    providers = d.raw["auth"]["providers"]
    if not providers:
        s.add(MISSING, "no SSO provider: add [auth.providers.<key>] (preset, client_id) to affut.toml")
    for key in providers:
        p = d.provider(key)
        var = "AFFUT_AUTH_" + key.upper()
        if p.get("preset") == "apple":
            ok = bool(p.get("private_key") or p.get("private_key_file"))
            what = f"{var}_PRIVATE_KEY (or private_key_file)"
        else:
            ok, what = bool(p.get("client_secret")), f"{var}_CLIENT_SECRET"
        if ok:
            s.add(DONE, f"{key}: client id and secret set · callback {p['callback_url']}")
        else:
            s.add(MISSING, f"{key}: {what} is not set (secrets file; the user types it) · callback "
                           f"{p['callback_url']}")
    conn = _ro(d.path("dashboard_db"))
    owners = 0
    if conn is not None:
        try:
            if {"members", "identities"} <= _tables(conn):
                owners = conn.execute(
                    "SELECT COUNT(DISTINCT m.id) FROM members m JOIN identities i ON i.member_id = m.id "
                    "WHERE m.role = 'owner' AND m.disabled_at IS NULL").fetchone()[0]
        finally:
            conn.close()
    if owners:
        s.add(DONE, f"{owners} owner(s) signed in")
    else:
        s.add(MISSING, f"no owner signed in yet: open the bootstrap link ({GUIDE}, step 6)")


def step_mailbox(s: Step, d, ctx) -> None:
    from . import mail
    h = ctx.get("household")
    if h is not None and h.kind == "buy":     # the mail source collects sales too (deal.SOURCES), from assumed rules
        s.add(TODO, "this search is a purchase: the sale alerts are read with rules not validated yet "
                    "(docs/SOURCES.md, sale mode of the mail alerts)")
    src = d.raw["sources"]
    conf = src.get("mail")
    enabled = "mail" in src["enabled"]
    if conf is None:
        s.add(TODO, "no [sources.mail] (optional): to read the alert e-mails of the listing sites, create a dedicated "
                    "mailbox, then [sources.mail] host and AFFUT_IMAP_USER / AFFUT_IMAP_PASSWORD")
        return
    try:
        user, password, origin = mail.imap_credentials(conf, d.secret, d.base_dir)
    except mail.MailError as e:
        user, password, origin = None, None, {}
        s.add(MISSING, f"[sources.mail] env_file: {e}")
    missing = [v for v, x in ((mail.USER_VAR, user), (mail.PASSWORD_VAR, password)) if not x]
    for v in missing:
        s.add(MISSING, f"{v} is not set (secrets file; the user types it)")
    if not missing:
        s.add(DONE, f"{conf['host']}:{conf['port']} · user {mail.mask_user(user)} · folders "
                    f"{', '.join(conf['folders'])} · sites {', '.join(conf['sites']) or '-'}")
    if "env_file" in origin.values():
        s.add(TODO, f"[sources.mail] env_file is deprecated: move the credentials to {mail.USER_VAR} / "
                    f"{mail.PASSWORD_VAR} in the secrets file")
    if not conf.get("authserv_id"):
        s.add(TODO, "[sources.mail] authserv_id not set: copy the id printed by `python -m appart mail check`")
    if ctx.get("online") and not missing:
        _mail_online(s, ctx)
    st = None
    conn = _ro(d.path("db"))
    if conn is not None:
        try:
            st = mail.mail_status(conn, detail=False)
        finally:
            conn.close()
    if not st or not st.get("messages"):
        s.add(TODO, "no message read yet: `python -m appart mail check`, then `python -m appart mail`"
              if enabled else "check the mailbox (`python -m appart mail check`), then add \"mail\" to [sources] "
                              "enabled once the user confirmed the right to use the sites")
        return
    if not enabled:
        s.add(TODO, "\"mail\" is not in [sources] enabled: the alerts are not read")
    counts = {name: (st["kinds"].get(mail.SITE_BY_NAME[name].kind) or {}).get("messages", 0)
              for name in conf["sites"] if name in mail.SITE_BY_NAME}
    silent = [n for n, c in counts.items() if not c]
    heard = ", ".join(f"{n} {c}" for n, c in counts.items() if c)
    for n in silent:
        s.add(TODO, f"{n}: no alert received" + (f" ({heard})" if heard else "") + ": check the alert on the site")
    if not silent:
        s.add(DONE, f"alerts received: {heard} · last fetched {st['last_fetched_at'] or 'never'}")
    ver = (st["kinds"].get("verification") or {}).get("messages", 0)
    if ver:
        s.add(TODO, f"{ver} verification e-mail(s): the user confirms them from their own mail client")
    if st.get("unparsed_alerts_total"):
        s.add(TODO, f"{st['unparsed_alerts_total']} alert e-mail(s) without any listing recognised "
                    "(`python -m appart status`)")


def _mail_online(s: Step, ctx) -> None:
    from . import mail
    from .config import load_config
    try:
        r = mail.check_report(load_config(ctx.get("config_arg")))
    except mail.MailError as e:
        s.add(MISSING, f"online: {e}")
        return
    except Exception as e:  # noqa: BLE001  a check never breaks the status
        s.add(MISSING, f"online: mailbox check failed ({type(e).__name__})")
        return
    bad = [f for f, x in r["folders"].items() if x["error"]]
    folders = ", ".join(f"{f} {x['messages']}" for f, x in r["folders"].items() if not x["error"])
    s.add(MISSING if bad else DONE, f"online: login ok · messages {folders or '-'}"
          + (f" · folder(s) not opened: {', '.join(bad)}" if bad else ""))
    for name, n in r["sites"].items():
        if not n:
            s.add(TODO, f"online: {name}: no alert in the last {mail.CHECK_LAST} messages: check the alert on "
                        "the site")


def step_search(s: Step, d, ctx) -> None:
    from .household import setup_missing
    h = ctx.get("household")
    if h is None:
        s.add(MISSING, f"household not readable: {ctx.get('household_error', '?')}")
        return
    if h.source == "default":
        s.add(MISSING, "no household yet: write the [household] seed in affut.toml (before the first start) or use "
                       "the setup assistant of the page")
    sett = h.settings
    zone = sett["search"].get("zone")
    zone_text = None
    if not zone:
        s.add(MISSING, "no search zone: [household.search] zone (after the first start: `household set "
                       "search.zone ...`)")
    elif zone["kind"] == "isochrone":
        anchor = h.zone_anchor()
        if anchor is None:
            s.add(MISSING, f"zone: destination {zone['destination']} not found")
        else:
            zone_text = f"{zone['minutes']} min around \"{anchor['label']}\""
    elif zone["kind"] == "departments":
        zone_text = "departments " + ", ".join(zone["codes"])
    elif zone["kind"] == "communes":
        zone_text = f"{len(zone['insee'])} communes"
    else:
        zone_text = f"{zone.get('km')} km around a point"
    b = sett.get("budget", {})
    key = "price_max" if h.kind == "buy" else "rent_max"
    budget = f"{key.replace('_', ' ')} {b[key]}" if b.get(key) is not None else None
    for m in setup_missing(h):
        if m == "budget":
            s.add(MISSING, "budget not set: " + ("price_max" if h.kind == "buy" else
                                                 "rent_max, surface_min or rooms_min")
                 + " (`household set budget.<key> <value>`)")
        elif m == "finance":
            s.add(MISSING, "no loan rate: ask the rate the user's bank quoted (`household set finance ...`)")
    n = len(h.destinations)
    if not any(r["status"] == MISSING for r in s.rows):
        parts = [h.kind, zone_text, budget, f"{n} destination(s)"]
        s.add(DONE, " · ".join(p for p in parts if p))
    if n == 0:
        s.add(TODO, "no destination yet (`household destination add ...`)")


def _model_text(s: Step, d) -> str:
    e = d.raw["enrich"]
    if not e.get("enabled"):
        return "model: off"
    backend = e.get("backend", "cli")
    model = e.get("model") or "-"
    if backend == "cli":
        binary = e.get("claude_bin") or "claude"
        if shutil.which(binary) is None:
            s.add(MISSING, f"model: [enrich] backend = \"cli\" but `{binary}` is not found in PATH")
        return f"model: cli {model}"
    if backend == "api":
        if not d.secret("ANTHROPIC_API_KEY"):
            s.add(MISSING, "model: ANTHROPIC_API_KEY is not set (secrets file; the user types it)")
        return f"model: api {model}"
    var = e.get("api_key_env") or "OPENAI_API_KEY"
    if not d.secret(var) and not _is_local(e.get("base_url") or ""):
        s.add(MISSING, f"model: {var} is not set (secrets file; the user types it)")
    return f"model: {backend} {model}"


def _local_criteria(s: Step, d, ctx) -> str | None:
    """`<criteria_dir>/*/criterion.toml`, critlocal.check when it is available (it imports no module), and the
    local_criteria rows of dashboard.db. Never imports a criterion's evaluate.py."""
    root = d.path("criteria_dir")
    folders = sorted(p.parent for p in root.glob("*/criterion.toml")) if root.is_dir() else []
    if not folders:
        return None
    problems: dict[str, str] = {}
    states: dict[str, str] = {}
    checked = False
    try:
        from . import critlocal
        if callable(getattr(critlocal, "check", None)):
            from .config import load_config
            for item in critlocal.check(load_config(ctx.get("config_arg"))) or []:
                if not isinstance(item, dict):
                    continue
                slug = str(item.get("slug") or item.get("id") or "?")
                errs = item.get("errors") or ([item["error"]] if item.get("error") else [])
                if errs or item.get("ok") is False:
                    problems[slug] = str(errs[0] if errs else "invalid")
                if item.get("state"):
                    states[slug] = str(item["state"])
            checked = True
    except Exception:  # noqa: BLE001  framework still a stub, or failing: read the folders only
        checked = False
    for f in folders:
        try:
            with open(f / "criterion.toml", "rb") as fh:
                states.setdefault(f.name, str(tomllib.load(fh).get("state", "active")))
        except (OSError, tomllib.TOMLDecodeError) as e:
            problems.setdefault(f.name, f"criterion.toml invalid ({type(e).__name__})")
    for slug, why in sorted(problems.items()):
        s.add(MISSING, f"{slug}: {why} (`criteria check {slug}`)")
    synced = set()
    conn = _ro(d.path("dashboard_db"))
    if conn is not None:
        try:
            if "local_criteria" in _tables(conn):
                for r in conn.execute("SELECT slug, error FROM local_criteria WHERE removed_at IS NULL"):
                    synced.add(r["slug"])
                    if r["error"] and r["slug"] not in problems:
                        s.add(MISSING, f"{r['slug']}: {str(r['error'])[:120]} (`criteria check {r['slug']}`)")
        finally:
            conn.close()
    unsynced = [f.name for f in folders if f.name not in synced and f.name not in problems]
    if unsynced:
        s.add(TODO, f"not synced yet: {', '.join(unsynced)} (`criteria sync`)")
    n_active = sum(1 for v in states.values() if v == "active")
    return f"local: {n_active} active, {len(states) - n_active} off" + ("" if checked else " (folders read only)")


def read_wishlist(path: Path) -> list[dict]:
    """The rows of criteria-wishlist.md: {"n", "date", "request", "decision", "criterion", "state", "notes"}.
    Decisions and states in English or French, normalised to English (None when empty or unknown)."""
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if not cells[0] or cells[0] == "#" or set(cells[0]) <= set("-: "):
            continue
        cells += [""] * (7 - len(cells))
        word = lambda c: c.lower().strip("`* ")  # noqa: E731
        rows.append({"n": cells[0], "date": cells[1], "request": cells[2],
                     "decision": DECISIONS.get(word(cells[3])), "criterion": cells[4],
                     "state": STATES.get(word(cells[5])), "notes": cells[6]})
    return rows


def step_criteria(s: Step, d, ctx) -> None:
    parts = [_model_text(s, d)]
    h = ctx.get("household")
    if h is not None:
        parts.append("core: " + (", ".join(h.settings["criteria"]["enabled"]) or "none"))
    local = _local_criteria(s, d, ctx)
    if local:
        parts.append(local)
    path = (d.config_path.resolve().parent if d.config_path else d.base_dir) / WISHLIST
    if not path.is_file():
        s.add(TODO, f"no {WISHLIST} next to affut.toml yet: ask \"which criteria matter to you?\" ({GUIDE}, "
                    "step 5b)")
    else:
        rows = read_wishlist(path)
        undecided = [r["n"] for r in rows if r["decision"] is None]
        if undecided:
            s.add(TODO, f"{WISHLIST}: {len(undecided)} request(s) without a decision (#{', #'.join(undecided)})")
        waiting = [r["n"] for r in rows if r["decision"] and r["decision"] != "impossible"
                   and r["state"] in (None, "requested", "trial")]
        if waiting:
            s.add(TODO, f"{WISHLIST}: {len(waiting)} request(s) decided, not active yet (#{', #'.join(waiting)})")
        parts.append(f"wish list: {len(rows)} request(s)")
    s.rows.insert(0, {"status": DONE, "text": " · ".join(parts)})
    _assistant_row(s, d, ctx)


def _assistant_row(s: Step, d, ctx) -> None:
    """The conversation with the assistant (docs/ARCHITECTURE.md §14): off is a `to do`, never a `missing` (it is
    optional); on: connected or away, the open messages, and why spawned mode would refuse to start."""
    from . import assistant as q
    h = ctx.get("household")
    on, source = q.effective_enabled(d, h.settings if h is not None else None)
    if not on:
        s.add(TODO, "assistant: off (the owner turns it on in the page, Réglages > Assistant, or [assistant] "
                    "enabled = true); then launch your coding agent in the repository: \"Follow prompts/assistant.md\"")
        return
    parts = [f"assistant: on ({source})"]
    conn = _ro(d.path("dashboard_db"))
    if conn is not None:
        try:
            if "assistant_workers" in _tables(conn):
                p = q.presence(conn)
                parts.append(f"{p['mode']} session connected" if p["connected"] else
                             "no session connected" + (f" (last seen {p['last_seen_at']})" if p["last_seen_at"] else ""))
                if p["pending"]:
                    parts.append(f"{p['pending']} message(s) waiting")
        finally:
            conn.close()
    if str(q.configured(d).get("command") or "").strip():
        why = q.spawn_refusal(d)
        parts.append(f"spawned mode refused: {why}" if why else "spawned mode configured (assistant serve)")
    s.add(DONE, " · ".join(parts))


# The region pipeline is not run automatically (it downloads data): the timetable is refreshed by hand.
TIMETABLE_WARN_DAYS = 14
TIMETABLE_REFRESH = ("`region build --step gtfs --step stations --step transit`, then `journeys` "
                     "(docs/REGION.md §4)")


def _timetable_end(region: dict, data_dir: Path) -> str | None:
    from .region import gtfs_dirs
    ends = []
    for g in gtfs_dirs(region, data_dir):
        p = Path(g["dir"]) / "calendar.txt"
        if p.is_file():
            with open(p, encoding="utf-8-sig", newline="") as f:
                ends += [r["end_date"] for r in csv.DictReader(f) if (r.get("end_date") or "").isdigit()]
    if not ends:
        return None
    e = max(ends)
    return f"{e[:4]}-{e[4:6]}-{e[6:8]}"


REGION_PATH_KEYS = {"stations.json": "stations", "communes_scope.json": "communes"}   # [advanced.paths] keys


def _region_file(d, name: str) -> Path:
    """Where the installation reads a region file: [advanced.paths] (relative to affut.toml) when it names one, else
    data_dir (config.layered_raw resolves it the same way)."""
    key = REGION_PATH_KEYS.get(name)
    value = (((d.raw.get("advanced") or {}).get("paths") or {}).get(key)) if key else None
    if isinstance(value, str) and value:
        p = Path(value).expanduser()
        return p if p.is_absolute() else (d.base_dir / p).resolve()
    return d.path("data_dir") / name


def _routing(s: Step, ctx) -> None:
    """The local routing engine: a line whenever travel times would silently become straight-line estimates."""
    from .config import load_config
    from .features.commute import FALLBACK, engine_problem
    try:
        cfg = load_config(ctx.get("config_arg"))
    except Exception:  # noqa: BLE001  the configuration step reports it
        return
    conf = cfg.raw.get("routing") or {}
    if not conf.get("enabled"):
        s.add(DONE, f"routing engine disabled: {FALLBACK}")
        return
    why = engine_problem(conf, cfg.base)
    if why:
        s.add(TODO, f"{why}; {FALLBACK}")


def step_region(s: Step, d, ctx) -> None:
    from . import region as region_mod
    reg = region_mod.load(d)
    for e in region_mod.validate(reg)[:3]:
        s.add(MISSING, f"region: {e.get('path')}: {e.get('message')} (`region check`)")
    data_dir = d.path("data_dir")
    absent = [str(_region_file(d, n)) if _region_file(d, n).parent != data_dir else n
              for n in REGION_FILES if not _region_file(d, n).is_file()]
    if absent:
        s.add(MISSING, f"not built yet in {data_dir}: {', '.join(absent)} (`region build`)")
    end = _timetable_end(reg, data_dir)
    if end and end < date.today().isoformat():
        s.add(TODO, f"timetable expired on {end}: {TIMETABLE_REFRESH}")
    elif end and end <= (date.today() + timedelta(days=TIMETABLE_WARN_DAYS)).isoformat():
        s.add(TODO, f"timetable valid until {end} only: {TIMETABLE_REFRESH}")
    _routing(s, ctx)
    if not any(r["status"] == MISSING for r in s.rows):
        s.add(DONE, f"{reg.get('id') or d.raw['region']['preset']}"
                    + (f" · timetable valid until {end}" if end else ""))


def step_start(s: Step, d, ctx) -> None:
    enabled = list(d.raw["sources"]["enabled"])
    h = ctx.get("household")
    conn = _ro(d.path("db"))
    if conn is None:
        s.add(TODO, f"no database yet: start the services ({GUIDE}, step 7)")
    else:
        runs = {}
        try:
            if "runs" in _tables(conn):
                for r in conn.execute("SELECT r.source, r.status, r.started_at, r.finished_at FROM runs r "
                                      "JOIN (SELECT source, MAX(id) AS id FROM runs GROUP BY source) x ON x.id = r.id"):
                    runs[r["source"]] = r
        finally:
            conn.close()
        expected = [n for n in enabled if n != "captures"]
        if h is not None and h.kind == "buy":
            from .deal import source_supported
            expected = [n for n in expected if source_supported(n, "buy")]
        if not runs:
            s.add(TODO, f"no collection run yet (enabled sources: {', '.join(enabled) or 'none'})")
        else:
            never = [n for n in expected if n not in runs and not (n == "mail" and set(runs) & set(MAIL_SITES))]
            if never:
                s.add(TODO, f"never run yet: {', '.join(never)}")
            failed = sorted(n for n, r in runs.items() if r["status"] == "failed")
            if failed:
                s.add(TODO, f"last run failed: {', '.join(failed)} (`python -m appart status`)")
            last = max((r["finished_at"] or r["started_at"] or "") for r in runs.values())
            s.add(DONE, f"last run {last} · sources run: {', '.join(sorted(runs))}")
    dconn = _ro(d.path("dashboard_db"))
    if dconn is not None:
        try:
            t = _tables(dconn)
            extra = []
            if "jobs" in t:
                j = dconn.execute("SELECT kind, state FROM jobs ORDER BY id DESC LIMIT 1").fetchone()
                if j:
                    extra.append(f"last job {j['kind']} {j['state']}")
            if "api_tokens" in t:
                n = dconn.execute("SELECT COUNT(*) FROM api_tokens WHERE revoked_at IS NULL").fetchone()[0]
                extra.append(f"{n} API token(s)")
            if extra:
                s.add(DONE, " · ".join(extra))
            _former_formulas(s, d, dconn)
        finally:
            dconn.close()
    conn = _ro(d.path("db"))
    if conn is not None:
        try:
            from .db import legacy_pending
            if legacy_pending(conn):
                s.add(TODO, "values of the former version (effective surface, office room, cat-safe outdoor space) "
                            "not copied yet: start the server, or run any command that opens appart.db, before "
                            "anything recomputes the features (legacy_fields_v1)")
            elif "legacy_fields" in _tables(conn):
                n = conn.execute("SELECT COUNT(*) FROM legacy_fields").fetchone()[0]
                if n:
                    s.add(DONE, f"{n} listing(s) keep values of the former version (effective surface, office room, "
                                "cat-safe outdoor space): frozen legacy data, never refreshed; a local criterion "
                                "reads them as listing.legacy")
        finally:
            conn.close()
    if ctx.get("online"):
        url = d.internal_url + "/healthz"
        try:
            with urllib.request.urlopen(url, timeout=5) as r:          # noqa: S310  the installation's own server
                ok = r.status == 200
        except Exception:  # noqa: BLE001
            ok = False
        s.add(DONE if ok else MISSING, f"online: {url} " + ("answers" if ok else "does not answer"))


def _former_formulas(s: Step, d, dconn) -> None:
    """Member formulas that still weigh retired lines (migformulas.py): a move declared but not written is to do."""
    from . import migformulas
    try:
        decl, _ = migformulas.takeovers(d.path("criteria_dir"))
        items = [i for r in migformulas.rows(dconn) if r["settings"] is not None
                 for i in migformulas.plan(r["settings"], decl)[1]]
    except (sqlite3.Error, OSError):
        return
    moves = sum(1 for i in items if i["action"] == "moved")
    dropped = sum(1 for i in items if i["action"] in ("dropped", "changed"))
    if moves:
        s.add(TODO, f"{moves} value(s) of former member formulas to carry over to local criteria: "
                    "`python -m appart migrate-formulas`, then `--apply`")
    if dropped:
        s.add(DONE, f"{dropped} item(s) of former member formulas bound to retired lines and not carried over "
                    "(`python -m appart migrate-formulas` lists them)")


RUN = (step_public_url, step_sign_in, step_mailbox, step_search, step_criteria, step_region, step_start)


# ------------------------------------------------------------------------------------------------ status
def _secret_values(d) -> list[str]:
    """Every secret value of the environment, so that none of them is ever printed, whatever a step writes."""
    from .deploy import SECRET_VARS
    names = set(SECRET_VARS) | {"OPENAI_API_KEY", str(d.raw["enrich"].get("api_key_env") or "OPENAI_API_KEY")}
    names |= {n for n in d.env if n.startswith("AFFUT_AUTH_")
              or n.endswith(("_SECRET", "_PASSWORD", "_TOKEN", "_API_KEY", "_PRIVATE_KEY"))}
    # AFFUT_IMAP_USER is one of them: shown masked only (mail.mask_user), never whole
    values = {d.env[n] for n in names if len(d.env.get(n) or "") >= 4}
    return sorted(values, key=len, reverse=True)


def status(config_arg: str | None = None, online: bool = False, env=None) -> dict:
    """The report of `setup status`, as data (the --json shape)."""
    from . import deploy, household
    try:
        d = deploy.load(config_arg, env=env)
    except deploy.ConfigError as e:
        where = config_arg or deploy.find_config(env)
        return {"schema": 1, "config": str(where) if where else None, "exit": 2, "errors": list(e.errors),
                "steps": [{"n": n, "id": k, "title": t, "rows": []} for n, k, t in STEPS]}
    ctx: dict = {"online": online, "config_arg": config_arg}
    try:
        ctx["household"] = household.load(d)
    except Exception as e:  # noqa: BLE001
        ctx["household"], ctx["household_error"] = None, _quiet(e)
    steps = []
    for (n, key, title), fn in zip(STEPS, RUN):
        s = Step(n, key, title)
        try:
            fn(s, d, ctx)
        except Exception as e:  # noqa: BLE001  one unreadable part never hides the other steps
            s.add(MISSING, f"could not be read: {_quiet(e)}")
        if not s.rows:
            s.add(DONE, "-")
        steps.append(s)
    secrets = _secret_values(d)

    def clean(text: str) -> str:
        for v in secrets:
            text = text.replace(v, "***")
        return text
    out = [{"n": s.n, "id": s.id, "title": s.title,
            "rows": [{"status": r["status"], "text": clean(r["text"])} for r in s.rows]} for s in steps]
    missing = any(r["status"] == MISSING for s in out for r in s["rows"])
    return {"schema": 1, "config": str(d.config_path) if d.config_path else None, "exit": 1 if missing else 0,
            "errors": [], "steps": out}


def render(rep: dict) -> str:
    lines = [f"Affût: installation status ({rep['config'] or 'no affut.toml found: defaults'})"]
    for e in rep["errors"]:
        lines.append(f"error: {e.get('path') or '(file)'}: {e.get('message')}")
    if rep["exit"] == 2:
        lines.append("affut.toml is invalid: fix it (`config check`), then run `setup status` again")
        return "\n".join(lines)
    for s in rep["steps"]:
        for i, r in enumerate(s["rows"]):
            head = f"{s['n']:>2} {s['title']:<15}" if i == 0 else " " * 18
            lines.append(f"{head} {LABEL[r['status']]:<8} {r['text']}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="appart setup", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    sub = ap.add_subparsers(dest="action", required=True)
    p = sub.add_parser("status", help="state of the installation, step by step")
    p.add_argument("--json", action="store_true")
    p.add_argument("--online", action="store_true",
                   help="also check the mailbox (read-only) and GET <internal_url>/healthz")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    rep = status(args.config, online=args.online)
    print(json.dumps(rep, ensure_ascii=False, indent=1) if args.json else render(rep))
    return rep["exit"]
