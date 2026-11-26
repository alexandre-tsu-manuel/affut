"""`python -m appart criteria …`: the commands of the custom criteria (docs/ARCHITECTURE.md §8.7).

    python -m appart criteria                        # = eval: evaluates what is missing, capped (scheduled task)
    python -m appart criteria list [--json]          # built-in criteria (on or off) and custom ones, with their rate
    python -m appart criteria add "Pas de vis-à-vis" --phrase "Le logement n'a pas de vis-à-vis proche"
            [--answer tri|scale] [--polarity good|bad] [--cut] [--weight 4] [--group Logement]
            [--method model|keyword|field|poi] [--spec '{"any": ["sans vis-à-vis"]}'] [--photos] [--id x_vis_a_vis]
    python -m appart criteria test (x_vis_a_vis | --phrase "…" [same options]) [--sample 5] [--listing 812]...
    python -m appart criteria set x_vis_a_vis [--label …] [--phrase …] [--polarity …] [--cut | --no-cut] [--weight …]
    python -m appart criteria enable <id> | disable <id>   # optional built-in criterion (parking, rent_cap…) or custom
    python -m appart criteria remove x_vis_a_vis     # archive
    python -m appart criteria eval [--id x_…] [--limit N] [--retry-failed] [--dry-run]
    python -m appart criteria status                 # per criterion: eligible, evaluated, known, failed, calls left

Criteria written on disk (docs/ARCHITECTURE.md §8.7), one folder per criterion in criteria_dir:

    python -m appart criteria new <slug> [--from examples/criteria/<x>]   # creates the folder, inactive
    python -m appart criteria check [<slug>] [--json]                     # validates, changes nothing; exit 1 on error
    python -m appart criteria bench <slug> [--sample 20] [--listing ID]... [--calls 0] [--json] [--md FILE]
    python -m appart criteria sync                                        # folders to local_criteria
    python -m appart criteria export x_<id> [--slug S]                    # a page criterion as a criterion.toml

Writes go to dashboard.db with the author `cli`, through the functions of the routes (customcrit.add, update,
archive); a built-in criterion is turned on or off in the household's `criteria.enabled` (householdcli.set_value).
`check` and `bench` import the folders' modules (critlocal.load_module(..., allow_code=True)): this command line
is, with the scheduled run, the only place that executes the installer's code. `test` calls the model directly for the method `model` (a command of app/), and computes the other methods at once.
There is no school in the data: the distance to a school is refused (customcrit.SCHOOL_REFUSED).
"""
from __future__ import annotations

import argparse
import json
import math
import sys

from . import customcrit
from . import householdcli

BY = "cli"


# ------------------------------------------------------------------------------------------------ parser
def _crit_options(p, add: bool) -> None:
    """The options of a criterion's fields (add, test: defaults; set: only those given)."""
    d = (lambda v: v) if add else (lambda v: None)
    p.add_argument("--phrase", help="the statement checked on each listing (200 characters at most)")
    p.add_argument("--answer", choices=customcrit.ANSWERS, default=d("tri"), help="tri: yes / no; scale: a score")
    p.add_argument("--polarity", choices=customcrit.POLARITIES, default=d("good"),
                   help="good: a plus; bad: a minus")
    p.add_argument("--weight", type=float, default=d(4.0), help="default weight (0 to 100)")
    p.add_argument("--group", default=d("Logement"), help="group: " + ", ".join(customcrit.GROUPS))
    p.add_argument("--method", choices=customcrit.METHODS, default=d("model"),
                   help="model: read by the model; keyword: a word in the text; field: a datum of the listing; "
                        "poi: distance to a place (no school in this version)")
    p.add_argument("--spec", help="JSON parameters of the method (model: none)")


