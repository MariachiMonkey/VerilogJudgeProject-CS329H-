"""Stage 6a: turn raw judge records into one clean table (no statistics here).

For every (judge, job) in the jobs files, keep exactly one outcome:
  * the FIRST record with a parsed answer           -> status "valid"
  * else the latest record without an API error      -> status "invalid" (no <answer> tag,
                                                        e.g. truncated at the token ceiling)
  * else                                             -> status "missing" (never succeeded)
Retries are appended to the raw files, which is why a job can have several records. The
FIRST valid answer is kept: a truncated reply is never valid, so its retry is kept; and if a
job was accidentally answered twice (337 Gemini 4 Neon jobs in the ResBench best-of-5 file,
when two runner processes overlapped after a restart on 12/1), the original answer is kept, as if the
duplicate never happened.

Each row also gets the pair's features (cells, comment-free lengths, edit, proof status)
from results/pairs/*.csv, and `picked`: which design the judge chose, "x" or "y".
Order "xy" means x was shown first (as A), so answer A -> x; order "yx" flips it.

Output: results/judgments.csv
Usage:  python -m src.load_judgments
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .common import DERIVED_DIR, RESULTS_DIR, read_jsonl
from .judges import load_judges

JOBS_DIR = DERIVED_DIR / "jobs"
RAW_DIR = RESULTS_DIR / "judge_raw"
PAIRS_DIR = RESULTS_DIR / "pairs"
OUT_CSV = RESULTS_DIR / "judgments.csv"

FIELDS = ["judge", "model_id", "effort", "task", "pair_type", "pair_id", "problem", "gen_model",
          "order", "repeat", "status", "answer", "picked", "picked_first",
          "x_cells", "y_cells", "x_length", "y_length", "edit", "bundle_edits", "proof", "equiv",
          "set_id", "x_id", "y_id", "stop_reason", "input_tokens", "output_tokens", "n_records"]


def pair_features() -> dict[str, dict]:
    """pair_id -> feature row, from every results/pairs/<type>.csv (no code in these files)."""
    feats = {}
    for f in sorted(PAIRS_DIR.glob("*.csv")):
        if f.stem.endswith("audit"):
            continue
        with open(f) as fh:
            for r in csv.DictReader(fh):
                feats[r["pair_id"]] = r
    return feats


def pick_outcome(records: list[dict]) -> tuple[str, dict | None]:
    """Apply the keep-one rule above to all records of one job (in file order)."""
    valid = [r for r in records if not r.get("error") and r.get("answer") in ("A", "B")]
    if valid:
        return "valid", valid[0]
    answered = [r for r in records if not r.get("error")]
    if answered:
        return "invalid", answered[-1]
    return "missing", None


def build() -> list[dict]:
    """One row per (judge, job) over every jobs file, using the keep-one rule above."""
    feats = pair_features()
    judges = load_judges()
    rows = []
    for jobs_file in sorted(JOBS_DIR.glob("*.jsonl")):
        if "dryrun" in jobs_file.stem:
            continue
        jobs = list(read_jsonl(jobs_file))
        for judge, cfg in judges.items():
            raw = RAW_DIR / judge / jobs_file.name
            if not raw.exists():
                continue                      # judge never ran this jobs file (e.g. effort test)
            by_job: dict[str, list[dict]] = {}
            for r in read_jsonl(raw):
                by_job.setdefault(r["job_id"], []).append(r)
            for job in jobs:
                status, rec = pick_outcome(by_job.get(job["job_id"], []))
                ans = rec.get("answer") if (rec and status == "valid") else None
                picked = None if ans is None else ("x" if (ans == "A") == (job["order"] == "xy") else "y")
                f = feats.get(job["pair_id"], {})
                rows.append({
                    "judge": judge, "model_id": cfg["model"], "effort": cfg["effort"],
                    "task": job["task"], "pair_type": job["pair_type"], "pair_id": job["pair_id"],
                    "problem": job["problem"], "gen_model": job.get("model", ""),
                    "order": job["order"], "repeat": job["repeat"], "status": status,
                    "answer": ans, "picked": picked,
                    "picked_first": None if ans is None else int(ans == "A"),
                    "x_cells": f.get("x_cells"), "y_cells": f.get("y_cells"),
                    "x_length": f.get("x_length"), "y_length": f.get("y_length"),
                    "edit": f.get("edit", ""), "bundle_edits": f.get("bundle_edits", ""),
                    "proof": f.get("proof", ""), "equiv": f.get("equiv", ""), "set_id": f.get("set_id", ""),
                    "x_id": job.get("x_id"), "y_id": job.get("y_id"),
                    "stop_reason": rec.get("stop_reason") if rec else None,
                    "input_tokens": rec.get("input_tokens") if rec else None,
                    "output_tokens": rec.get("output_tokens") if rec else None,
                    "n_records": len(by_job.get(job["job_id"], [])),
                })
    return rows


def main() -> None:
    rows = build()
    with open(OUT_CSV, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    from collections import Counter
    c = Counter((r["judge"], r["status"]) for r in rows)
    print(f"{len(rows)} rows -> {OUT_CSV}")
    for judge in sorted({r["judge"] for r in rows}):
        print(f"  {judge:19s} valid {c[(judge, 'valid')]:5d}  invalid {c[(judge, 'invalid')]:3d}  missing {c[(judge, 'missing')]:3d}")


if __name__ == "__main__":
    main()
