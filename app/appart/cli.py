"""Command line: uv run python -m appart {collect,features,status,export-json,config,migrate-config,...}"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import load_config


def _jinka_token_line(cfg) -> str:
    from .sources.jinka import token_info
    t = token_info(cfg)
    if "error" in t:
        return f"PROBLEM: {t['error']}"
    if t["days_left"] <= 0:
        return f"EXPIRED on {t['expires_at']}: renew AFFUT_JINKA_TOKEN"
    return f"expires {t['expires_at']} ({t['days_left']:.0f} days left)"


def _print_mail_problems(st) -> None:
    """What needs a look in the mail channel: alerts without listing, messages not parsed."""
    if not st:
        return
    if st["pending"]:
        print(f"  pending    {st['pending']} message(s) fetched but not parsed yet")
    if st["failed"]:
        print(f"  failed     {st['failed']} message(s) with a processing error")
    if st["unparsed_alerts_total"]:
        print(f"  PROBLEM    {st['unparsed_alerts_total']} alert e-mail(s) in which NO listing was recognised "
              "(parser to write / fix, then `mail --reparse`):")
        for m in st["unparsed_alerts"]:
            print(f"    #{m['id']} {m['kind']} {m['date'] or '-'} {m.get('subject') or ''!r}: {m['error']}")
    for m in st.get("other_from_sites") or []:
        print(f"  note       #{m['id']} from {m['sender']} classified 'other': {m['subject']!r}")


def _config_command(args) -> int:
    """`config check|show` and `migrate-config`: before load_config, so that an invalid file is reported, not raised."""
    from . import deploy
    if args.cmd == "migrate-config":
        from .config import migrate_text
        try:
            text, notes = migrate_text(args.src, args.base)
        except (OSError, deploy.ConfigError) as e:
            print(f"migrate-config: {e}", file=sys.stderr)
            return 1
        for n in notes:
            print(f"note: {n}", file=sys.stderr)
        if not args.out:
            sys.stdout.write(text)
            return 0
        out = Path(args.out)
        if out.exists():
            print(f"migrate-config: {out} exists; nothing written", file=sys.stderr)
            return 1
        out.write_text(text, encoding="utf-8")
        out.chmod(0o600)
        print(f"written: {out} (check: python -m appart --config {out} config check)", file=sys.stderr)
        return 0
    try:
        d = deploy.load(args.config)
    except deploy.ConfigError as e:
        for err in e.errors:
            print(f"error: {err['path'] or '(file)'}: {err['message']}", file=sys.stderr)
        return 1
    if args.action == "check":
        where = d.config_path or "no file (defaults)"
        kind = " (former config.toml: run migrate-config)" if d.legacy else ""
        print(f"ok: {where}{kind}")
        for w in _rent_only_warnings(d):         # a warning, never an error: the collect skips these sources
            print(f"warning: {w}", file=sys.stderr)
        return 0
    print(json.dumps(deploy.show(d), ensure_ascii=False, indent=2, default=str))
    return 0


def _sale_validated(site: str) -> bool:
    from . import sale_rules
    return bool(sale_rules.SALE_VALIDATED.get(site))


def _rent_only_warnings(d) -> list[str]:
    """`config check` of a household that buys (§10.3): one line per enabled source that only collects rentals."""
    from . import deal, household
    try:
        kind = household.load(d).kind
    except Exception:  # noqa: BLE001  no household readable yet: nothing to say
        return []
    return [f"sources.enabled: {n}: rentals only, not collected for a purchase"
            for n in d.raw.get("sources", {}).get("enabled") or [] if not deal.source_supported(n, kind)]


def _llm_off(cfg, name: str) -> bool:
    """The model is off ([enrich] enabled = false): the commands that only call it say so in one line and stop
    cleanly (exit 0: a cron must not report a failure for a choice of the installation)."""
    from . import llm
    if llm.enabled(cfg):
        return False
    print(f"{name}: model disabled ([enrich] enabled = false in affut.toml), nothing to do")
    return True


# Commands with their own parser (docs/ARCHITECTURE.md §8.7, §5.4): everything after the name is theirs.
DELEGATED = {"criteria": ("customcli", "custom criteria: eval, list, add, test, set, enable, disable, remove, status"),
             "household": ("householdcli", "household settings after the first start: show, set, destination add|archive"),
             "migrate-formulas": ("migformulas", "carry the member formulas of a former installation over to local "
                                                 "criteria: dry run, --apply to write (docs/MIGRATING.md)"),
             "setup": ("setupcli", "state of the installation, step by step: status [--json] [--online]"),
             "assistant": ("assistantcli", "the conversation with the assistant: wait, say, reply, done, status, "
                                           "history, serve (prompts/assistant.md)")}


def _delegated(argv: list[str]) -> tuple[str, list[str]] | None:
    """(command, its argv with --config passed on) when the first command word is one of DELEGATED."""
    config: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--config" and i + 1 < len(argv):
            config, i = ["--config", argv[i + 1]], i + 2
            continue
        if tok.startswith("--config="):
            config, i = ["--config", tok.split("=", 1)[1]], i + 1
            continue
        if tok in DELEGATED:
            return tok, config + argv[i + 1:]
        return None
    return None


def main(argv=None) -> int:
    from . import logsafe
    logsafe.install()                       # no credential in any log line (Authorization, tokens, exceptions)
    argv = list(sys.argv[1:] if argv is None else argv)
    found = _delegated(argv)
    if found is not None:
        import importlib
        mod = importlib.import_module(f".{DELEGATED[found[0]][0]}", __package__)
        return mod.main(found[1])
    ap = argparse.ArgumentParser(prog="appart", description=__doc__)
    ap.add_argument("--config", help="path of affut.toml (default: $AFFUT_CONFIG, ./affut.toml, /etc/affut/affut.toml); "
                                     "a former config.toml is still read")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("collect", help="one full run: fetch, upsert, history, removal checks, features")
    p.add_argument("--source", help="only this source (bienici, inli, cdchabitat, jinka, mail, captures)")
    p.add_argument("--save-raw", metavar="DIR", help="also write every HTTP answer in DIR (debugging)")
    p.add_argument("-v", "--verbose", action="store_true")
    p = sub.add_parser("transit-build", help="GTFS -> timetable and profiles of the door-to-door journeys (after a new GTFS download)")
    p.add_argument("--date", help="service day YYYYMMDD (default: [journeys] service_date; auto = next plain Tuesday)")
    p.add_argument("--destination", metavar="ID", help="only the profile of this transit destination (timetable kept when valid)")
    p = sub.add_parser("journeys", help="recompute the door-to-door journeys to every transit destination of every listing")
    p.add_argument("--force", action="store_true", help="ignore the cache of positions already computed")
    p = sub.add_parser("jobs", help="run the pending jobs of the household's changes (cron every 5 minutes)")
    p.add_argument("--once", action="store_true", help="one job at most")
    p.add_argument("--list", action="store_true", help="show the last jobs instead of running them")
    p = sub.add_parser("region", help="data pipeline of the region (regions/<id>/region.toml): download and build")
    p.add_argument("action", choices=("build", "check"), help="build: run the steps; check: validate region.toml")
    p.add_argument("--step", action="append", dest="steps", metavar="STEP",
                   help="osm | graph | gtfs | stations | lines | context | scope | transit (repeatable; default: all)")
    p = sub.add_parser("features", help="recompute the features table")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--all", action="store_true", help="every listing, every feature")
    g.add_argument("--home", action="store_true",
                   help="only the real cost / effective surface part (after an enrichment or a coefficient change)")
    p = sub.add_parser("adkind", help="offer or \"demande de location\": decide every listing again (table ad_kinds), "
                                      "or set one by hand")
    p.add_argument("--set", nargs=2, metavar=("ID", "KIND"),
                   help="by hand: listing id and offer | wanted | unknown-suspect | auto (auto: back to the rule)")
    p.add_argument("--note", help="short reason kept with a verdict set by hand")
    p.add_argument("--list", action="store_true", help="print the listings that are not plain offers")
    p = sub.add_parser("employer", help="housing reserved through Action Logement (\"1 %% logement\"): decide every "
                                        "listing again (table employer_schemes), or set one by hand")
    p.add_argument("--set", nargs=2, metavar=("ID", "SCHEME"),
                   help="by hand: listing id and reserved | probable | none | auto (auto: back to the rule)")
    p.add_argument("--note", help="short reason kept with a decision made by hand")
    p.add_argument("--list", action="store_true", help="print the listings flagged or decided by hand")
    sub.add_parser("status", help="per source: last run, counts active/missing/removed, last error")
    p = sub.add_parser("export-json", help="the read layer as JSON on stdout (or --out FILE)")
    p.add_argument("--out", metavar="FILE")
    p.add_argument("--status", action="append", choices=["active", "missing", "removed"],
                   help="only these statuses (repeatable)")
    p.add_argument("--with-raw", action="store_true", help="include the raw source objects")
    p.add_argument("--indent", type=int, default=None)
    p.add_argument("--id", type=int, help="only this listing: the full object, for a detail view")
    p = sub.add_parser("export-slim", help="slim list view as JSON (list, map, scoring); details via export-json --id")
    p.add_argument("--out", metavar="FILE")
    p.add_argument("--status", action="append", choices=["active", "missing", "removed"])
    p = sub.add_parser("export-details", help="one full JSON file per listing (<id>.json) in a directory")
    p.add_argument("--out-dir", metavar="DIR", required=True)
    p.add_argument("--status", action="append", choices=["active", "missing", "removed"])
    p = sub.add_parser("enrich", help="AI completion of the sheets (Claude Code CLI, headless); never run by collect")
    p.add_argument("--limit", type=int, help="listings in this run (default: enrich.per_run_cap)")
    p.add_argument("--id", type=int, action="append", help="listing id (repeatable); bypasses the default selection")
    p.add_argument("--retry-failed", action="store_true", help="also retry listings whose last attempt failed")
    p.add_argument("--force", action="store_true", help="re-enrich even when nothing changed")
    p.add_argument("--outdated", action="store_true",
                   help="only add the missing `home` part (layout, outdoor, energy facts) to the existing sheets, "
                        "which are otherwise kept; every such listing unless --limit / --id")
    p.add_argument("--workers", type=int, default=1, help="CLI calls run at the same time (default 1)")
    p = sub.add_parser("duel-reasons", help="map the free-text reasons of the dashboard's duels to criteria / themes")
    p.add_argument("--limit", type=int, help="reasons analysed in this run (default: duel_reasons.per_run_cap)")
    p.add_argument("--retry-failed", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    p = sub.add_parser("answer-notes", help="interpret the free-text answers of the dashboard's Questions page (suggestions only)")
    p.add_argument("--limit", type=int, help="notes analysed in this run (default: answer_notes.per_run_cap, 20)")
    p.add_argument("--retry-failed", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    p = sub.add_parser("mail", help="e-mail alerts: fetch new messages (read-only IMAP), parse, store the listings; "
                                    "`mail check`: test the mailbox (connect, folders, recognised alerts), store nothing")
    p.add_argument("action", nargs="?", choices=("check",), help="check: test the mailbox only")
    p.add_argument("--reparse", action="store_true",
                   help="no IMAP connection: classify and parse every stored .eml again (after a parser change)")
    p.add_argument("--site", choices=("leboncoin", "seloger", "pap"),
                   help="with --reparse: only the alert e-mails of this site (after its parser changed)")
    p.add_argument("-v", "--verbose", action="store_true")
    p = sub.add_parser("captures", help="browser captures (leboncoin, seloger, pap): parse the pending ones, store the listings")
    p.add_argument("--reprocess", action="store_true", help="process every stored capture again (after a parser change)")
    p.add_argument("--site", choices=("leboncoin", "seloger", "pap"),
                   help="only the captures of this site (with --reprocess: read ONE site's captures again after its parser changed)")
    p.add_argument("--clean-photos", action="store_true",
                   help="only: find the uploaded gallery files that are not pictures of their ad (dry run: counts only)")
    p.add_argument("--apply", action="store_true", help="with --clean-photos: move those files to rejected/ and update the indexes; "
                   "with --scope-recheck: set the listings aside (the sites of [captures] scope_recheck_sites, or --site)")
    p.add_argument("--scope-recheck", action="store_true",
                   help="only: stored listings whose now-known facts are outside the collection scope (dry run: counts and ids)")
    p.add_argument("--diagnose", action="store_true",
                   help="only: what the sale rules (app/appart/sale_rules.py) read in the latest sale pages captured "
                        "(page kind and rule, price, sale fields found and missing); writes nothing (docs/SOURCES.md)")
    p.add_argument("--limit", type=int, default=20, help="with --diagnose: number of captures shown (default 20)")
    p.add_argument("--all-pages", action="store_true", help="with --diagnose: rental pages too")
    p.add_argument("-v", "--verbose", action="store_true")
    p = sub.add_parser("dedup", help="duplicate publications: fingerprint the photos, recompute every group")
    p.add_argument("--report", action="store_true", help="print the groups with their evidence, and the near misses")
    p.add_argument("--no-fetch", action="store_true", help="no download: only the pictures already in the photo cache")
    p.add_argument("--photos-all", action="store_true",
                   help="merged galleries: download and fingerprint EVERY photo of the listings that share a flat (once; "
                        "four collected sites only), not only what the hourly budget allows")
    p.add_argument("--photos-retry", action="store_true", help="with --photos-all: try again the photos that failed")
    p = sub.add_parser("dup-cases", help="duplicate pairs waiting for a review, with everything needed to decide them")
    p.add_argument("--pending", action="store_true", help="the pairs without a decision (the default, and the only list)")
    p.add_argument("--class", dest="classes", action="append", choices=["uncertain", "near_miss", "probable"],
                   help="only this class (repeatable); default: every class")
    p.add_argument("--limit", type=int, help="at most N cases")
    p.add_argument("--json", action="store_true", help="JSON (one object: count, cases); default: one line per case")
    p = sub.add_parser("dup-decide", help="record a decision about two listings (ids of `dup-cases`) and group again")
    p.add_argument("id_a", type=int)
    p.add_argument("id_b", type=int)
    p.add_argument("decision", choices=["same", "different", "lots"])
    p.add_argument("--by", required=True, help="who decides: claude (automatic reviewer), or a dashboard profile p1 / p2")
    p.add_argument("--note", help="one line: why")
    p.add_argument("--dry-run", action="store_true", help="say what would happen, write nothing")
    p = sub.add_parser("recheck", help="cross-site re-check: queue the other publications of the flats that lost one, "
                                       "ask the collected sources again (within the per-run budget)")
    p.add_argument("--source", choices=("bienici", "inli", "cdchabitat", "jinka"), help="ask only this source")
    p.add_argument("--no-fetch", action="store_true", help="only write / close the requests: no source is asked")
    p.add_argument("--limit", type=int, help="publications asked per source (default: [recheck] max_per_source_per_run, 30)")
    p.add_argument("-v", "--verbose", action="store_true")
    p = sub.add_parser("cities", help="re-resolve every listing to its commune (official name, INSEE); no refetch")
    p.add_argument("--report", action="store_true", help="only list the unresolved city strings")
    for name, (_, text) in DELEGATED.items():               # listed in --help; dispatched before argparse
        sub.add_parser(name, help=text, add_help=False).add_argument("rest", nargs=argparse.REMAINDER)
    p = sub.add_parser("config", help="affut.toml: check it (exit 1 on an error) or show the resolved configuration")
    p.add_argument("action", choices=("check", "show"))
    p = sub.add_parser("migrate-config", help="write an affut.toml equivalent to a former config.toml (and its "
                                              "work place file): deployment, [household] seed, [advanced.*]")
    p.add_argument("--from", dest="src", required=True, help="the former config.toml")
    p.add_argument("--base", help="directory its relative paths are relative to (default: the file's directory; "
                                   "give the former app/ directory when migrating a copy)")
    p.add_argument("--out", help="file to write (refused when it exists); default: stdout")
    args = ap.parse_args(argv)
    if args.cmd in ("config", "migrate-config"):
        return _config_command(args)
    cfg = load_config(args.config)

    if args.cmd == "collect":
        from .collect import collect, setup_logging
        setup_logging(cfg, args.verbose)
        return collect(cfg, args.source, Path(args.save_raw).resolve() if args.save_raw else None)

    if args.cmd in ("enrich", "duel-reasons", "answer-notes") and _llm_off(cfg, args.cmd):
        return 0

    if args.cmd == "enrich":
        from .collect import setup_logging
        from .db import connect
        from .enrich import run
        setup_logging(cfg)
        conn = connect(cfg.db_path)
        try:
            ok_ids: list = []
            r = run(conn, cfg, ids=args.id, limit=args.limit, retry_failed=args.retry_failed, force=args.force,
                    outdated=args.outdated, workers=max(1, args.workers), ok_ids=ok_ids)
            from .features.compute import refresh_home
            refreshed = refresh_home(conn, cfg, ok_ids)      # cost / effective surface follow the new sheets
        finally:
            conn.close()
        print(f"enrich: selected={r['selected']} ok={r['ok']} failed={r['failed']} features_refreshed={refreshed}"
              + (f" STOPPED: {r['stopped']}" if r["stopped"] else ""))
        return 3 if r["stopped"] else 0

    if args.cmd == "mail" and args.action == "check":
        from .mail import check
        return check(cfg)

    if args.cmd == "mail":
        from .collect import setup_logging
        from .db import connect
        from .mail import mail_status, poll
        setup_logging(cfg, args.verbose)
        conn = connect(cfg.db_path)
        try:
            r = poll(conn, cfg, reparse=args.reparse, site=args.site)
            st = mail_status(conn)
        finally:
            conn.close()
        if r.get("skipped"):
            print(f"mail: {r['skipped']}")
            return 0
        print("mail: " + ("reparse" if args.reparse else
                          "fetched " + (", ".join(f"{f}={n}" for f, n in r["fetched"].items()) or "nothing"))
              + f"; processed={r['processed']} " + " ".join(f"{k}={n}" for k, n in sorted(r["kinds"].items())))
        for site, c in sorted(r["listings"].items()):
            print(f"  {site:<10} listings seen={c['n_seen']} new={c['n_new']} changed={c['n_changed']} "
                  f"out_of_scope={c['n_out_of_scope']}")
        for e in r["errors"]:
            print(f"  ERROR {e}")
        _print_mail_problems(st)
        return 1 if r["errors"] else 0

    if args.cmd == "captures" and args.diagnose:
        from . import sale_rules
        from .captures import diagnose
        items = diagnose(cfg, site=args.site, limit=max(1, args.limit), every=args.all_pages)
        for site in sorted({x["site"] for x in items} | ({args.site} if args.site else set())):
            print(f"{site}: sale rules {sale_rules.fingerprint(site)}, "
                  + ("validated" if sale_rules.SALE_VALIDATED.get(site) else "NOT VALIDATED"))
        if not items:
            print("no sale page among the stored captures" + (f" of {args.site}" if args.site else "")
                  + " (capture sale pages with the extension first; --all-pages shows the rental ones)")
        for x in items:
            print(f"{x['capture_id']} {x['site']} {x['page_type']} page={x['page_kind'] or 'unknown'}"
                  f" ({x['page_rule'] or 'no rule matched'}) {x['url'] or ''}")
            if x["error"]:
                print(f"  NOT UNDERSTOOD {x['error']} (stays pending; read again once the table changes)")
            for d in x["drafts"]:
                found = " ".join(f"{k}={v:g}" if isinstance(v, float) else f"{k}={v}" for k, v in d["found"].items())
                print(f"  ad {d['id']} {d['kind']} ({d['rule']}) {found or 'no sale field'}"
                      + (f"  missing: {', '.join(d['missing'])}" if d["missing"] else "")
                      + (f"  nature: {', '.join(d['nature_hint'])}" if d["nature_hint"] else "")
                      + (f"  RENT KEYS ON A SALE: {d['rent_keys']}" if d["kind"] == "buy" and d["rent_keys"] else ""))
        return 0

    if args.cmd == "captures":
        from .collect import run_lock, setup_logging
        from .db import connect
        setup_logging(cfg, args.verbose)
        with run_lock(cfg.path("lock_file")) as locked:      # same lock as `collect`: one writer of listings at a time
            if not locked:
                print("captures: a collect is running, nothing done (its own captures step does the work)")
                return 0
            conn = connect(cfg.db_path)
            if args.clean_photos:
                from .captures import clean_photos
                try:
                    c = clean_photos(conn, cfg, apply=args.apply)
                    if args.apply and c["ads_changed"]:
                        from .dedupcmd import run as run_dedup
                        run_dedup(conn, cfg, fetch=False)    # fingerprints of the listings whose pictures changed, groups (no download)
                finally:
                    conn.close()
                print(f"clean-photos ({'APPLIED' if c['applied'] else 'dry run, nothing changed: add --apply'}): "
                      f"{c['ads']} ads with uploaded pictures; foreign gallery files: {c['rejected']} in {c['ads_changed']} ads "
                      f"({'moved to rejected/' if c['applied'] else 'to move to rejected/'}); kept: {c['kept_gallery']} gallery, "
                      f"{c['kept_thumb']} thumbnails; ads left without a gallery picture: {c['left_without_gallery']} "
                      f"(of which without any picture: {c['left_without_photo']}); not judged: {c['no_keys']} without known "
                      f"picture keys, {c['no_listing']} without a listing"
                      + (f"; {c['busy']} folder(s) being written right now were left for the next run" if c["busy"] else ""))
                return 0
            if args.scope_recheck:
                from . import captures as cap
                try:
                    if args.apply:
                        sites = [args.site] if args.site else list(cfg.raw.get("captures", {}).get("scope_recheck_sites", cap.SCOPE_RECHECK_SITES))
                        runs: dict[str, int] = {}

                        def run_for(site):
                            if site not in runs:
                                runs[site] = cap._start_run(conn, site, cap.utcnow())
                            return runs[site]
                        sr = cap.scope_recheck(conn, cfg, apply=True, sites=sites, run_for=run_for)
                        for site, rid in runs.items():
                            notes = {"channel": "capture", "scope_recheck": True,
                                     "scope_out": sum(1 for x in sr["out"] if x["source"] == site),
                                     "scope_back": sum(1 for x in sr["back"] if x["source"] == site)}
                            conn.execute("UPDATE runs SET finished_at=?, status='ok', search_complete=0, requests=0, notes=? WHERE id=?",
                                         (cap.utcnow(), json.dumps(notes), rid))
                        conn.commit()
                        ids = {x["listing_id"] for k in ("out", "back") for x in sr[k]}
                        if ids:
                            from .features.compute import compute_for
                            compute_for(conn, cfg, ids)
                    else:
                        sites = [args.site] if args.site else None
                        sr = cap.scope_recheck(conn, cfg, apply=False, sites=sites)
                finally:
                    conn.close()
                from collections import Counter
                print(f"scope-recheck ({'APPLIED' if sr['applied'] else 'dry run, nothing changed: add --apply'}; sites: "
                      f"{', '.join(sites) if sites else 'leboncoin, seloger, pap'}): outside the scope: {len(sr['out'])}; back in scope: {len(sr['back'])}; "
                      f"held (ad page outside the scope, but a current result of the owner's declared search: nothing changed): {len(sr['held'])}")
                for k, n in sorted(Counter((x["source"], x["rule"], x["reason"]) for x in sr["out"]).items()):
                    print(f"  {k[0]:<10} {k[1]:<14} {k[2]}: {n}")
                for x in sr["out"] if args.verbose or len(sr["out"]) <= 40 else []:
                    print(f"    out  {x['source']} {x['source_id']} ({x['status']}) {x['rule']}: {x['reason']}")
                for x in sr["back"]:
                    print(f"    back {x['source']} {x['source_id']}")
                for x in sr["held"]:
                    print(f"    held {x['source']} {x['source_id']} {x['rule']}: {x['reason']}")
                return 0
            try:
                from .captures import run as run_captures
                r = run_captures(conn, cfg, reprocess=args.reprocess, site=args.site)
                from .dedupcmd import after_collect
                try:
                    after_collect(conn, cfg, gallery_fetch=False)    # fingerprints of uploaded pictures, duplicate groups; merged galleries from the files here
                except Exception as e:  # noqa: BLE001
                    print(f"  dedup step failed: {type(e).__name__}: {e}")
            finally:
                conn.close()
        print(f"captures: processed={r['captures']} drafts={r['drafts']} listings touched={len(r['touched'])}")
        for site, c in sorted(r["sites"].items()):
            print(f"  {site:<10} captures={c['captures']} (ad pages {c['ad_pages']}, search pages {c['search_pages']}) "
                  f"drafts={c['drafts']} distinct ads={c['ads']} new={c['n_new']} changed={c['n_changed']} "
                  f"out_of_scope={c['n_out_of_scope']} errors={c['errors']}")
        if r["skip_reasons"]:
            print("  scope_skips (leboncoin + seloger + pap, all time): "
                  + ", ".join(f"{k}={n}" for k, n in sorted(r["skip_reasons"].items(), key=lambda x: -x[1])))
        ph = r.get("photos") or {}
        if ph.get("with_photos"):
            print(f"  uploaded pictures: {ph['with_photos']} listings; fingerprints to refresh: "
                  f"{len(ph['to_fingerprint'])}; to enrich again: {len(ph['to_enrich'])} (next `enrich` run)")
        ab = r.get("absences") or {}
        for w in ab.get("walks", []):
            print(f"  walk {w['walk_id']} {w['site']} {w['outcome']}: ads={w['n_ads']} known={w['n_known']} missing={w['n_missing']} "
                  f"removed={w['n_removed']} left={w['n_left']}" + (f" ({w['note']})" if w["note"] else ""))
        for g in ab.get("gone", []):
            print(f"  gone {g['site']} {g['external_id']}: {g['outcome']}")
        for k, word in (("out", "outside the scope, set aside"), ("back", "back in scope")):
            for x in (r.get("scope_recheck") or {}).get(k, []):
                print(f"  scope {x['source']} {x['source_id']}: {word}" + (f" ({x['rule']}: {x['reason']})" if x["rule"] else ""))
        if ab.get("deferred"):
            print(f"  {ab['deferred']} walk(s) / gone event(s) wait for older captures to be processed first")
        for e in r["errors"]:
            print(f"  ERROR {e}")
        return 1 if r["errors"] and len(r["errors"]) >= max(1, r["captures"]) else 0
    if args.cmd == "answer-notes":
        from .answernotes import run
        r = run(cfg, limit=args.limit, retry_failed=args.retry_failed)
        if r["pending"] or r["stopped"] or args.verbose:
            print(f"answer-notes: dashboard={r['dashboard']} pending={r['pending']} done={r['done']} failed={r['failed']} "
                  f"skipped={r['skipped']}" + (f" STOPPED: {r['stopped']}" if r["stopped"] else ""))
        return 3 if r["stopped"] else 0
    if args.cmd == "duel-reasons":
        from .db import connect
        from .duelreasons import run
        conn = connect(cfg.db_path)
        try:
            r = run(conn, cfg, limit=args.limit, retry_failed=args.retry_failed)
        finally:
            conn.close()
        quiet = not (r["pending"] or r["stopped"]) and not args.verbose
        if not quiet:
            print(f"duel-reasons: dashboard={r['dashboard']} pending={r['pending']} mapped={r['mapped']} "
                  f"resent={r['resent']} failed={r['failed']} skipped={r['skipped']}"
                  + (f" STOPPED: {r['stopped']}" if r["stopped"] else ""))
        return 3 if r["stopped"] else 0

    if args.cmd == "cities":
        from .cities import recompute, unresolved
        from .db import connect
        conn = connect(cfg.db_path)
        try:
            if not args.report:
                r = recompute(conn, cfg)
                print(f"cities: {r['rows']} listings, {r['changed']} updated, distinct city strings "
                      f"{r['distinct_before']} -> {r['distinct_after']}, duplicate groups "
                      f"{r['groups_before']} -> {r['groups_after']} ({r['group_rows_changed']} rows changed group)")
            rows = unresolved(conn)
            print(f"unresolved: {sum(r['n'] for r in rows)} listings")
            for r in rows:
                print(f"  {r['n']:>3}  {r['source']:<11} {r['city_raw']!r} {r['postal_code']}  -> shown as {r['city']!r}")
        finally:
            conn.close()
        return 0

    if args.cmd == "dup-cases":
        import json as _json
        from . import dupreview
        conn = dupreview.connect(cfg.db_path)
        try:
            cases = dupreview.review_cases(conn, cfg.db_path, args.classes, args.limit)
        finally:
            conn.close()
        if args.json:
            print(_json.dumps({"count": len(cases), "cases": cases}, ensure_ascii=False, indent=1))
        else:
            for c in cases:
                print(f"#{c['a']['id']:<5} #{c['b']['id']:<5} {c['class']:<10} {c['rule']:<24} {c['stands']:<6} "
                      f"{c['a'].get('source')} / {c['b'].get('source')}  {c['a'].get('city') or '?'}  "
                      f"{c['a'].get('surface')} / {c['b'].get('surface')} m2  {c['a'].get('rent_cc')} / {c['b'].get('rent_cc')} EUR")
            print(f"{len(cases)} pending cases")
        return 0

    if args.cmd == "dup-decide":
        from . import dupreview
        from .db import utcnow
        if args.by not in dupreview.AI_DECIDERS + ("p1", "p2"):
            print(f"dup-decide: unknown decider {args.by!r} (claude, p1 or p2)")
            return 2
        conn = dupreview.connect(cfg.db_path)
        try:
            a, b = sorted((args.id_a, args.id_b))
            old = conn.execute("SELECT * FROM dup_decisions WHERE a_id=? AND b_id=?", (a, b)).fetchone()
            known = conn.execute("SELECT COUNT(*) FROM listings WHERE id IN (?,?)", (a, b)).fetchone()[0]
            if a == b or known < 2:
                print(f"dup-decide: refused, unknown listing or the same listing twice (#{args.id_a}, #{args.id_b})")
                return 1
            if old is not None and args.by in dupreview.AI_DECIDERS and old["decided_by"] not in dupreview.AI_DECIDERS:
                print(f"dup-decide: refused, #{a} / #{b} was decided by {old['decided_by']} ({old['decision']}): "
                      f"a decision of {args.by} never replaces a human one")
                return 1
            was = f" (replaces {old['decision']} by {old['decided_by']})" if old is not None else ""
            if args.dry_run:
                print(f"dup-decide: dry run, would record #{a} / #{b} = {args.decision} by {args.by}{was}; nothing written")
                return 0
            d = dupreview.decide(conn, a, b, args.decision, args.by, args.note, utcnow())
            res = dupreview.apply(conn, cfg.raw, utcnow())
            out = dupreview.outcome(res, d)
            print(f"dup-decide: decision #{d['id']} recorded, #{a} / #{b} = {args.decision} by {args.by}{was}; "
                  + ("applied" if out["applied"] else f"NOT applied ({out['reason']})")
                  + (f"; {len(out['conflicts'])} decision(s) in conflict" if out["conflicts"] else ""))
        except dupreview.Superseded as e:
            print(f"dup-decide: refused, {e}")
            return 1
        finally:
            conn.close()
        return 0

    if args.cmd == "dedup":
        from .db import connect
        from .dedupcmd import listings_for_report, run
        from .features import dedup
        conn = connect(cfg.db_path)
        try:
            def progress(done, total):
                print(f"  gallery: {done} / {total} photos downloaded", flush=True)
            stats, res = run(conn, cfg, fetch=not args.no_fetch, gallery_budget=None if args.photos_all else 0,
                             gallery_retry=args.photos_retry, progress=progress if args.photos_all else None)
            print(f"photos: {stats['listings']} listings fingerprinted ({stats['hashed']} pictures, "
                  f"{stats['fetched_listings']} listings downloaded, {stats['left']} still without their pictures)")
            g = stats.get("gallery")
            if g:
                print(f"gallery: {g['flats_listings']} listings share a flat; photos looked at now: {g['local']} uploaded files, "
                      f"{g['cached']} from the photo cache, {g['fetched']} downloaded, {g['failed']} failed, {g['gone']} gone "
                      f"(404); {g['left']} left to download" + ("" if args.photos_all else " (dedup --photos-all)")
                      + f"; never requested (blocked host): {g['never']}; beyond the cap per listing: {g['over_cap']}")
                k = g.get("kinds") or {}
                if k:
                    print(f"kinds: {k['photos']} photos looked at: {k['rule']} named by the image statistics, {k['ai_cached']} by an answer "
                          f"of the model already known, {k['asked']} by asking it now; {k['plans']} floor plans; {k['left']} candidates left "
                          "to ask" + (f"; stopped: {k['stopped']}" if k.get("stopped") else ""))
                c = g.get("crops") or {}
                if c:
                    print(f"crops: {c['pairs']} pairs of photos compared in {c['flats']} flats ({c['seconds']} s), {c['same']} are one picture "
                          f"framed differently; {c['left']} pairs left" + (" (crop comparison skipped: OpenCV missing)" if c.get("skipped") else ""))
            if res is None:
                print("dedup: disabled ([dedup] enabled = false in config.toml), groups left as they are")
                return 0
            print(f"dedup: {len(res.members)} groups, {sum(len(m) for m in res.members.values())} listings in a group, "
                  f"{len(res.twins)} twin-lot pairs left apart, {len(res.weak)} near misses, "
                  f"{sum(1 for e in res.candidates if e['cls'] in ('uncertain', 'near_miss'))} pairs to review, "
                  f"{len(res.applied)} decisions applied"
                  + (f", {len(res.conflicts) + len(res.orphans)} decisions with a PROBLEM" if res.conflicts or res.orphans else ""))
            if args.report:
                from . import dupreview
                print(dedup.report(listings_for_report(conn), res))
                print(dupreview.report(conn, res))
        finally:
            conn.close()
        return 0

    if args.cmd == "transit-build":
        from .features import journeys
        print(json.dumps(journeys.build(cfg, args.date, destination=args.destination), ensure_ascii=False, indent=1))
        print("next: python -m appart journeys   (the positions are recomputed: the cache is keyed by timetable)")
        return 0

    if args.cmd == "jobs":
        from . import jobs
        from .collect import run_lock
        if args.list:
            conn = jobs.connect(jobs.dash_path(cfg))
            for r in conn.execute("SELECT id, kind, payload, state, requested_by, requested_at, finished_at, error "
                                  "FROM jobs ORDER BY id DESC LIMIT 30"):
                print(json.dumps(dict(r), ensure_ascii=False))
            conn.close()
            return 0
        with run_lock(cfg.path("lock_file")) as locked:      # never at the same time as a collection
            if not locked:
                print("a collection is running: its start runs the jobs")
                return 0
            res = jobs.run(cfg, once=args.once)
        print(json.dumps(res))
        return 1 if res["failed"] else 0

    if args.cmd == "region":
        from . import region
        if args.action == "check":
            errors = region.validate(region.load(cfg.deploy))
            for e in errors:
                print(f"{e.get('path')}: {e.get('message')}")
            return 1 if errors else 0
        print(json.dumps(region.build(cfg, args.steps), ensure_ascii=False, indent=1, default=str))
        return 0

    if args.cmd == "journeys":
        import time
        from .db import connect
        from .features.compute import refresh_journeys
        t0 = time.time()
        conn = connect(cfg.db_path)
        n = refresh_journeys(conn, cfg, force=args.force)
        conn.close()
        print(f"door-to-door journeys written for {n} listings in {time.time() - t0:.0f} s")
        return 0

    if args.cmd == "features":
        from .db import connect
        from .features.compute import compute_for, refresh_home
        conn = connect(cfg.db_path)
        n = refresh_home(conn, cfg) if args.home else compute_for(conn, cfg, None)
        conn.close()
        print(f"features recomputed for {n} listings" + (" (home part only)" if args.home else ""))
        return 0

    if args.cmd == "adkind":
        from .db import connect
        from .features import adkind
        conn = connect(cfg.db_path)
        try:
            if args.set:
                lid, kind = args.set
                try:
                    v = adkind.set_human(conn, int(lid), None if kind == "auto" else kind, args.note)
                except ValueError as e:
                    print(f"adkind: {e}")
                    return 2
                if v is None:
                    print(f"adkind: no listing {lid}")
                    return 1
                print(f"listing {lid}: {v['kind']} ({v['basis']}" + (f": {v['reason']}" if v["reason"] else "") + ")")
                if cfg.raw.get("dedup", {}).get("enabled", False):
                    from .features.compute import regroup
                    regroup(conn, cfg)               # a wanted ad is in no duplicate group
                    conn.commit()
                return 0
            r = adkind.refresh_all(conn)
            print(f"ad kinds: {r['listings']} listings, {r['changed']} verdicts written")
            for source, kinds in r["counts"].items():
                print(f"  {source:<10} " + "  ".join(
                    f"{k}={sum(b.values())} (" + ", ".join(f"{bk} {n}" for bk, n in b.items()) + ")" for k, b in kinds.items()))
            if args.list:
                for row in conn.execute(
                        "SELECT l.id, l.source, l.status, k.kind, k.basis, l.title, k.reason FROM ad_kinds k "
                        "JOIN listings l ON l.id = k.listing_id WHERE k.kind != 'offer' ORDER BY k.kind, l.id"):
                    print(f"  {row[0]:>5} {row[1]:<10} {row[2]:<8} {row[3]:<15} {row[4]:<10} {row[5]!r} <- {row[6]!r}")
        finally:
            conn.close()
        return 0

    if args.cmd == "employer":
        from .db import connect
        from .features import employer
        conn = connect(cfg.db_path)
        try:
            if args.set:
                lid, scheme = args.set
                try:
                    v = employer.set_human(conn, int(lid), None if scheme == "auto" else scheme, args.note)
                except ValueError as e:
                    print(f"employer: {e}")
                    return 2
                if v is None:
                    print(f"employer: no listing {lid}")
                    return 1
                print(f"listing {lid}: {v['scheme'] or 'not flagged'}" + (f" ({v['basis']}" + (f": {v['reason']}" if v["reason"] else "") + ")" if v["basis"] else ""))
                return 0
            r = employer.refresh_all(conn)
            print(f"employer schemes: {r['listings']} listings, {r['changed']} verdicts written")
            for source, schemes in r["counts"].items():
                print(f"  {source:<10} " + "  ".join(
                    f"{k}={sum(b.values())} (" + ", ".join(f"{bk} {n}" for bk, n in b.items()) + ")" for k, b in schemes.items()))
            if args.list:
                for row in conn.execute(
                        "SELECT l.id, l.source, l.status, e.scheme, e.basis, l.title, e.reason FROM employer_schemes e "
                        "JOIN listings l ON l.id = e.listing_id ORDER BY e.scheme, l.id"):
                    print(f"  {row[0]:>5} {row[1]:<10} {row[2]:<8} {row[3]:<9} {row[4]:<6} {row[5]!r} <- {row[6]!r}")
        finally:
            conn.close()
        return 0

    if args.cmd == "recheck":
        from .collect import setup_logging
        from .recheck import run_now
        setup_logging(cfg, args.verbose)
        res = run_now(cfg, args.source, fetch=not args.no_fetch, limit=args.limit)
        if res is None:
            print("a collect is running: nothing done")
            return 0
        e = res["enqueue"]
        print(f"requests   new={e['requested']} ({' '.join(f'{k}={v}' for k, v in sorted(e['by_source'].items())) or '-'}) "
              f"uncheckable={e['uncheckable']}")
        for name, r in res["sources"].items():
            print(f"{name:<10} " + " ".join(f"{k}={v}" for k, v in r.items() if v is not None))
        print("settled    " + (" ".join(f"{k}={v}" for k, v in sorted(res["settled"].items())) or "-"))
        return 0

    if args.cmd == "status":
        from .db import connect

        def bienici_validated() -> bool:
            from .sources.bienici import SALE_VALIDATED
            return SALE_VALIDATED
        from .readlayer import source_status
        conn = connect(cfg.db_path)
        rows = source_status(conn)
        try:        # a gallery never shows another address (sources/base.py): caught the CDC Habitat parser, 11/2026
            from .sources.base import foreign_photo_suspects
            foreign = foreign_photo_suspects(conn)
        except Exception:  # noqa: BLE001  a check never breaks `status`
            foreign = {}
        conn.close()
        if not rows:
            print("no run yet")
        for s in rows:
            r, n = s["last_run"], s["counts"]
            print(f"{s['source']}")
            if r:
                print(f"  last run   #{r['id']} {r['status']}  {r['started_at']} -> {r['finished_at']}  "
                      f"requests={r['requests']} seen={r['n_seen']} new={r['n_new']} changed={r['n_changed']} "
                      f"details={r['n_details']} missing={r['n_missing']} removed={r['n_removed']} "
                      f"reopened={r['n_reopened']} out_of_scope={r['n_out_of_scope']}")
            print(f"  last ok    {s['last_ok_at'] or 'never'}")
            print(f"  listings   active={n['active']} missing={n['missing']} removed={n['removed']}")
            if s.get("wanted"):
                print(f"  rental requests set aside: {s['wanted']} (kept in the database, shown nowhere; `adkind --list`)")
            if s.get("out_of_scope"):
                print(f"  set aside out of scope: {s['out_of_scope']} (ads still online, set aside by the scope re-check: "
                      f"not counted as removed, shown nowhere; `captures --scope-recheck`)")
            e = s["last_error"]
            print(f"  last error {e['at'] + ' ' + e['error'] if e else 'none'}")
            if s.get("unresolved_cities"):
                print(f"  cities     {s['unresolved_cities']} listings not resolved to a commune (see `cities --report`)")
            if cfg.deal == "buy" and s["source"] == "bienici" and not bienici_validated():
                print("  sale       NOT VALIDATED (assumed field names, docs/SOURCES.md)")
            if cfg.deal == "buy" and s["source"] == "jinka" and not _sale_validated("jinka"):
                print("  sale       NOT VALIDATED (assumed search_type value and price key, app/appart/sale_rules.py; "
                      "docs/SOURCES.md)")
            if s["source"] == "jinka":
                print(f"  token      {_jinka_token_line(cfg)}")
            if foreign.get(s["source"]):
                f = foreign[s["source"]]
                print(f"  PROBLEM    photos: {f['listings']} listings store a photo that another {s['source']} listing more than "
                      f"1 km away (or in another commune) stores too ({f['pairs']} pairs, e.g. "
                      + ", ".join(f"{a}/{b}: {n}" for a, b, n, _ in f["examples"]) + "): the parser takes pictures of other ads")
        if not any(s["source"] == "jinka" for s in rows) and cfg.source("jinka"):
            print(f"jinka\n  token      {_jinka_token_line(cfg)}")
        if cfg.deal == "buy":                    # a purchase (§10.3): what the collect leaves out
            from .deal import source_supported
            configured = list(cfg.raw.get("collect", {}).get("sources", [])) or []
            skipped = [n for n in configured if not source_supported(n, "buy")]
            if skipped:
                print(f"rentals only (not collected for a purchase): {', '.join(skipped)}")
        try:
            from .recheck import status as recheck_status
            conn = connect(cfg.db_path)
            rs = recheck_status(conn)
            conn.close()
            if rs["pending"] or rs["done"]:
                n = sum(rs["pending"].values())
                print("rechecks (another publication of the same dwelling was removed)")
                print(f"  pending    {n}"
                      + (" (" + " ".join(f"{k}={v}" for k, v in sorted(rs["pending"].items())) + ")" if n else "")
                      + (f"  oldest request {rs['oldest']}" if rs["oldest"] else ""))
                if n:
                    print("  channel    " + " ".join(f"{'server' if k == 'server' else 'browser'}={v}"
                                                     for k, v in sorted(rs["pending_channel"].items())))
                if rs["done"]:
                    print("  done       " + " ".join(f"{k}={v}" for k, v in sorted(rs["done"].items())))
        except Exception:  # noqa: BLE001  never breaks `status`
            pass
        from .mail import mail_status
        conn = connect(cfg.db_path)
        st = mail_status(conn)
        conn.close()
        if st and (st["messages"] or cfg.raw.get("mail")):
            print("mail (alert e-mails: leboncoin, seloger, pap)")
            print(f"  messages   {st['messages']}  last fetched {st['last_fetched_at'] or 'never'}  "
                  f"newest message {st['last_message_date'] or '-'}")
            for kind, k in st["kinds"].items():
                extra = f"  listings={k['listings'] or 0} stored={k['stored'] or 0}" if kind.endswith("_alert") else ""
                print(f"  {kind:<14} {k['messages']}{extra}")
            _print_mail_problems(st)
        try:
            from .captures import status as captures_status
            conn = connect(cfg.db_path)
            cs = captures_status(conn, cfg)
            conn.close()
            if cs["total"]:
                print("captures (browser extension: leboncoin, seloger, pap)")
                print(f"  received   {cs['total']}  last {cs['last_received_at']}  "
                      + " ".join(f"{k}={n}" for k, n in sorted(cs["by_site"].items())))
                print(f"  waiting    {cs['waiting']}")
                for e in cs["errors"]:
                    print(f"  PROBLEM    {e['capture_id']} {e['site']} {e['page_type']}: {e['error']}")
                for sig, n in sorted(cs.get("foreign_searches", {}).items()):
                    print(f"  foreign    {n} search capture(s) of \"{sig}\": not one of the owner's searches of that site "
                          f"(ads stored, no search membership, walks not applied)")
            wk = cs["walks"]
            if wk["outcomes"] or wk["waiting"] or cs["gone"]:
                print("  walks      " + (" ".join(f"{k}={n}" for k, n in sorted(wk["outcomes"].items())) or "none applied")
                      + f"  waiting={wk['waiting']}  last complete: "
                      + " ".join(f"{s}={at or 'never'}" for s, at in sorted(wk["last_complete"].items())))
                if cs["gone"]:
                    print("  gone       " + " ".join(f"{k}={n}" for k, n in sorted(cs["gone"].items())))
                for w in wk.get("short", []):
                    print(f"  PROBLEM    walk {w['walk_id']} {w['site']} of {w['walk_at']} not applied ({w['note']}): "
                          f"walk that search again")
                for w in wk["suspect"]:
                    print(f"  PROBLEM    walk {w['walk_id']} {w['site']} of {w['walk_at']} looks incomplete ({w['note']}): "
                          f"no listing was marked missing; walk that search again")
        except Exception as e:  # noqa: BLE001  the dashboard database is not ours
            print(f"captures\n  status unavailable ({type(e).__name__})")
        if cfg.deal == "buy":
            from . import sale_rules
            sites = sale_rules.unvalidated(("leboncoin", "seloger", "pap"))
            if sites:
                print(f"sale pages and alert e-mails\n  NOT VALIDATED {', '.join(sites)} (assumed URL segments, field "
                      f"names and labels, app/appart/sale_rules.py; check: captures --diagnose, docs/SOURCES.md)")
        return 0

    if args.cmd == "export-details":
        from .readlayer import load_listings
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        n = 0
        for l in load_listings(cfg=cfg, statuses=args.status):
            (out_dir / f"{l['id']}.json").write_text(json.dumps(l, ensure_ascii=False), encoding="utf-8")
            n += 1
        print(f"{n} listings -> {out_dir}/<id>.json", file=sys.stderr)
        return 0

    if args.cmd == "export-json" and args.id is not None:
        from .readlayer import get_listing
        one = get_listing(args.id, cfg=cfg, with_raw=args.with_raw)
        if one is None:
            print(f"no listing with id {args.id}", file=sys.stderr)
            return 1
        text = json.dumps(one, ensure_ascii=False, indent=args.indent)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text + "\n")
        return 0

    if args.cmd in ("export-json", "export-slim"):
        from .readlayer import export, export_slim
        if args.cmd == "export-slim":
            args.indent = None
            payload = export_slim(cfg=cfg, statuses=args.status)
        else:
            payload = export(cfg=cfg, statuses=args.status, with_raw=args.with_raw)
        text = json.dumps(payload, ensure_ascii=False, indent=args.indent,
                          separators=(",", ":") if args.cmd == "export-slim" else None)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"{payload['count']} listings -> {args.out}", file=sys.stderr)
        else:
            sys.stdout.write(text + "\n")
        return 0
    return 2