def _eval_options(p) -> None:
    p.add_argument("--id", help="one criterion only")
    p.add_argument("--limit", type=int, help="the N most recent active listings")
    p.add_argument("--retry-failed", action="store_true", help="redo the failures")
    p.add_argument("--dry-run", action="store_true", help="count the calls, write nothing, call nothing")


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="appart criteria", description="Custom criteria and built-in criteria.")
    ap.add_argument("--config", help="path of affut.toml")
    sub = ap.add_subparsers(dest="action")
    p = sub.add_parser("list", help="built-in and custom criteria (page and disk), with their rate")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("add", help="add a custom criterion (origin page)")
    p.add_argument("label")
    _crit_options(p, add=True)
    p.add_argument("--cut", action="store_true", help="set aside the listings where it is not the case")
    p.add_argument("--photos", action="store_true", help="read the photos (refused for a page criterion: write a criterion folder)")
    p.add_argument("--id", help="x_... id (absent: made from the label)")
    p.add_argument("--off", action="store_true", help="created disabled")
    p = sub.add_parser("test", help="try a criterion on 5 listings and print the answers with their evidence")
    p.add_argument("id", nargs="?", help="a saved criterion (absent: --phrase)")
    p.add_argument("--label")
    _crit_options(p, add=True)
    p.add_argument("--sample", type=int, default=5, help="number of listings (5 by default, 20 at most)")
    p.add_argument("--listing", type=int, action="append", default=[], help="listing id (repeatable)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("set", help="change a custom criterion (origin page)")
    p.add_argument("id")
    p.add_argument("--label")
    _crit_options(p, add=False)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--cut", dest="cut", action="store_true", default=None)
    g.add_argument("--no-cut", dest="cut", action="store_false")
    p.add_argument("--position", type=int)
    for name, text in (("enable", "enable an optional built-in criterion or a custom one"),
                       ("disable", "disable an optional built-in criterion or a custom one")):
        p = sub.add_parser(name, help=text)
        p.add_argument("id")
    p = sub.add_parser("remove", help="archive a custom criterion (its id is never reused)")
    p.add_argument("id")
    p = sub.add_parser("eval", help="evaluate what is missing, capped by [criteria] per_run_cap")
    _eval_options(p)
    p = sub.add_parser("status", help="per criterion: eligible, evaluated, known, failed, calls left")
    p.add_argument("--json", action="store_true")
    # criteria written on disk (docs/ARCHITECTURE.md §8.7)
    p = sub.add_parser("new", help="create a criterion folder in criteria_dir (inactive)")
    p.add_argument("slug")
    p.add_argument("--from", dest="source", help="a folder to copy, e.g. examples/criteria/piece_bureau")
    p = sub.add_parser("check", help="validate the criterion folders and replay their cases; changes nothing")
    p.add_argument("slug", nargs="?")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("bench", help="try a criterion folder on N listings; writes nothing served")
    p.add_argument("slug")
    p.add_argument("--sample", type=int, default=20, help="number of listings (20 by default)")
    p.add_argument("--listing", type=int, action="append", default=[], help="listing id (repeatable)")
    p.add_argument("--calls", type=int, default=0, help="model calls allowed for missing answers (0 by default)")
    p.add_argument("--json", action="store_true")
    p.add_argument("--md", help="also write the table in Markdown to this file")
    sub.add_parser("sync", help="criterion folders to local_criteria (eval and jobs do it too)")
    p = sub.add_parser("export", help="print a page criterion as a criterion.toml")
    p.add_argument("id")
    p.add_argument("--slug", help="write it to <criteria_dir>/<slug>/criterion.toml (inactive) instead of printing")
    return ap


# ------------------------------------------------------------------------------------------------ helpers
def _spec(raw):
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        raise customcrit.Refused([{"path": "spec", "message": "invalid JSON"}]) from None


def _fields(args, add: bool) -> dict:
    """The fields given on the command line, as the routes take them."""
    out = {}
    for k in ("label", "phrase", "answer", "polarity", "weight", "group", "method"):
        v = getattr(args, k, None)
        if v is not None:
            out[k] = v
    spec = _spec(getattr(args, "spec", None))
    if spec is not None:
        out["spec"] = spec
    elif add or "method" in out:
        out.setdefault("spec", {})
    if getattr(args, "cut", None) is not None:
        out["cut"] = bool(args.cut)
    if getattr(args, "position", None) is not None:
        out["position"] = args.position
    if add:
        out["uses_photos"] = bool(getattr(args, "photos", False))
        if getattr(args, "id", None):
            out["id"] = args.id
        if getattr(args, "off", False):
            out["state"] = "off"
    return out


def _dash(cfg):
    from . import jobs
    return householdcli.connect(jobs.dash_path(cfg))


def _custom_row(conn, cid: str) -> dict:
    for r in customcrit.rows(conn, archived=False):
        if r["id"] == cid:
            return r
    raise customcrit.NotFound(cid)


def _rate(cov) -> str:
    if not cov:
        return "rate unknown"
    s = f"{cov['evaluated']} listings evaluated out of {cov['eligible']}, {cov['known']} with an answer"
    if cov.get("failed"):
        s += f", {cov['failed']} failure(s)"
    return s + (" (evaluation running)" if cov.get("pending") else "")


def _print_results(results: list[dict]) -> None:
    for r in results:
        state = r.get("state")
        head = f"  {r['key']}  {r['title']}\n      "
        if state == "done":
            v = r.get("value")
            ans = str(v)
            if r.get("score") is not None and v not in ("yes", "no"):
                ans = f"{ans} ({round(r['score'] * 100)} %)"
            ev = f": \"{r['evidence']}\"" if r.get("evidence") else ""
            print(f"{head}{ans}{ev}")
        elif state == "not_eligible":
            print(f"{head}not eligible for this method (no sheet or no text)")
        elif state == "failed":
            print(f"{head}failed: {r.get('error', '')}")
        else:
            print(f"{head}pending")


# ------------------------------------------------------------------------------------------------ actions
def _state_word(c: dict) -> str:
    return "on" if c["enabled"] else "off"


def do_list(cfg, as_json: bool) -> int:
    from . import criteria, household as household_mod
    d = cfg.deploy
    h = household_mod.load(d)
    entries = criteria.resolved(h, d)
    if as_json:
        print(json.dumps({"criteria": entries}, ensure_ascii=False, indent=2))
        return 0
    print("Built-in criteria:")
    for c in entries:
        if c["kind"] in ("custom", "destination"):
            continue
        state = _state_word(c)
        if not c["available"]:
            state += ", unavailable" + (f" ({c['unavailable_reason']})" if c.get("unavailable_reason") else "")
        opt = " (optional)" if c["kind"] == "optional" else ""
        print(f"  {c['id']:<18} {c['label']}{opt}: {state}")
    customs = [c for c in entries if c["kind"] == "custom"]
    for origin, title in (("page", "Custom criteria created on the page"), ("disk", "Criteria written on disk")):
        mine = [c for c in customs if (c["custom"].get("origin") or "page") == origin]
        if origin == "page":
            print(f"{title} ({len(mine)}, {customcrit.conf(cfg)['max_active']} active at most):")
        elif mine:
            print(f"{title} ({len(mine)}):")
        for c in mine:
            x = c["custom"]
            state = _state_word(c)
            if x.get("unavailable_reason") == "invalid":
                state += f", not served: {x.get('error') or 'invalid'}"
            elif not c["available"]:
                state += ", not evaluated: model enrichment is disabled ([enrich] enabled)"
            where = f"\n      {x['path']}" if x.get("path") else ""
            print(f"  {c['id']}  {c['label']} ({state}){where}\n      {x['phrase']}\n      {x['explain']}\n"
                  f"      {_rate(x['coverage'])}")
    print("(No distance to a school in this version: there is no school in the data.)")
    return 0


def _trial_crit(cfg, args) -> dict:
    if args.id:
        dash = _dash(cfg)
        try:
            crit = _custom_row(dash, args.id)
        finally:
            dash.close()
        return dict(crit, spec=customcrit._spec_obj(crit["spec"]) or {})
    if not args.phrase:
        raise customcrit.Refused([{"path": "phrase", "message": "a saved criterion (x_...) or --phrase"}])
    fields = _fields(args, add=True)
    fields.setdefault("label", (args.label or args.phrase)[:customcrit.LABEL_MAX])
    clean, errs = customcrit.clean_fields(fields)
    if errs:
        raise customcrit.Refused(errs)
    crit = {"id": "x_essai", "label": clean["label"], "phrase": clean["phrase"], "answer": clean["answer"],
            "polarity": clean["polarity"], "method": clean["method"], "spec": clean["spec"]}
    crit["version"] = customcrit.version(crit)
    return crit


def do_test(cfg, args) -> int:
    from . import llm
    from .db import connect
    crit = _trial_crit(cfg, args)
    if crit["method"] == "model" and not llm.enabled(cfg):
        print("criteria test: model disabled ([enrich] enabled = false in affut.toml): the method \"model\" cannot "
              "be tried; this criterion does not count in the scores", file=sys.stderr)
        return 1
    conn = connect(cfg.db_path)
    try:
        ids = list(args.listing) or customcrit.sample_ids(conn, crit, max(1, min(20, args.sample)))
        results = customcrit.trial_plain(conn, crit, ids, cfg) if crit["method"] != "model" else []
    finally:
        conn.close()
    if not ids:
        print("criteria test: no listing this method can evaluate", file=sys.stderr)
        return 1
    calls = 0
    if crit["method"] == "model":
        try:
            out = customcrit.trial_model(cfg, crit, ids)
        except llm.LLMStop as e:
            print(f"criteria test: the model stopped ({str(e)[:200]}), nothing written", file=sys.stderr)
            return 1
        results, calls = out["results"], out["calls"]
    if args.json:
        print(json.dumps({"version": crit["version"], "calls": calls, "results": results}, ensure_ascii=False,
                         indent=2))
        return 0
    print(f"Trial of \"{crit['phrase']}\" ({customcrit.explain(crit)}), {len(results)} listing(s), "
          f"{calls} model call(s):")
    _print_results(results)
    return 0


def do_enable(cfg, cid: str, on: bool) -> dict:
    from . import criteria
    conn = _dash(cfg)
    try:
        if cid.startswith("x_"):
            if cid not in {r["id"] for r in customcrit.rows(conn, archived=False)} and _is_local(conn, cid):
                raise customcrit.Refused([{"path": "id", "message": f"{cid} is written on disk: set state = "
                                           "\"active\" or \"off\" in its criterion.toml, then criteria sync"}])
            out = customcrit.update(conn, cid, {"state": "active" if on else "off"}, BY,
                                    max_active=customcrit.conf(cfg)["max_active"])
            return {"id": cid, "state": out["criterion"]["state"], "revision": out["revision"], "jobs": out["jobs"]}
        entry = next((c for c in criteria.registry() if c["id"] == cid), None)
        if entry is None:
            raise customcrit.Refused([{"path": "id", "message": f"unknown criterion: {cid}"}])
        if entry["kind"] != "optional":
            raise customcrit.Refused([{"path": "id", "message": f"{cid} is a core criterion, always on "
                                                                "(its weight is set in the formula)"}])
        pack_fr = cfg.deploy.pack_enabled("fr") if cfg.deploy is not None else True
        settings, _ = householdcli.read_settings(conn, pack_fr)
        current = list(settings["criteria"]["enabled"])
        new = ([*current, cid] if cid not in current else current) if on else [x for x in current if x != cid]
        res = householdcli.set_value(conn, "criteria.enabled", json.dumps(new), pack_fr)
        return {"id": cid, "enabled": on, "revision": res["revision"], "jobs": res["jobs"]}
    finally:
        conn.close()


def _is_local(conn, cid: str) -> bool:
    from . import household as household_mod
    return any(r["id"] == cid for r in household_mod.read_local(conn))


def do_eval(cfg, args) -> int:
    from . import llm
    res = customcrit.run(cfg, criterion_id=args.id, limit=args.limit, retry_failed=args.retry_failed,
                         dry_run=args.dry_run)
    if args.dry_run:
        print(f"criteria eval (dry run): {res['evaluated']} answer(s) without a model to write, "
              f"{res['model_listings']} listing(s) for the model, {res['planned_calls']} call(s) planned "
              f"(cap {customcrit.conf(cfg)['per_run_cap']} per run)")
        return 0
    print(f"criteria eval: {res['evaluated']} answer(s) written, {res['calls']} model call(s), "
          f"{res['failed']} failure(s)"
          + (f", {res['purged']} old answer(s) purged" if res.get("purged") else ""))
    for cid, err in sorted((res.get("errors") or {}).items()):
        print(f"criteria eval: {cid} not evaluated: {err}", file=sys.stderr)
    stopped = res.get("stopped")
    if stopped == llm.DISABLED:
        if res["model_listings"]:
            print("criteria eval: model disabled ([enrich] enabled = false): the criteria read by the model stay "
                  "unevaluated and do not count in the scores")
    elif stopped:                                         # cap or usage limit: the rest at the next run, not a failure
        print(f"criteria eval: stopped ({stopped}), the rest at the next run", file=sys.stderr)
    return 0


def do_status(cfg, as_json: bool) -> int:
    from .db import connect
    h = customcrit.household_now(cfg)
    crits = customcrit.criteria_of(h, active_only=False)
    c = customcrit.conf(cfg)
    size = max(1, int(c.get("batch_size", 5)))
    conn = connect(cfg.db_path)
    try:
        cov = {x["id"]: customcrit.coverage(conn, h, x) for x in crits}
    finally:
        conn.close()
    out = []
    for x in crits:
        k = cov[x["id"]]
        left = max(0, k["eligible"] - k["evaluated"] - k["failed"])
        calls = math.ceil(left / size) if customcrit.bound(x) and x["state"] == "active" else 0
        out.append({"id": x["id"], "label": x["label"], "origin": x.get("origin", "page"), "method": x["method"],
                    "state": x["state"], "error": x.get("error"), **k, "calls_left": calls})
    if as_json:
        print(json.dumps({"criteria": out, "per_run_cap": c.get("per_run_cap")}, ensure_ascii=False, indent=2))
        return 0
    if not out:
        print("No custom criterion.")
        return 0
    for o in out:
        state = "on" if o["state"] == "active" else "off"
        if o["error"]:
            state += f", not served: {o['error']}"
        print(f"{o['id']}  {o['label']} ({o['origin']}, {o['method']}, {state}): {_rate(o)}"
              + (f", about {o['calls_left']} call(s) left" if o["calls_left"] else ""))
    return 0


# ------------------------------------------------------------------------------------------------ disk criteria
TEMPLATE = """# A criterion written on the server (docs/ARCHITECTURE.md §8.4). Inactive until state = "active", then
# `python -m appart criteria check {slug}`, `criteria bench {slug}` and `criteria sync`.
schema = 1
label = "{label}"
description = ""
group = "Logement"
answer = "tri"
polarity = "good"
weight = 4
state = "off"

[[ask]]
id = "texte"
analyzer = "text"
question = "Write here the statement the model checks in the listing's text."
"""
COPIED = ("criterion.toml", "evaluate.py", "cases.toml")


def _off(text: str) -> str:
    """The criterion.toml text with its top-level `state` set to "off" (a copy is never active)."""
    import re
    lines, done = text.splitlines(keepends=True), False
    for i, line in enumerate(lines):
        if line.lstrip().startswith("["):
            break
        if re.match(r"\s*state\s*=", line):
            lines[i], done = 'state = "off"\n', True
            break
    if not done:
        top = next((i for i, x in enumerate(lines) if x.lstrip().startswith("[")), len(lines))
        lines.insert(top, 'state = "off"\n')
    return "".join(lines)


def _write_folder(cdir, dest, files: dict) -> None:
    """The folder and its files with the modes `criteria check` accepts (755 / 644), whatever the umask; a
    criteria_dir created here gets 755 too."""
    if not cdir.exists():
        cdir.mkdir(parents=True)
        cdir.chmod(0o755)
    dest.mkdir()
    dest.chmod(0o755)
    for n, text in files.items():
        (dest / n).write_text(text, encoding="utf-8")
        (dest / n).chmod(0o644)


def do_new(cfg, slug: str, source: str | None) -> int:
    from pathlib import Path
    from . import critlocal
    if not critlocal.SLUG_RE.match(slug) or len(slug) > critlocal.SLUG_MAX:
        raise customcrit.Refused([{"path": "slug", "message": f"{slug!r}: lowercase letters, digits and single "
                                   f"underscores, {critlocal.SLUG_MAX} characters at most"}])
    cdir = critlocal.criteria_dir(cfg)
    why = critlocal.refusal(cfg, cdir)
    if why:
        raise customcrit.Refused([{"path": "criteria_dir", "message": why}])
    dest = cdir / slug
    if dest.exists():
        raise customcrit.Refused([{"path": "slug", "message": f"{dest} already exists"}])
    files = {}
    if source:
        src = Path(source).expanduser()
        if not (src / "criterion.toml").is_file():
            raise customcrit.Refused([{"path": "--from", "message": f"no criterion.toml in {src}"}])
        files = {n: (src / n).read_text(encoding="utf-8") for n in COPIED if (src / n).is_file()}
        files["criterion.toml"] = _off(files["criterion.toml"])
    else:
        files["criterion.toml"] = TEMPLATE.format(slug=slug, label=slug.replace("_", " ").capitalize())
    _write_folder(cdir, dest, files)
    print(f"criteria new: {dest} created ({', '.join(sorted(files))}), inactive (state = \"off\"); next: "
          f"criteria check {slug}, criteria bench {slug}")
    return 0


def _cost_text(cost) -> str:
    if cost is None:
        return "cost unknown (no database)"
    if not cost["text"] and not cost["photos"]:
        return "no model call"
    return f"first evaluation: {cost['text']} text call(s), {cost['photos']} photo call(s)"


def do_check(cfg, slug: str | None, as_json: bool) -> int:
    from . import critlocal
    out = critlocal.check(cfg, slug, allow_code=True)
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ok"] else 1
    if out["refused"]:
        print(f"criteria check: refused: {out['refused']}", file=sys.stderr)
        return 1
    if not out["criteria"]:
        print(f"criteria check: no criterion folder in {out['criteria_dir']}")
        return 0
    for c in out["criteria"]:
        state = critlocal.STATE_TEXT.get(c["state"], c["state"])
        head = f"{c['id']}  {c['label'] or ''} ({state}, {'active' if c['active'] else 'off'})"
        if c["version"]:
            head += f" version {c['version']}"
        print(head)
        for e in c["errors"]:
            print(f"  error: {e['path']}: {e['message']}")
        for e in c.get("warnings") or []:
            print(f"  warning: {e['path']}: {e['message']}")
        if c["cases"]:
            ok = sum(1 for k in c["cases"] if k.get("ok"))
            skipped = sum(1 for k in c["cases"] if k.get("ok") is None)
            print(f"  cases: {ok}/{len(c['cases'])} passed" + (f", {skipped} skipped" if skipped else ""))
        if not c["errors"] and c["state"] != "absent":
            print(f"  {_cost_text(c['cost'])}")
    print("criteria check: ok" if out["ok"] else "criteria check: errors found", file=sys.stderr)
    return 0 if out["ok"] else 1


def do_bench(cfg, args) -> int:
    from . import critbench, llm
    if args.calls > 0 and not llm.enabled(cfg):
        print("criteria bench: model disabled ([enrich] enabled = false): --calls ignored", file=sys.stderr)
    try:
        rep = critbench.bench(cfg, args.slug, sample=max(1, args.sample), listing_ids=args.listing,
                              calls=max(0, args.calls))
    except ValueError as e:
        print(f"criteria bench: {e}", file=sys.stderr)
        return 1
    if args.md:
        from pathlib import Path
        Path(args.md).write_text(critbench.render_md(rep), encoding="utf-8")
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
    else:
        print(critbench.render(rep))
    return 0


def do_sync(cfg) -> int:
    from . import critlocal
    out = critlocal.sync(cfg)
    if out.get("refused"):
        print(f"criteria sync: refused: {out['refused']}", file=sys.stderr)
        return 1
    print(f"criteria sync: {len(out['new'])} new, {len(out['changed'])} changed, {len(out['unchanged'])} unchanged, "
          f"{len(out['removed'])} absent from disk, {len(out['jobs'])} evaluation job(s)")
    for cid, err in sorted(out["errors"].items()):
        print(f"criteria sync: {cid} not served: {err}", file=sys.stderr)
    return 0


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {_toml_value(x)}" for k, x in v.items()) + " }"
    raise ValueError(f"cannot write {type(v).__name__} in TOML")


