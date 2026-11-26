"""`python -m appart criteria …`: the commands of the custom criteria (docs/ARCHITECTURE-H.md §11.1.6).

    python -m appart criteria                        # = eval: evaluates what is missing, capped (scheduled task)
    python -m appart criteria list [--json]          # built-in criteria (on or off) and custom ones, with their rate
    python -m appart criteria add "Pas de vis-à-vis" --phrase "Le logement n'a pas de vis-à-vis proche"
            [--answer tri|scale] [--polarity good|bad] [--cut] [--weight 4] [--group Logement]
            [--method model|keyword|field|poi] [--spec '{"any": ["sans vis-à-vis"]}'] [--photos] [--id x_vis_a_vis]
    python -m appart criteria test (x_vis_a_vis | --phrase "…" [same options]) [--sample 5] [--listing 812]...
    python -m appart criteria set x_vis_a_vis [--label …] [--phrase …] [--polarity …] [--cut | --no-cut] [--weight …]
    python -m appart criteria enable <id> | disable <id>   # optional built-in criterion (parking, pets…) or custom
    python -m appart criteria remove x_vis_a_vis     # archive
    python -m appart criteria eval [--id x_…] [--limit N] [--retry-failed] [--dry-run]
    python -m appart criteria status                 # per criterion: eligible, evaluated, known, failed, calls left

Writes go to dashboard.db with the author `cli`, through the functions of the routes (customcrit.add, update,
archive); a built-in criterion is turned on or off in the household's `criteria.enabled` (householdcli.set_value).
`test` calls the model directly for the method `model` (a command of app/), and computes the other methods at once.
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
    p.add_argument("--phrase", help="l'énoncé à vérifier sur chaque annonce (200 caractères au plus)")
    p.add_argument("--answer", choices=customcrit.ANSWERS, default=d("tri"), help="tri : oui / non ; scale : note")
    p.add_argument("--polarity", choices=customcrit.POLARITIES, default=d("good"),
                   help="good : c'est un plus ; bad : c'est un moins")
    p.add_argument("--weight", type=float, default=d(4.0), help="poids par défaut (0 à 100)")
    p.add_argument("--group", default=d("Logement"), help="rubrique : " + ", ".join(customcrit.GROUPS))
    p.add_argument("--method", choices=customcrit.METHODS, default=d("model"),
                   help="model : lu par le modèle ; keyword : mot-clé dans le texte ; field : donnée de l'annonce ; "
                        "poi : distance à un lieu (pas d'école dans cette version)")
    p.add_argument("--spec", help="paramètres JSON de la méthode (model : aucun)")


def _eval_options(p) -> None:
    p.add_argument("--id", help="un seul critère")
    p.add_argument("--limit", type=int, help="les N annonces actives les plus récentes")
    p.add_argument("--retry-failed", action="store_true", help="refait les échecs")
    p.add_argument("--dry-run", action="store_true", help="compte les appels, n'écrit rien, n'appelle rien")


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="appart criteria", description="Critères personnalisés et critères fournis.")
    ap.add_argument("--config", help="chemin de affut.toml")
    sub = ap.add_subparsers(dest="action")
    p = sub.add_parser("list", help="critères fournis et personnalisés, avec leur taux")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("add", help="ajoute un critère personnalisé")
    p.add_argument("label")
    _crit_options(p, add=True)
    p.add_argument("--cut", action="store_true", help="écarter les annonces où ce n'est pas le cas")
    p.add_argument("--photos", action="store_true", help="relire les photos (non disponible dans cette version)")
    p.add_argument("--id", help="identifiant x_… (absent : tiré du libellé)")
    p.add_argument("--off", action="store_true", help="créé désactivé")
    p = sub.add_parser("test", help="essaie un critère sur 5 annonces et imprime les réponses avec leur preuve")
    p.add_argument("id", nargs="?", help="un critère enregistré (absent : --phrase)")
    p.add_argument("--label")
    _crit_options(p, add=True)
    p.add_argument("--sample", type=int, default=5, help="nombre d'annonces (5 par défaut, 20 au plus)")
    p.add_argument("--listing", type=int, action="append", default=[], help="identifiant d'annonce (répétable)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("set", help="modifie un critère personnalisé")
    p.add_argument("id")
    p.add_argument("--label")
    _crit_options(p, add=False)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--cut", dest="cut", action="store_true", default=None)
    g.add_argument("--no-cut", dest="cut", action="store_false")
    p.add_argument("--position", type=int)
    for name, text in (("enable", "active un critère fourni optionnel ou personnalisé"),
                       ("disable", "désactive un critère fourni optionnel ou personnalisé")):
        p = sub.add_parser(name, help=text)
        p.add_argument("id")
    p = sub.add_parser("remove", help="archive un critère personnalisé (son identifiant n'est jamais réutilisé)")
    p.add_argument("id")
    p = sub.add_parser("eval", help="évalue ce qui manque, plafonné par [criteria] per_run_cap")
    _eval_options(p)
    p = sub.add_parser("status", help="par critère : évaluables, évaluées, connues, échecs, appels restants")
    p.add_argument("--json", action="store_true")
    return ap


# ------------------------------------------------------------------------------------------------ helpers
def _spec(raw):
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        raise customcrit.Refused([{"path": "spec", "message": "JSON invalide"}]) from None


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
        return "taux inconnu"
    s = f"{cov['evaluated']} annonces évaluées sur {cov['eligible']}, dont {cov['known']} avec une réponse"
    if cov.get("failed"):
        s += f", {cov['failed']} échec(s)"
    return s + (" (évaluation en cours)" if cov.get("pending") else "")


def _print_results(results: list[dict]) -> None:
    words = {"yes": "oui", "no": "non", "unknown": "inconnu"}
    for r in results:
        state = r.get("state")
        head = f"  {r['key']}  {r['title']}\n      "
        if state == "done":
            v = r.get("value")
            ans = words.get(v, str(v))
            if r.get("score") is not None and v not in ("yes", "no"):
                ans = f"{ans} ({round(r['score'] * 100)} %)"
            ev = f" : « {r['evidence']} »" if r.get("evidence") else ""
            print(f"{head}{ans}{ev}")
        elif state == "not_eligible":
            print(f"{head}non évaluable par cette méthode (fiche ou texte absent)")
        elif state == "failed":
            print(f"{head}échec : {r.get('error', '')}")
        else:
            print(f"{head}en attente")


# ------------------------------------------------------------------------------------------------ actions
def do_list(cfg, as_json: bool) -> int:
    from . import criteria, household as household_mod
    d = cfg.deploy
    h = household_mod.load(d)
    entries = criteria.resolved(h, d)
    if as_json:
        print(json.dumps({"criteria": entries}, ensure_ascii=False, indent=2))
        return 0
    print("Critères fournis :")
    for c in entries:
        if c["kind"] in ("custom", "destination"):
            continue
        state = "actif" if c["enabled"] else "désactivé"
        if not c["available"]:
            state += ", indisponible" + (f" ({c['unavailable_reason']})" if c.get("unavailable_reason") else "")
        opt = " (optionnel)" if c["kind"] == "optional" else ""
        print(f"  {c['id']:<18} {c['label']}{opt} : {state}")
    customs = [c for c in entries if c["kind"] == "custom"]
    print(f"Critères personnalisés ({len(customs)}, {customcrit.conf(cfg)['max_active']} actifs au plus) :")
    for c in customs:
        x = c["custom"]
        state = "actif" if c["enabled"] else "désactivé"
        if not c["available"]:
            state += ", non évalué : l'enrichissement par modèle est désactivé ([enrich] enabled)"
        print(f"  {c['id']}  {c['label']} ({state})\n      {x['phrase']}\n      {x['explain']}\n"
              f"      {_rate(x['coverage'])}")
    print("(Pas de distance à une école dans cette version : aucune école dans les données.)")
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
        raise customcrit.Refused([{"path": "phrase", "message": "un critère enregistré (x_…) ou --phrase"}])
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
        print(f"criteria test : {llm.DISABLED} ([enrich] enabled = false dans affut.toml) : la méthode « model » "
              "ne peut pas être essayée ; ce critère ne compte pas dans les notes", file=sys.stderr)
        return 1
    conn = connect(cfg.db_path)
    try:
        ids = list(args.listing) or customcrit.sample_ids(conn, crit, max(1, min(20, args.sample)))
        results = customcrit.trial_plain(conn, crit, ids, cfg) if crit["method"] != "model" else []
    finally:
        conn.close()
    if not ids:
        print("criteria test : aucune annonce évaluable par cette méthode", file=sys.stderr)
        return 1
    calls = 0
    if crit["method"] == "model":
        try:
            out = customcrit.trial_model(cfg, crit, ids)
        except llm.LLMStop as e:
            print(f"criteria test : arrêt du modèle ({str(e)[:200]}), rien d'écrit", file=sys.stderr)
            return 1
        results, calls = out["results"], out["calls"]
    if args.json:
        print(json.dumps({"version": crit["version"], "calls": calls, "results": results}, ensure_ascii=False,
                         indent=2))
        return 0
    print(f"Essai de « {crit['phrase']} » ({customcrit.explain(crit)}), {len(results)} annonce(s), "
          f"{calls} appel(s) au modèle :")
    _print_results(results)
    return 0


def do_enable(cfg, cid: str, on: bool) -> dict:
    from . import criteria
    conn = _dash(cfg)
    try:
        if cid.startswith("x_"):
            out = customcrit.update(conn, cid, {"state": "active" if on else "off"}, BY,
                                    max_active=customcrit.conf(cfg)["max_active"])
            return {"id": cid, "state": out["criterion"]["state"], "revision": out["revision"], "jobs": out["jobs"]}
        entry = next((c for c in criteria.registry() if c["id"] == cid), None)
        if entry is None:
            raise customcrit.Refused([{"path": "id", "message": f"critère inconnu : {cid}"}])
        if entry["kind"] != "optional":
            raise customcrit.Refused([{"path": "id", "message": f"{cid} est un critère de base, toujours actif "
                                                                "(son poids se règle dans la formule)"}])
        pack_fr = cfg.deploy.pack_enabled("fr") if cfg.deploy is not None else True
        settings, _ = householdcli.read_settings(conn, pack_fr)
        current = list(settings["criteria"]["enabled"])
        new = ([*current, cid] if cid not in current else current) if on else [x for x in current if x != cid]
        res = householdcli.set_value(conn, "criteria.enabled", json.dumps(new), pack_fr)
        return {"id": cid, "enabled": on, "revision": res["revision"], "jobs": res["jobs"]}
    finally:
        conn.close()


def do_eval(cfg, args) -> int:
    from . import llm
    res = customcrit.run(cfg, criterion_id=args.id, limit=args.limit, retry_failed=args.retry_failed,
                         dry_run=args.dry_run)
    if args.dry_run:
        print(f"criteria eval (essai à blanc) : {res['evaluated']} réponse(s) sans modèle à écrire, "
              f"{res['model_listings']} annonce(s) pour le modèle, {res['planned_calls']} appel(s) prévus "
              f"(plafond {customcrit.conf(cfg)['per_run_cap']} par passage)")
        return 0
    print(f"criteria eval : {res['evaluated']} réponse(s) écrite(s), {res['calls']} appel(s) au modèle, "
          f"{res['failed']} échec(s)"
          + (f", {res['purged']} ancienne(s) réponse(s) purgée(s)" if res.get("purged") else ""))
    stopped = res.get("stopped")
    if stopped == llm.DISABLED:
        if res["model_listings"]:
            print(f"criteria eval : {llm.DISABLED} ([enrich] enabled = false) : les critères « lu par le modèle » "
                  "restent non évalués et ne comptent pas dans les notes")
    elif stopped:                                         # cap or usage limit: the rest at the next run, not a failure
        print(f"criteria eval : arrêt ({stopped}), la suite au prochain passage", file=sys.stderr)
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
        calls = math.ceil(left / size) if x["method"] == "model" and x["state"] == "active" else 0
        out.append({"id": x["id"], "label": x["label"], "method": x["method"], "state": x["state"], **k,
                    "calls_left": calls})
    if as_json:
        print(json.dumps({"criteria": out, "per_run_cap": c.get("per_run_cap")}, ensure_ascii=False, indent=2))
        return 0
    if not out:
        print("Aucun critère personnalisé.")
        return 0
    for o in out:
        print(f"{o['id']}  {o['label']} ({customcrit.METHOD_TEXT.get(o['method'], o['method'])}, "
              f"{'actif' if o['state'] == 'active' else 'désactivé'}) : {_rate(o)}"
              + (f", environ {o['calls_left']} appel(s) restant(s)" if o["calls_left"] else ""))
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
        print(f"criteria : {e}", file=sys.stderr)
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
                        raise customcrit.Refused([{"path": "", "message": "rien à modifier"}])
                    out = customcrit.update(conn, args.id, fields, BY, max_active=limit)
                else:                                     # remove
                    out = customcrit.archive(conn, args.id, BY)
            finally:
                conn.close()
    except (customcrit.Refused, householdcli.Refused) as e:
        for err in e.errors:
            print(f"refusé : {err['path'] or '(racine)'} : {err['message']}", file=sys.stderr)
        return 1
    except customcrit.Limit as e:
        print(f"refusé : au plus {e.max} critères personnalisés actifs (désactivez-en un d'abord)", file=sys.stderr)
        return 1
    except customcrit.NotFound as e:
        print(f"refusé : critère personnalisé inconnu ou archivé : {e}", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0
