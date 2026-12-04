"""Shared paths, tool locations and small I/O helpers used by every pipeline stage.

Every script imports its paths from here, so moving a folder means changing one line.
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import signal
import subprocess
import threading
from pathlib import Path
from typing import Iterable, Iterator

CODE_DIR = Path(__file__).resolve().parents[1]          # repository root
PROJECT_DIR = CODE_DIR.parent                           # folder holding the clone and environments/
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


# Process groups of tools that are still running. On Ctrl-C or kill, every group is killed
# before the script exits; otherwise Yosys proofs (up to 900 s each) keep running as orphans,
# because each tool runs in its own session and does not get the terminal's Ctrl-C.
_LIVE: set[int] = set()
_LIVE_LOCK = threading.Lock()
_STOPPING = threading.Event()


def _kill_live_tools() -> None:
    with _LIVE_LOCK:
        pids = list(_LIVE)
    for pid in pids:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _on_stop_signal(signum, frame):
    _STOPPING.set()
    _kill_live_tools()
    prev = _PREV_HANDLERS.get(signum)
    if callable(prev):
        prev(signum, frame)           # Ctrl-C: raise KeyboardInterrupt as usual
    raise SystemExit(128 + signum)


_PREV_HANDLERS = {}
atexit.register(_kill_live_tools)
if threading.current_thread() is threading.main_thread():
    for _sig in (signal.SIGINT, signal.SIGTERM):
        _PREV_HANDLERS[_sig] = signal.getsignal(_sig)
        signal.signal(_sig, _on_stop_signal)


def progress_map(executor, fn, items: list, label: str, every: int = 10) -> list:
    """executor.map with a progress line every `every` items (long Yosys stages print nothing otherwise)."""
    done, lock = [0], threading.Lock()

    def wrapped(item):
        result = fn(item)
        with lock:
            done[0] += 1
            if done[0] % every == 0 or done[0] == len(items):
                print(f"  {label}: {done[0]}/{len(items)}", flush=True)
        return result
    return list(executor.map(wrapped, items))


def run_tool(cmd: list[str], *, cwd, timeout_s: float) -> subprocess.CompletedProcess:
    """Run an EDA tool with captured text output, killing its WHOLE process tree on timeout.

    subprocess.run(timeout=...) only kills the direct child. Yosys starts ABC as a
    grandchild (through `sh -c`), so on a timeout ABC kept running as an orphan and
    piled up (found 11/28: 21 orphaned yosys-abc processes, ~890% CPU). Here the tool
    gets its own process group and the whole group is killed. Raises
    subprocess.TimeoutExpired like subprocess.run, so callers handle it the same way.
    """
    if _STOPPING.is_set():            # interrupted: start nothing new
        raise KeyboardInterrupt
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, start_new_session=True)
    with _LIVE_LOCK:
        _LIVE.add(p.pid)
    try:
        out, err = p.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.communicate()
        raise
    finally:
        with _LIVE_LOCK:
            _LIVE.discard(p.pid)
    if _STOPPING.is_set():            # killed by the interrupt, not a real result
        raise KeyboardInterrupt
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)
