"""Formal equivalence check of two designs with a Yosys SAT miter.

Used to confirm that "same behavior" pairs (tidy vs messy rewrites, with vs without
comments) really are the same circuit, so any judge preference between them cannot be
about function.

Method: rename every module in design A with suffix _gold and in design B with _gate (so
shared submodule names don't collide), build a miter that asserts the outputs are equal,
then prove it by temporal induction starting from an all-zero register state:
    proc; setundef -zero; async2sync; flatten; opt_clean;
    miter -equiv -flatten -make_assert TopModule_gold TopModule_gate miter
    sat -verify -prove-asserts -set-init-zero -seq 1 -tempinduct -maxsteps 40 miter
`setundef -zero` turns x ("don't care") values into 0 in both copies; otherwise the solver
may pick different values for the same x on each side and report a fake difference.
Known limitation: starting from all-zero registers means designs that differ only from
some other initial state are called equal; designs with no reset can also confuse it.

Result:
  "equal"    proved equal (induction closed)
  "bounded"  no difference within 40 cycles from the zero state, but induction did not close
             (common for counters / serial FSMs with long histories): not a proof
  "differ"   a counterexample was found (the designs really behave differently)
  "error"    Yosys failed; "timeout"
"""
from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

from .common import WORK_DIR, tool

TIMEOUT_S = 900  # popcount255 needs ~150 s alone; 900 s keeps results independent of machine load
_MODULE_RE = re.compile(r"\bmodule\s+(\w+)")


def _suffix_modules(code: str, suffix: str) -> str:
    """Append a suffix to every module name defined in the code, and to its uses."""
    for name in set(_MODULE_RE.findall(code)):
        code = re.sub(rf"\b{re.escape(name)}\b", name + suffix, code)
    return code


def check_equivalence(code_a: str, code_b: str, timeout_s: int = TIMEOUT_S) -> str:
    """Return 'equal', 'differ', 'error' or 'timeout' for two TopModule designs."""
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK_DIR) as tmp:
        tmp = Path(tmp)
        (tmp / "gold.sv").write_text(_suffix_modules(code_a, "_gold"))
        (tmp / "gate.sv").write_text(_suffix_modules(code_b, "_gate"))
        script = (
            "read_verilog -sv gold.sv; read_verilog -sv gate.sv; "
            "proc; setundef -zero; async2sync; flatten; opt_clean; "
            "miter -equiv -flatten -make_assert TopModule_gold TopModule_gate miter; "
            "hierarchy -top miter; "
            "sat -verify -prove-asserts -set-init-zero -seq 1 -tempinduct -maxsteps 40 miter"
        )
        try:
            r = subprocess.run([tool("yosys"), "-p", script], cwd=tmp, capture_output=True,
                               text=True, timeout=timeout_s)
        except subprocess.TimeoutExpired:
            return "timeout"
        out = r.stdout + r.stderr
        if r.returncode == 0 and "SUCCESS" in out:
            return "equal"
        if re.search(r"model found.*FAIL", out):           # base case failed: real counterexample
            return "differ"
        if "Reached maximum number of time steps" in out:  # no counterexample, proof not closed
            return "bounded"
        return "error"