def export_toml(crit: dict) -> str:
    """A page criterion (a custom_criteria row) as the criterion.toml text of a folder, inactive. Its single question
    keeps the page phrase; the method's spec becomes the question's keys."""
    method = crit.get("method") or "model"
    spec = customcrit._spec_obj(crit.get("spec")) or {}
    analyzer = ("photos" if crit.get("uses_photos") else "text") if method == "model" else method
    ask_id = crit["id"][2:][:30].strip("_") or "question"
    lines = [f"# Exported from the page criterion {crit['id']} (python -m appart criteria export).",
             "schema = 1",
             f"label = {_toml_value(crit['label'])}",
             f"description = {_toml_value(crit.get('phrase') or '')}",
             f"group = {_toml_value(crit.get('grp') or 'Logement')}",
             f"answer = {_toml_value(crit.get('answer') or 'tri')}",
             f"polarity = {_toml_value(crit.get('polarity') or 'good')}",
             f"weight = {_toml_value(crit.get('default_weight', 4))}",
             f"cut = {_toml_value(bool(crit.get('cut_default')))}",
             'state = "off"', "", "[[ask]]",
             f"id = {_toml_value(ask_id)}",
             f"analyzer = {_toml_value(analyzer)}"]
    if crit.get("phrase"):
        lines.append(f"question = {_toml_value(crit['phrase'])}")
    lines += [f"{k} = {_toml_value(v)}" for k, v in spec.items()]
    return "\n".join(lines) + "\n"


