"""
Merge several run_*.jsonl files into one de-duplicated trial set.

Multi-seed and incremental runs (v3) produce one JSONL per launch. This tool
concatenates them, keys each trial on
    (model_id, item_id, paraphrase_idx, seed, recall_mode)
and keeps one row per key: an error-free row beats an errored one, and among
equals the LATEST timestamp wins (a re-run supersedes the original).

Usage:
    python merge_runs.py run_a.jsonl run_b.jsonl ... --out run_merged.jsonl
    python merge_runs.py 'run_2026060*_dev_groq_dev.jsonl' --out run_merged.jsonl   # globs ok

Prints the per-model x seed coverage table so gaps are visible before judging.
"""

from __future__ import annotations

import argparse
import glob
import json
from collections import defaultdict
from pathlib import Path


def key(r: dict) -> tuple:
    return (r["model_id"], r["item_id"], int(r.get("paraphrase_idx") or 0), int(r.get("seed", 0)),
            r.get("recall_mode", "fresh"))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--keep-errors", action="store_true", help="keep errored rows that have no clean duplicate")
    args = ap.parse_args()

    paths: list[str] = []
    for pat in args.inputs:
        hits = sorted(glob.glob(pat))
        paths.extend(hits or [pat])

    best: dict[tuple, dict] = {}
    n_in = 0
    for p in paths:
        for line in Path(p).read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            n_in += 1
            k = key(r)
            cur = best.get(k)
            if cur is None:
                best[k] = r
                continue
            cur_ok, new_ok = cur.get("error") is None, r.get("error") is None
            if (new_ok and not cur_ok) or (new_ok == cur_ok and r.get("timestamp", "") >= cur.get("timestamp", "")):
                best[k] = r

    rows = list(best.values())
    if not args.keep_errors:
        rows = [r for r in rows if r.get("error") is None]
    rows.sort(key=lambda r: (r["model_id"], r["item_id"], int(r.get("seed", 0)), int(r.get("paraphrase_idx") or 0)))
    with open(args.out, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    print(f"read {n_in} rows from {len(paths)} files -> {len(best)} unique keys -> wrote {len(rows)} rows to {args.out}")
    cov: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for r in rows:
        cov[r["model_id"]][int(r.get("seed", 0))] += 1
    seeds = sorted({s for d in cov.values() for s in d})
    print(f"\n  {'model':<24}" + "".join(f"seed{s:>2}" for s in seeds) + "   total")
    for m in sorted(cov):
        print(f"  {m:<24}" + "".join(f"{cov[m].get(s, 0):>6}" for s in seeds) + f"{sum(cov[m].values()):>8}")
    modes = defaultdict(int)
    for r in rows:
        modes[r.get("recall_mode", "fresh")] += 1
    print(f"\n  recall_mode counts: {dict(modes)}")


if __name__ == "__main__":
    main()
