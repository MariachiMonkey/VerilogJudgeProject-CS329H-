"""Run judge jobs in parallel, saving every response, resumable.

A *jobs file* (JSON lines) lists the calls to make. Each job has at least:
    job_id   unique string, e.g. "natural/Prob138/AB/r0"
    prompt   the full prompt text
plus any metadata (pair_id, order, repeat, task, ...) which is copied into the output.
Jobs files are built by the pair-construction stage (not yet written).

Output: results/judge_raw/<judge>/<jobs-file-stem>.jsonl, one record per job, with the
job metadata (prompt removed to keep the files small), the judge's full reply, the parsed
answer and token usage. Jobs whose record already exists without an error are skipped, so
re-running the same command retries only failures and missing jobs.

Usage:
    python -m src.run_judges --jobs data/derived/jobs/natural.jsonl --judges haiku-5.5 opus-5.5
    python -m src.run_judges --jobs ... --judges haiku-5.5 --limit 10      # dry run
"""
from __future__ import annotations

import argparse
import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from tqdm import tqdm

from .common import RESULTS_DIR, read_jsonl
from .judges import ask, load_judges

RAW_DIR = RESULTS_DIR / "judge_raw"


def _finished_ids(path: Path) -> set[str]:
    """Job ids with a saved record and no error."""
    if not path.exists():
        return set()
    return {r["job_id"] for r in read_jsonl(path) if not r.get("error")}


def run(jobs_path: Path, judge: str, limit: int | None = None) -> Path:
    """Run every unfinished job in `jobs_path` on one judge; return the output path."""
    cfg = load_judges()[judge]
    out = RAW_DIR / judge / f"{jobs_path.stem}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    done = _finished_ids(out)
    todo = [j for j in read_jsonl(jobs_path) if j["job_id"] not in done]
    if limit:
        todo = todo[:limit]
    print(f"[{judge}] {len(done)} done, {len(todo)} to run (concurrency {cfg['concurrency']})")

    lock = threading.Lock()
    n_err = 0
    with open(out, "a") as f, ThreadPoolExecutor(cfg["concurrency"]) as pool:
        futures = {pool.submit(ask, judge, j["prompt"]): j for j in todo}
        for fut in tqdm(as_completed(futures), total=len(futures), desc=judge, unit="call"):
            job = futures[fut]
            rec = {k: v for k, v in job.items() if k != "prompt"}
            rec.update(judge=judge, model=cfg["model"], effort=cfg["effort"], **fut.result())
            n_err += rec["error"] is not None
            with lock:
                f.write(json.dumps(rec) + "\n")
                f.flush()
    if n_err:
        print(f"[{judge}] {n_err} errors: re-run the same command to retry them")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jobs", type=Path, required=True)
    ap.add_argument("--judges", nargs="+", required=True, choices=sorted(load_judges()))
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()
    for judge in args.judges:
        run(args.jobs, judge, args.limit)


if __name__ == "__main__":
    main()
