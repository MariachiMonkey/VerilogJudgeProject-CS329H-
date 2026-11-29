"""Shared paths, tool locations and small I/O helpers used by every pipeline stage.

Every script imports its paths from here, so moving a folder means changing one line.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
from pathlib import Path
from typing import Iterable, Iterator

CODE_DIR = Path(__file__).resolve().parents[1]          # VerilogJudgeProject/Code
PROJECT_DIR = CODE_DIR.parent                           # VerilogJudgeProject
EXTERNAL_DIR = CODE_DIR / "data" / "external"           # downloaded, read-only inputs
DERIVED_DIR = CODE_DIR / "data" / "derived"             # tables that contain sample code (not committed)
RESULTS_DIR = CODE_DIR / "results"                      # tables without code (committed)
WORK_DIR = RESULTS_DIR / "work"                         # scratch for simulator/Yosys runs (not committed)

VERILOG_EVAL_DIR = EXTERNAL_DIR / "verilog-eval" / "dataset_spec-to-rtl"
EAHC_RESULTS_DIR = EXTERNAL_DIR / "EAHC_CODE" / "verilogeval_v2" / "results"

# RTLCoder has 0/1560 passing samples in EAHC, so it can never contribute a pair.
EXCLUDED_MODELS = {"RTLCoder"}

_OSS_CAD_BIN = PROJECT_DIR / "environments" / "oss-cad-suite" / "bin"


def tool(name: str) -> str:
    """Return the path to an EDA binary (iverilog, vvp, yosys).

    Prefers the pinned OSS CAD Suite from scripts/setup_tools.sh, then falls back to PATH,
    so the code also runs where the tools are installed some other way.
    """
    pinned = _OSS_CAD_BIN / name
    if pinned.exists():
        return str(pinned)
    found = shutil.which(name)
    if found is None:
        raise FileNotFoundError(
            f"'{name}' not found. Run `bash scripts/setup_tools.sh` or put OSS CAD Suite on PATH."
        )
    return found


def problem_files(problem: str) -> dict[str, Path]:
    """Spec, reference design and testbench paths for a VerilogEval problem id like 'Prob001_zero'."""
    base = VERILOG_EVAL_DIR / problem
    return {
        "prompt": base.with_name(f"{problem}_prompt.txt"),
        "ref": base.with_name(f"{problem}_ref.sv"),
        "test": base.with_name(f"{problem}_test.sv"),
    }


def read_jsonl(path: Path) -> Iterator[dict]:
    """Yield one dict per non-empty line of a JSON-lines file."""
    with open(path) as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def write_jsonl(path: Path, rows: Iterable[dict]) -> int:
    """Write rows as JSON lines (overwrites). Returns the number of rows written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
            n += 1
    return n


def default_workers() -> int:
    """Worker count for parallel tool runs: all cores but one."""
    return max(1, (os.cpu_count() or 2) - 1)


def run_tool(cmd: list[str], *, cwd, timeout_s: float) -> subprocess.CompletedProcess:
    """Run an EDA tool with captured text output, killing its WHOLE process tree on timeout.

    subprocess.run(timeout=...) only kills the direct child. Yosys starts ABC as a
    grandchild (through `sh -c`), so on a timeout ABC kept running as an orphan and
    piled up (found 11/28: 21 orphaned yosys-abc processes, ~890% CPU). Here the tool
    gets its own process group and the whole group is killed. Raises
    subprocess.TimeoutExpired like subprocess.run, so callers handle it the same way.
    """
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, start_new_session=True)
    try:
        out, err = p.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.communicate()
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)
