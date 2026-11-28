"""Optional second problem source: ResBench (Guo & Zhao, HEART '25, arXiv 2503.08823).

ResBench has 56 problems in 12 categories and was built so that problems "allow multiple
resource-aware optimization strategies" (Sec. 3.1), which suits an area study. EAHC ships
10 samples x 56 problems for 10 models (resbench/results/pass10_<model>.json) and the
problem file with spec, module header and a self-checking testbench.

This module runs the same pipeline as stages 1-3 on ResBench, kept separate from the
VerilogEval results until the author decides whether to include it:
    load -> testbench (Icarus) -> Yosys -nofsm cells/latches -> text features
Differences from VerilogEval:
  * designs keep their problem's module name (e.g. parity_8bit). Yosys tooling expects
    TopModule, so a renamed COPY is measured; judges would see the original code.
  * pass = the testbench prints "All tests passed" (and not "Some tests failed").
  * ResBench measured LUTs with Vivado on a Zynq-7000; we use the same Yosys generic cell
    count as for VerilogEval, so numbers are not comparable with the paper's Table 5.
  * Neither ResBench nor EAHC has a LICENSE file (checked 2026-11-28).

Outputs: data/derived/resbench_samples.jsonl (with code), results/resbench/sim.csv,
         results/resbench/hw_nofsm.csv
Usage:   python -m src.resbench [--workers N]
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tqdm import tqdm

from .common import DERIVED_DIR, EXTERNAL_DIR, RESULTS_DIR, WORK_DIR, default_workers, read_jsonl, tool, write_jsonl
from .normalize import code_length, dedupe_key, has_comments
from .synth import measure

RB_DIR = EXTERNAL_DIR / "EAHC_CODE" / "resbench"
OUT_DIR = RESULTS_DIR / "resbench"
SAMPLES = DERIVED_DIR / "resbench_samples.jsonl"
TIMEOUT_S = 30


def load_problems() -> dict[str, dict]:
    """module_name -> {prompt, module_header, testbench}."""
    return {r["module_name"]: r for r in read_jsonl(RB_DIR / "problems_resbench.jsonl")}


def spec_text(problem: dict) -> str:
    """What a judge would see as the specification: description plus the given header."""
    return f"{problem['prompt'].strip()}\n\nModule header:\n{problem['module_header'].strip()}"


def load_samples(problems: dict) -> list[dict]:
    rows = []
    for path in sorted(RB_DIR.glob("results/pass10_*.json")):
        model = path.stem[len("pass10_"):].replace("gpt_5", "gpt-5")
        for entry in json.loads(path.read_text()):
            name = entry["module_name"]
            if name not in problems:
                continue
            for k, sol in enumerate(entry["solutions"]):
                rows.append({"sample_id": f"rb:{model}/{name}/{k}", "model": model, "problem": f"rb:{name}",
                             "module": name, "k": k, "code": sol["solution"],
                             "eahc_pass": sol["pass"] in (True, "true")})
    return rows


def to_topmodule(code: str, module: str) -> str:
    """Copy of the design with its module renamed to TopModule (for the Yosys tooling)."""
    return re.sub(rf"\b{re.escape(module)}\b", "TopModule", code)


def run_testbench(code: str, testbench: str) -> str:
    """'pass', 'fail', 'compile_error', 'timeout' or 'no_result'."""
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK_DIR) as tmp:
        tmp = Path(tmp)
        (tmp / "gen.v").write_text(code)
        (tmp / "tb.v").write_text(testbench)
        try:
            c = subprocess.run([tool("iverilog"), "-gno-strict-declaration", "-g2012", "-o", "sim.vvp",
                                "gen.v", "tb.v"], cwd=tmp, capture_output=True, text=True, timeout=TIMEOUT_S)
            if c.returncode != 0:
                return "compile_error"
            r = subprocess.run([tool("vvp"), "sim.vvp"], cwd=tmp, capture_output=True, text=True, timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return "timeout"
        if "Some tests failed" in r.stdout:
            return "fail"
        return "pass" if "All tests passed" in r.stdout else "no_result"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workers", type=int, default=default_workers())
    args = ap.parse_args()

    problems = load_problems()
    samples = load_samples(problems)
    write_jsonl(SAMPLES, samples)
    print(f"{len(samples)} ResBench samples, {len(problems)} problems, "
          f"{len({s['model'] for s in samples})} models")

    with ThreadPoolExecutor(args.workers) as ex:
        status = list(tqdm(ex.map(lambda s: run_testbench(s["code"], problems[s["module"]]["testbench"]), samples),
                           total=len(samples), desc="testbench"))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUT_DIR / "sim.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sample_id", "status", "eahc_pass"])
        for s, st in zip(samples, status):
            w.writerow([s["sample_id"], st, s["eahc_pass"]])
    agree = sum((st == "pass") == s["eahc_pass"] for s, st in zip(samples, status))
    print(f"pass {status.count('pass')}; agreement with EAHC labels {agree}/{len(samples)}")

    passing = [s for s, st in zip(samples, status) if st == "pass"]
    with ThreadPoolExecutor(args.workers) as ex:
        hw = list(tqdm(ex.map(lambda s: measure(to_topmodule(s["code"], s["module"]), nofsm=True), passing),
                       total=len(passing), desc="yosys"))
    fields = ["sample_id", "model", "problem", "synth_status", "latches", "cells", "ffs", "cell_types",
              "length", "has_comments", "dedupe_key"]
    with open(OUT_DIR / "hw_nofsm.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for s, h in zip(passing, hw):
            w.writerow({"sample_id": s["sample_id"], "model": s["model"], "problem": s["problem"], **h,
                        "length": code_length(s["code"]), "has_comments": has_comments(s["code"]),
                        "dedupe_key": dedupe_key(s["code"])})
    print(f"yosys ok {sum(h.get('synth_status') == 'ok' for h in hw)}/{len(hw)}")


if __name__ == "__main__":
    main()