def do_export(cfg, cid: str, slug: str | None) -> int:
    from . import critlocal
    dash = _dash(cfg)
    try:
        crit = next((r for r in customcrit.rows(dash, archived=True) if r["id"] == cid), None)
    finally:
        dash.close()
    if crit is None:
        raise customcrit.NotFound(cid)
    text = export_toml(crit)
    if not slug:
        print(text, end="")
        return 0
    if f"x_{slug}" == cid:
        raise customcrit.Refused([{"path": "--slug", "message": f"x_{slug} is the page criterion's own id: choose "
                                   "another slug (a folder cannot take the id of a page criterion)"}])
    if not critlocal.SLUG_RE.match(slug) or len(slug) > critlocal.SLUG_MAX:
        raise customcrit.Refused([{"path": "--slug", "message": f"{slug!r}: lowercase letters, digits and single "
                                   "underscores"}])
    cdir = critlocal.criteria_dir(cfg)
    why = critlocal.refusal(cfg, cdir)
    if why:
        raise customcrit.Refused([{"path": "criteria_dir", "message": why}])
    dest = cdir / slug
    if dest.exists():
        raise customcrit.Refused([{"path": "--slug", "message": f"{dest} already exists"}])
    _write_folder(cdir, dest, {"criterion.toml": text})
    print(f"criteria export: {dest / 'criterion.toml'} written, inactive (state = \"off\")")
    return 0


