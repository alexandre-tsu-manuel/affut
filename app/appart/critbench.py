"""`python -m appart criteria bench <slug>`: a criterion written on the server tried on N listings of the database
without writing anything in the served tables (docs/ARCHITECTURE-K.md §12.2.6).

    critbench.bench(cfg, slug, sample=20, listing_ids=(), calls=0) -> dict
    critbench.render(report) -> str          # the readable table
    critbench.render_md(report) -> str       # the same table in Markdown (criteria-wishlist.md)

The sample: half among the most recent listings inside the household's cuts, half drawn at random with a fixed seed
(or the listings given). Answers come from the cache (analyzer_answers); a model is called only when `calls` allows
it (its answers then go to the cache, never to criteria_evals). A badly typed result or a module exception is a
`failed` row; the bench goes on.
"""
from __future__ import annotations

import random
from collections import Counter
from types import MappingProxyType

from . import analyzers as an, critapi

SEED = 20261126
UNKNOWN_SHARE = 0.6


def _sample(conn, cfg, sample: int, listing_ids) -> list[dict]:
    from . import critrun, customcrit as cc
    if listing_ids:
        return cc.load_listings(conn, ids=list(listing_ids))
    every = cc.load_listings(conn)                                  # active, most recent first
    inside = critrun.cut_ids(conn, cfg)
    first = [l for l in every if l["id"] in inside][:max(0, sample - sample // 2)]
    taken = {l["id"] for l in first}
    rest = [l for l in every if l["id"] not in taken]
    drawn = random.Random(SEED).sample(rest, min(len(rest), sample - len(first)))
    return first + drawn


def _shown(answer: str, res) -> str:
    if res is None or res.value is None:
        return "unknown"
    if answer == "tri":
        return "yes" if res.value else "no"
    if answer == "scale":
        return f"{float(res.value):.2f}"
    if answer == "number":
        return f"{float(res.value):g}"
    return str(res.value)


def bench(cfg, slug: str, sample: int = 20, listing_ids=(), calls: int = 0) -> dict:
    """{"id", "version", "answer", "listings", "calls", "missing", "calls_needed", "rows": [{id, key, title, value,
    confidence, evidence, status, error, answers: [{id, analyzer, known, value, reason, evidence}]}],
    "distribution", "unknown_share", "warnings"}. Raises ValueError for an unknown or invalid folder. Never writes
    criteria_evals."""
    from . import critlocal, critrun, customcrit as cc, llm
    from .db import connect
    f = next((x for x in critlocal.folders(cfg) if x["slug"] == slug), None)
    if f is None:
        raise ValueError(f"no criterion folder {slug!r} in {critlocal.criteria_dir(cfg)}")
    if f["errors"]:
        raise ValueError(f"{f['id']} is invalid: {f['errors'][0]['path']}: {f['errors'][0]['message']}")
    module = critlocal.load_module(f, allow_code=True) if f["module_path"] else None
    d = f["def"]
    answer = d.get("answer") or "tri"
    asks = [dict(a, answer=a.get("answer") or answer, fp=an.ask_fp(a, answer)) for a in d.get("ask") or []]
    c = cc.conf(cfg)
    conn = connect(cfg.db_path)
    try:
        ls = _sample(conn, cfg, sample, listing_ids)
        ctx = cc.Ctx(conn, cfg)
        cache = an.stored(conn, [a["fp"] for a in asks])
        inside = critrun.cut_ids(conn, cfg)
        got: dict = {}
        missing: list = []
        for l in ls:
            for a in asks:
                if a["analyzer"] in an.PLAIN_ANALYZERS:
                    got[(l["id"], a["fp"])] = an.plain(a, l, ctx)
                    continue
                r = cache.get((l["id"], a["fp"]))
                if r is not None and r["input_hash"] == (l.get("_enrich_hash") or "") and r["status"] == "ok":
                    got[(l["id"], a["fp"])] = r
                elif l.get("_sheet") is not None and (a["analyzer"] == "text" or l["id"] in inside):
                    missing.append((l, a))
        made = 0
        if calls > 0 and missing and llm.enabled(cfg):
            made = _ask(cfg, conn, c, missing, got, calls)
            missing = [(l, a) for l, a in missing if (l["id"], a["fp"]) not in got]
        rows = []
        for l in ls:
            ans = {a["id"]: an.as_answer(got.get((l["id"], a["fp"])), a["answer"]) for a in asks}
            row = {"id": l["id"], "key": f"{l['source']}:{l['source_id']}", "title": _title(l), "value": "unknown",
                   "confidence": None, "evidence": "", "status": "ok", "error": None,
                   "answers": [{"id": a["id"], "analyzer": a["analyzer"], "known": ans[a["id"]].known,
                                "value": ans[a["id"]].value, "reason": ans[a["id"]].reason,
                                "evidence": ans[a["id"]].evidence} for a in asks]}
            try:
                if module is None:
                    x = ans[asks[0]["id"]] if asks else None
                    res = critapi.Result(x.value, x.confidence, x.evidence) if x is not None and x.known else None
                else:
                    view = critrun.to_listing(l, an.gallery(cfg, conn, l))
                    res = module.evaluate(view, MappingProxyType(ans), critapi.frozen(d.get("params") or {}))
                    if critrun.check_result(answer, d.get("values") or {}, res)["status"] != "ok":
                        row.update(status="failed", error="bad_result: " + repr(res)[:120])
                        rows.append(row)
                        continue
                row.update(value=_shown(answer, res), confidence=None if res is None else res.confidence,
                           evidence="" if res is None else res.evidence)
            except Exception as e:  # noqa: BLE001 - the installer's code: a failed row, the bench goes on
                row.update(status="failed", error=f"{type(e).__name__}: {str(e)[:200]}")
            rows.append(row)
    finally:
        conn.close()
    return _summary(f, answer, rows, made, missing, c)


def _title(l: dict) -> str:
    bits = []
    if l.get("rooms"):
        bits.append(f"T{l['rooms']}")
    if l.get("surface"):
        bits.append(f"{l['surface']:g} m²")
    if l.get("city"):
        bits.append(str(l["city"]))
    return " ".join(bits)[:40] or (l.get("title") or "")[:40]


def _summary(f, answer, rows, made, missing, c) -> dict:
    ok = [r for r in rows if r["status"] == "ok"]
    dist = Counter(r["value"] if answer in ("tri", "enum") or r["value"] == "unknown" else "known" for r in ok)
    failed = [r for r in rows if r["status"] == "failed"]
    unknown_share = (dist.get("unknown", 0) / len(ok)) if ok else 0.0
    warnings = []
    if ok and unknown_share > UNKNOWN_SHARE:
        warnings.append(f"{round(unknown_share * 100)} % unknown (more than {round(UNKNOWN_SHARE * 100)} %)")
    known = [r["value"] for r in ok if r["value"] != "unknown"]
    if len(known) >= 2 and len(set(known)) == 1:
        warnings.append(f"one single value everywhere ({known[0]})")
    if any(r["value"] != "unknown" and not r["evidence"] for r in ok):
        warnings.append("empty evidence on a known result")
    if failed:
        warnings.append(f"{len(failed)} result(s) refused or failed")
    size = max(1, int(c.get("batch_size", 5)))
    n_text = len({l["id"] for l, a in missing if a["analyzer"] == "text"})
    n_photo = len({(l["id"], a.get("select") or a["analyzer"]) for l, a in missing if a["analyzer"] != "text"})
    return {"id": f["id"], "version": f["version"], "answer": answer, "listings": len(rows), "calls": made,
            "missing": len(missing), "calls_needed": -(-n_text // size) + n_photo, "rows": rows,
            "distribution": dict(dist), "unknown_share": round(unknown_share, 3), "warnings": warnings}


def _ask(cfg, conn, c, missing, got, budget: int) -> int:
    """The calls `bench --calls N` allows: text batches, then one photos call per listing; the answers go to the
    cache (analyzer_answers) and to `got`; the calls count in analyzer_calls."""
    from . import critrun, llm
    min_conf = float(c.get("min_confidence", 0.4))
    max_chars = int(c.get("max_description_chars", 6000))
    size = max(1, int(c.get("batch_size", 5)))
    out = {"failed": 0}
    made = 0
    text: dict = {}
    photo: dict = {}
    for l, a in missing:
        if a["analyzer"] == "text":
            text.setdefault(l["id"], (l, []))[1].append(a)
        else:
            key = (l["id"], a.get("select") or ("plan" if a["analyzer"] == "plan" else "photos"))
            photo.setdefault(key, (l, []))[1].append(a)
    ids = list(text)
    try:
        for i in range(0, len(ids), size):
            if made >= budget:
                return made
            items = []
            for j, lid in enumerate(ids[i:i + size], 1):
                l, todo = text[lid]
                items.append({"ref": f"L{j}", "listing_id": lid, "doc": an.listing_data(l, f"L{j}", max_chars),
                              "crits": [dict(a) for a in todo], "hash": l.get("_enrich_hash") or "", "asks": todo})
            res, error, model = an.ask_text(cfg, items, min_conf)
            made += 1
            critrun.count_call(conn, "text")
            critrun._keep(conn, out, got, items, res, error, model, "text")
        for (lid, select), (l, todo) in photo.items():
            if made >= budget:
                return made
            n_max = min(int(c.get("max_photos", 4)), max(int(a.get("max_photos") or 4) for a in todo))
            files = an.pick_photos(cfg, conn, l, select, n_max)
            if not files:
                continue
            crits = [dict(a) for a in todo]
            res, error, model = an.ask_photos(cfg, l, crits, files, select, min_conf)
            made += 1
            critrun.count_call(conn, "plan" if select == "plan" else "photos")
            item = {"listing_id": lid, "hash": l.get("_enrich_hash") or "", "crits": crits, "asks": todo}
            critrun._keep(conn, out, got, [item], res, error, model, todo[0]["analyzer"])
    except llm.LLMStop:
        pass
    return made


# ------------------------------------------------------------------------------------------------ output
def _answer_line(a: dict) -> str:
    if a["known"]:
        return f"{a['id']}: {a['value']!r}" + (f" ({a['evidence'][:60]})" if a["evidence"] else "")
    why = {"not_yet": "not asked yet", "no_text": "no text", "no_photo": "no photo", "no_plan": "no plan",
           "model_off": "model disabled", "failed": "failed"}.get(a["reason"], "unknown")
    return f"{a['id']}: unknown ({why})"


def render(rep: dict) -> str:
    head = f"{rep['id']} · {rep['listings']} listings · {rep['calls']} call(s)"
    if rep["missing"]:
        head += f" ({rep['missing']} model answers missing: --calls {rep['calls_needed']} to ask them)"
    lines = [head]
    for r in rep["rows"]:
        conf = "" if r["confidence"] is None else f"conf. {r['confidence']:.2f}"
        value = "FAILED" if r["status"] == "failed" else r["value"]
        ev = f"\"{r['evidence']}\"" if r["evidence"] else (r["error"] or "")
        lines.append(f"  #{r['id']:<5} {r['title']:<28} {value:<8} {conf:<10} {ev}")
        for a in r["answers"]:
            if not a["known"] or a["analyzer"] in an.MODEL_ANALYZERS:
                lines.append(f"         {_answer_line(a)}")
    n = sum(rep["distribution"].values()) or 1
    dist = " · ".join(f"{k} {v}" for k, v in sorted(rep["distribution"].items()))
    unk = rep["distribution"].get("unknown", 0)
    lines.append(f"Distribution: {dist or 'none'} ({round(100 * unk / n)} % unknown)      Warnings: "
                 + ("; ".join(rep["warnings"]) or "none"))
    return "\n".join(lines)


def _md(s) -> str:
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ")


def render_md(rep: dict) -> str:
    lines = [f"### {rep['id']} ({rep['listings']} listings, {rep['calls']} call(s))", "",
             "| Listing | | Value | Confidence | Evidence | Answers |", "|---|---|---|---|---|---|"]
    for r in rep["rows"]:
        value = "FAILED" if r["status"] == "failed" else r["value"]
        conf = "" if r["confidence"] is None else f"{r['confidence']:.2f}"
        lines.append(f"| #{r['id']} | {_md(r['title'])} | {_md(value)} | {conf} | {_md(r['evidence'] or r['error'])}"
                     f" | {_md('; '.join(_answer_line(a) for a in r['answers']))} |")
    dist = " · ".join(f"{k} {v}" for k, v in sorted(rep["distribution"].items()))
    lines += ["", f"Distribution: {dist or 'none'}. Warnings: {'; '.join(rep['warnings']) or 'none'}.", ""]
    return "\n".join(lines)
