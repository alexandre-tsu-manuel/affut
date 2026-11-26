"""Precision / recall of features/cropmatch.py on the pairs of tools/cropmatch_labels.json (photos named by listing id
and address; the files are those this server holds: nothing is downloaded).

    uv run python tools/eval_cropmatch.py [-v]
"""
import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from appart.config import load_config          # noqa: E402
from appart.features import cropmatch, gallery  # noqa: E402


def main() -> int:
    cfg = load_config()
    conn = sqlite3.connect(f"file:{cfg.db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    listings = {r["id"]: dict(r) for r in conn.execute("SELECT id, source, source_id, photos, detail_fetched_at FROM listings")}
    labels = json.loads((Path(__file__).parent / "cropmatch_labels.json").read_text())
    counts = {"tp": 0, "fn": 0, "fp": 0, "tn": 0, "missing": 0}
    spent, n = 0.0, 0
    for name, want in (("same", True), ("different", False), ("unsure", None)):
        for e in labels[name]:
            files = [gallery.local_file(cfg, listings[i], u) if i in listings else None for i, u in (e["a"], e["b"])]
            if None in files:
                counts["missing"] += 1
                continue
            t = time.perf_counter()
            v = cropmatch.compare(cropmatch.features(files[0]), cropmatch.features(files[1]))
            spent += time.perf_counter() - t
            n += 1
            if want is not None:
                counts[("tp" if v["same"] else "fn") if want else ("fp" if v["same"] else "tn")] += 1
            if "-v" in sys.argv or (want is not None and v["same"] != want) or want is None:
                print(name.ljust(9), "->", "same" if v["same"] else "different", {k: v[k] for k in ("inliers", "cover", "dh", "dv", "ncc", "cells", "c10", "why")},
                      e.get("note", ""), e["a"][0], e["b"][0])
    tp, fn, fp, tn = (counts[k] for k in ("tp", "fn", "fp", "tn"))
    print(f"same: {tp + fn} pairs, different: {fp + tn} pairs, files missing: {counts['missing']}")
    print(f"precision {tp / max(1, tp + fp):.3f} ({fp} false merges), recall {tp / max(1, tp + fn):.3f} ({fn} missed); "
          f"{1000 * spent / max(1, n):.0f} ms a pair with its two feature extractions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
