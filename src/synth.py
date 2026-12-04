"""Stage 3: hardware measurements for every design that passed our testbench run.

For each passing sample, one Yosys run gives:
  * latch count: after `proc`, the number of $dlatch/$adlatch/$dlatchsr cells. A latch in a
    design that passes usually means an incomplete combinational assignment (bad practice).
  * cell count: after a generic synthesis
        synth [-nofsm] -flatten -top TopModule; abc -g AND,OR,XOR,MUX; opt_clean; stat
    Every cell counts 1 (gates, inverters, muxes and flip-flops alike). The -nofsm count
    (results/hw_results_nofsm.csv) is the area in Eq. 1 (c = log2 cells), because default
    synth re-encodes state machines (e.g. to one-hot), which changes 5% of designs for
    reasons not visible in the code. It is a technology-independent proxy, not standard-cell area.
We also store the per-type breakdown and the flip-flop count so area can be split later.

Text features (comment-free length, has_comments, dedupe key) come from src.normalize.

Output: results/hw_results.csv, or results/hw_results_nofsm.csv with --nofsm; one row per passing sample:
    sample_id, model, problem, synth_status, latches, cells, ffs, cell_types,
    length, has_comments, dedupe_key
synth_status: ok, yosys_error, timeout. Resumable like the simulator.

Usage: python -m src.synth [--nofsm] [--workers N] [--limit N]
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from tqdm import tqdm

from .common import DERIVED_DIR, RESULTS_DIR, WORK_DIR, default_workers, read_jsonl, run_tool, tool
from .normalize import code_length, dedupe_key, has_comments

SIM_CSV = RESULTS_DIR / "sim_results.csv"
OUT_CSV = RESULTS_DIR / "hw_results.csv"
OUT_CSV_NOFSM = RESULTS_DIR / "hw_results_nofsm.csv"
FIELDS = ["sample_id", "model", "problem", "synth_status", "latches", "cells", "ffs",
          "cell_types", "length", "has_comments", "dedupe_key"]
TIMEOUT_S = 120

def yosys_script(nofsm: bool = False) -> str:
    """Yosys commands for one design. nofsm=True disables FSM extraction/re-encoding, so the
    state encoding written in the code is kept (default synth may re-encode an FSM, e.g. to
    one-hot, which changes flip-flop count for reasons not visible in the code)."""
    return (
        "read_verilog -sv gen.sv; hierarchy -top TopModule; proc; "
        "tee -q -o latches.txt select -count t:$dlatch t:$adlatch t:$dlatchsr; "
        f"synth{' -nofsm' if nofsm else ''} -flatten -top TopModule; abc -g AND,OR,XOR,MUX; opt_clean; "
        "tee -q -o stat.txt stat"
    )


_CELLS_RE = re.compile(r"^\s*(\d+)\s+cells\s*$", re.M)
_TYPE_RE = re.compile(r"^\s*(\d+)\s+(\$\S+)\s*$", re.M)
_LATCH_RE = re.compile(r"(\d+)\s+objects")


def measure(code: str, timeout_s: int = TIMEOUT_S, nofsm: bool = False) -> dict:
    """Run Yosys on one design; return latch count, cell count, flip-flops and cell types."""
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK_DIR) as tmp:
        tmp = Path(tmp)
        (tmp / "gen.sv").write_text(code)
        try:
            r = run_tool([tool("yosys"), "-q", "-p", yosys_script(nofsm)], cwd=tmp, timeout_s=timeout_s)
        except subprocess.TimeoutExpired:
            return {"synth_status": "timeout"}
        stat_path, latch_path = tmp / "stat.txt", tmp / "latches.txt"
        if r.returncode != 0 or not stat_path.exists() or not latch_path.exists():
            return {"synth_status": "yosys_error"}
        stat = stat_path.read_text()
        latches = _LATCH_RE.search(latch_path.read_text())
        if latches is None or "=== TopModule ===" not in stat:
            return {"synth_status": "yosys_error"}
        # Yosys omits the "N cells" line entirely when a design is pure wiring
        # (e.g. `assign out = in;`), so a missing line means 0 cells, not an error.
        cells = _CELLS_RE.search(stat)
        n_cells = int(cells.group(1)) if cells else 0
        types = {name: int(n) for n, name in _TYPE_RE.findall(stat)}
        ffs = sum(n for name, n in types.items() if "DFF" in name.upper())
        return {"synth_status": "ok", "latches": int(latches.group(1)), "cells": n_cells,
                "ffs": ffs, "cell_types": json.dumps(types, sort_keys=True)}


def _passing_ids() -> set[str]:
    """Sample ids that passed the testbench run (results/sim_results.csv)."""
    with open(SIM_CSV) as f:
        return {r["sample_id"] for r in csv.DictReader(f) if r["status"] == "pass"}


def _done_ids(out_csv: Path) -> set[str]:
    if not out_csv.exists():
        return set()
    with open(out_csv) as f:
        return {r["sample_id"] for r in csv.DictReader(f)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workers", type=int, default=default_workers())
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--nofsm", action="store_true",
                    help="disable FSM re-encoding; writes results/hw_results_nofsm.csv")
    ap.add_argument("--out", type=Path, default=None, help="output CSV (the smoke test writes to results/work/)")
    args = ap.parse_args()
    out_csv = args.out or (OUT_CSV_NOFSM if args.nofsm else OUT_CSV)

    if not SIM_CSV.exists():
        raise SystemExit(f"{SIM_CSV} missing: run `python -m src.simulate` first.")
    passing, done = _passing_ids(), _done_ids(out_csv)
    todo = [s for s in read_jsonl(DERIVED_DIR / "samples.jsonl")
            if s["sample_id"] in passing and s["sample_id"] not in done]
    if args.limit:
        todo = todo[: args.limit]
    print(f"{len(passing)} passing samples, {len(done)} done, {len(todo)} to run")

    new_file = not out_csv.exists()
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with open(out_csv, "a", newline="") as f, ThreadPoolExecutor(args.workers) as pool:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        futures = {pool.submit(measure, s["code"], TIMEOUT_S, args.nofsm): s for s in todo}
        for fut in tqdm(as_completed(futures), total=len(futures), unit="design"):
            s = futures[fut]
            w.writerow({"sample_id": s["sample_id"], "model": s["model"], "problem": s["problem"],
                        **fut.result(), "length": code_length(s["code"]),
                        "has_comments": has_comments(s["code"]), "dedupe_key": dedupe_key(s["code"])})
            f.flush()


if __name__ == "__main__":
    main()
