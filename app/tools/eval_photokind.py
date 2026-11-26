"""Precision / recall of features/photokind.py on the photos of tools/photokind_labels.json (named by listing id and
address; the files are those this server holds).

    uv run python tools/eval_photokind.py            the image statistics alone, then with the model's STORED answers (no call)
    uv run python tools/eval_photokind.py --ask      ... then the model's opinion on what they cannot name (one CLI call each)
"""
import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from appart.config import load_config          # noqa: E402
from appart.features import gallery, photokind  # noqa: E402


def score(name: str, got: dict, want: dict) -> None:
    tp = sum(1 for k, w in want.items() if w == "plan" and got.get(k) == "plan")
    fp = sum(1 for k, w in want.items() if w != "plan" and got.get(k) == "plan")
    fn = sum(1 for k, w in want.items() if w == "plan" and got.get(k) != "plan")
    left = sum(1 for k in want if got.get(k) is None)
    print(f"{name}: plans found {tp} of {tp + fn}, wrong plans {fp} -> precision {tp / max(1, tp + fp):.3f}, recall {tp / max(1, tp + fn):.3f}; "
          f"not named: {left} of {len(want)}")
    for k, w in want.items():
        if got.get(k) is not None and got[k] != w and "plan" in (w, got[k]):
            print("   ", w, "->", got[k], k)


def main() -> int:
    cfg = load_config()
    conn = sqlite3.connect(f"file:{cfg.db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    listings = {r["id"]: dict(r) for r in conn.execute("SELECT id, source, source_id, photos, detail_fetched_at FROM listings")}
    labels = json.loads((Path(__file__).parent / "photokind_labels.json").read_text())["labels"]
    want, files = {}, {}
    for kind, items in labels.items():
        for lid, url in items:
            f = gallery.local_file(cfg, listings[lid], url) if lid in listings else None
            if f is not None:
                want[(lid, url)], files[(lid, url)] = kind, f
    print({k: sum(1 for w in want.values() if w == k) for k in labels}, "files missing:", sum(len(v) for v in labels.values()) - len(want))
    rule = {k: photokind.by_rule(photokind.measures(f)) for k, f in files.items()}
    score("statistics alone", rule, want)
    if "--ask" not in sys.argv:                 # the uncertain band: the answers the model already gave about these files (no call)
        rows = gallery.load_rows(conn, sorted({lid for lid, _ in want})) or {}
        stored = {r["pid"]: (r["kind"], bool(r["sure"])) for r in conn.execute(
            "SELECT pid, kind, sure FROM photo_kind_ai WHERE version = ?", (photokind.VERSION,))}
        both, band, unanswered = {}, 0, 0
        for k, v in rule.items():
            if v is not None:
                both[k] = v
                continue
            band += 1
            row = rows.get(k[0], {}).get(k[1])
            a = stored.get(gallery.photo_id(row)) if row and row.get("h") is not None else None
            unanswered += a is None
            both[k] = None if a is None else (a[0] if a[0] != "plan" or a[1] else "photo")
        score(f"statistics + the stored answers of the model (uncertain band: {band} pictures, {unanswered} without an answer)", both, want)
    if "--ask" in sys.argv:
        todo = [k for k, v in rule.items() if v is None]
        with ThreadPoolExecutor(4) as pool:
            answers = dict(zip(todo, pool.map(lambda k: photokind.ask(cfg, files[k]), todo)))
        both = {k: (v if v is not None else ((answers.get(k) or {}).get("kind") if (answers.get(k) or {}).get("sure") or (answers.get(k) or {}).get("kind") != "plan" else None))
                for k, v in rule.items()}
        score(f"statistics + the model ({len(todo)} calls)", both, want)
        wrong = [(want[k], both[k], k) for k in want if both.get(k) is not None and both[k] != want[k]]
        print("other disagreements (not about plans):", len([w for w in wrong if "plan" not in w[:2]]))
        for w in wrong:
            if "plan" not in w[:2]:
                print("   ", w[0], "->", w[1], w[2])
    return 0


if __name__ == "__main__":
    sys.exit(main())
