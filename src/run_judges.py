"""Run judge jobs in parallel, saving every response, resumable.

A *jobs file* (JSON lines) lists the calls to make. Each job has at least:
    job_id   unique string, <task>/<pair_id>/<order>/r<k>, e.g. "main/natural/Prob138_.../CodeV-R1/xy/r0"
    prompt   the full prompt text
plus any metadata (pair_id, order, repeat, task, ...) which is copied into the output.
Jobs files are built by src/build_jobs.py.

Output: results/judge_raw/<judge>/<jobs-file-stem>.jsonl, one record per job, with the
job metadata (prompt removed to keep the files small), the judge's full reply, the parsed
answer and token usage. Jobs whose record already exists without an error are skipped, so
re-running the same command retries only failures and missing jobs.

Usage:
    python -m src.run_judges --jobs data/derived/jobs/main__natural.jsonl --judges haiku-5.5 opus-5.5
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


TRUNCATED = ("max_tokens", "MAX_TOKENS", "incomplete:max_output_tokens")


def is_truncated(r: dict) -> bool:
    """True if the reply was cut off by the output-token ceiling before an answer."""
    return r.get("answer") is None and any(t in str(r.get("stop_reason")) for t in TRUNCATED)


def _finished_ids(path: Path, retry_truncated: bool = False) -> set[str]:
    """Job ids with a saved record and no error (and, optionally, not truncated).

    A job can have several records because retries are appended. src/load_judgments.py keeps
    the first record with a valid answer, else the latest error-free record.
    """
    if not path.exists():
        return set()
    return {r["job_id"] for r in read_jsonl(path)
            if not r.get("error") and not (retry_truncated and is_truncated(r))}


def run(jobs_path: Path, judge: str, limit: int | None = None, retry_truncated: bool = False) -> Path:
    """Run every unfinished job in `jobs_path` on one judge; return the output path."""
    cfg = load_judges()[judge]
    out = RAW_DIR / judge / f"{jobs_path.stem}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    done = _finished_ids(out, retry_truncated)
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
    ap.add_argument("--retry-truncated", action="store_true",
                    help="also re-run jobs whose reply hit the output-token ceiling")
    args = ap.parse_args()
    for judge in args.judges:
        run(args.jobs, judge, args.limit, args.retry_truncated)


if __name__ == "__main__":
    main()