# ------------------------------------------------------------------------------------------------ entry point
def main(argv: list[str] | None = None) -> int:
    """Entry point of `python -m appart criteria [action] [options]`; returns the exit code."""
    args = _parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.action is None:                               # bare `criteria` = eval with its defaults
        args = argparse.Namespace(config=args.config, action="eval", id=None, limit=None, retry_failed=False,
                                  dry_run=False)
    from . import deploy as deploy_mod
    from .config import load_config
    try:
        cfg = load_config(args.config)
    except deploy_mod.ConfigError as e:
        print(f"criteria: {e}", file=sys.stderr)
        return 1
    try:
        if args.action == "eval":
            return do_eval(cfg, args)
        if args.action == "status":
            return do_status(cfg, args.json)
        if args.action == "list":
            return do_list(cfg, args.json)
        if args.action == "test":
            return do_test(cfg, args)
        if args.action == "new":
            return do_new(cfg, args.slug, args.source)
        if args.action == "check":
            return do_check(cfg, args.slug, args.json)
        if args.action == "bench":
            return do_bench(cfg, args)
        if args.action == "sync":
            return do_sync(cfg)
        if args.action == "export":
            return do_export(cfg, args.id, args.slug)
        if args.action in ("enable", "disable"):
            out = do_enable(cfg, args.id, args.action == "enable")
        else:
            conn = _dash(cfg)
            try:
                limit = customcrit.conf(cfg)["max_active"]
                if args.action == "add":
                    out = customcrit.add(conn, _fields(args, add=True), BY, max_active=limit)
                elif args.action == "set":
                    fields = _fields(args, add=False)
                    if not fields:
                        raise customcrit.Refused([{"path": "", "message": "nothing to change"}])
                    out = customcrit.update(conn, args.id, fields, BY, max_active=limit)
                else:                                     # remove
                    out = customcrit.archive(conn, args.id, BY)
            finally:
                conn.close()
    except (customcrit.Refused, householdcli.Refused) as e:
        for err in e.errors:
            print(f"refused: {err['path'] or '(root)'}: {err['message']}", file=sys.stderr)
        return 1
    except customcrit.Limit as e:
        print(f"refused: at most {e.max} active custom criteria (disable one first)", file=sys.stderr)
        return 1
    except customcrit.NotFound as e:
        print(f"refused: unknown or archived custom criterion: {e}", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0
