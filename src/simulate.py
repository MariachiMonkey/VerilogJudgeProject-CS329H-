"""Stage 2: re-run every sample against its VerilogEval testbench with Icarus Verilog.

We do not trust EAHC's pass labels blindly: this stage reproduces them with our own tool
version, and later stages use OUR label. The agreement rate is reported as a sanity check.

Command per sample (Icarus 14 devel needs -gno-strict-declaration to compile the
VerilogEval testbenches unchanged):
    iverilog -gno-strict-declaration -Wno-timescale -g2012 -s tb -o sim.vvp gen.sv test.sv ref.sv
    vvp sim.vvp            (30 s timeout)
The testbench prints "Total mismatched samples is X out of Y samples"; X == 0 means pass.

Output: results/sim_results.csv with columns
    sample_id, status, mismatches, total, eahc_pass
status is one of: pass, fail, compile_error, timeout, no_result.
The run is resumable: samples already in the CSV are skipped.

Usage: python -m src.simulate [--workers N] [--limit N]
"""
from __future__ import annotations

import argparse
import csv
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from tqdm import tqdm

from .common import DERIVED_DIR, RESULTS_DIR, WORK_DIR, default_workers, problem_files, read_jsonl, run_tool, tool

OUT_CSV = RESULTS_DIR / "sim_results.csv"
FIELDS = ["sample_id", "status", "mismatches", "total", "eahc_pass"]
TIMEOUT_S = 30
_RESULT_RE = re.compile(r"Total mismatched samples is\s+(\d+)\s+out of\s+(\d+)\s+samples")


def run_testbench(code: str, problem: str, timeout_s: int = TIMEOUT_S) -> dict:
    """Compile and simulate one design against its problem's testbench.

    Returns a dict with status, mismatches and total (the last two are None unless the
    testbench printed its summary line). Each run gets its own temp directory because the
    testbenches write a wave.vcd file into the working directory.
    """
    files = problem_files(problem)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK_DIR) as tmp:
        tmp = Path(tmp)
        (tmp / "gen.sv").write_text(code)
        compile_cmd = [
            tool("iverilog"), "-gno-strict-declaration", "-Wno-timescale", "-g2012",
            "-s", "tb", "-o", "sim.vvp", "gen.sv", str(files["test"]), str(files["ref"]),
        ]
        try:
            c = run_tool(compile_cmd, cwd=tmp, timeout_s=timeout_s)
        except subprocess.TimeoutExpired:
            return {"status": "timeout", "mismatches": None, "total": None}
        if c.returncode != 0:
            return {"status": "compile_error", "mismatches": None, "total": None}
        try:
            r = run_tool([tool("vvp"), "sim.vvp"], cwd=tmp, timeout_s=timeout_s)
        except subprocess.TimeoutExpired:
            return {"status": "timeout", "mismatches": None, "total": None}
        m = _RESULT_RE.search(r.stdout)
        if m is None:
            return {"status": "no_result", "mismatches": None, "total": None}
        mismatches, total = int(m.group(1)), int(m.group(2))
        return {"status": "pass" if mismatches == 0 else "fail", "mismatches": mismatches, "total": total}


def _done_ids(out_csv: Path) -> set[str]:
    """Sample ids already present in the output CSV (for resuming)."""
    if not out_csv.exists():
        return set()
    with open(out_csv) as f:
        return {row["sample_id"] for row in csv.DictReader(f)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workers", type=int, default=default_workers())
    ap.add_argument("--limit", type=int, default=None, help="only run the first N pending samples (smoke test)")
    ap.add_argument("--out", type=Path, default=OUT_CSV, help="output CSV (the smoke test writes to results/work/)")
    args = ap.parse_args()
    out_csv = args.out

    samples_path = DERIVED_DIR / "samples.jsonl"
    if not samples_path.exists():
        raise SystemExit(f"{samples_path} missing: run `python -m src.load_samples` first.")
    done = _done_ids(out_csv)
    todo = [s for s in read_jsonl(samples_path) if s["sample_id"] not in done]
    if args.limit:
        todo = todo[: args.limit]
    print(f"{len(done)} already done, {len(todo)} to run with {args.workers} workers")

    new_file = not out_csv.exists()
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with open(out_csv, "a", newline="") as f, ThreadPoolExecutor(args.workers) as pool:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        futures = {pool.submit(run_testbench, s["code"], s["problem"]): s for s in todo}
        for fut in tqdm(as_completed(futures), total=len(futures), unit="sim"):
            s = futures[fut]
            res = fut.result()
            w.writerow({"sample_id": s["sample_id"], **res, "eahc_pass": s["eahc_pass"]})
            f.flush()  # keep progress if interrupted


if __name__ == "__main__":
    main()
