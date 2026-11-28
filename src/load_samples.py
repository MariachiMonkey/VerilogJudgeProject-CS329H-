"""Stage 1: flatten the EAHC generated samples into one table.

Input : data/external/EAHC_CODE/verilogeval_v2/results/pass10_<model>.json
        (156 problems x 10 samples per model, with EAHC's own pass labels)
Output: data/derived/samples.jsonl, one row per sample:
        sample_id, model, problem, eahc_name, k, code, eahc_pass, eahc_label

EAHC names problems without the VerilogEval number (e.g. '2012_q1g'); we map each name to
the unique VerilogEval id (e.g. 'Prob0xx_2012_q1g'). The mapping is checked to be one-to-one.

Usage: python -m src.load_samples
"""
from __future__ import annotations

import json
from collections import Counter

from .common import DERIVED_DIR, EAHC_RESULTS_DIR, EXCLUDED_MODELS, VERILOG_EVAL_DIR, write_jsonl


def verilog_eval_ids() -> dict[str, str]:
    """Map the name part of each VerilogEval problem ('zero') to its full id ('Prob001_zero')."""
    ids = {}
    for f in VERILOG_EVAL_DIR.glob("*_prompt.txt"):
        full = f.name[: -len("_prompt.txt")]
        name = full.split("_", 1)[1]
        if name in ids:
            raise ValueError(f"Two VerilogEval problems share the name {name!r}")
        ids[name] = full
    return ids


def load_all_samples() -> list[dict]:
    """Read every pass10 file (except excluded models) and return one dict per sample."""
    ids = verilog_eval_ids()
    rows = []
    for path in sorted(EAHC_RESULTS_DIR.glob("pass10_*.json")):
        model = path.stem[len("pass10_"):]
        if model in EXCLUDED_MODELS:
            continue
        for entry in json.loads(path.read_text()):
            problem = ids[entry["module_name"]]  # KeyError here means the mapping broke
            for k, sol in enumerate(entry["solutions"]):
                rows.append({
                    "sample_id": f"{model}/{problem}/{k}",
                    "model": model,
                    "problem": problem,
                    "eahc_name": entry["module_name"],
                    "k": k,
                    "code": sol["solution"],
                    "eahc_pass": sol["pass"] == "true",
                    # EAHC failure messages are in Chinese ("测试失败" = test failed,
                    # "编译失败" = compile failed); kept verbatim for reference only.
                    "eahc_label": sol["pass"],
                })
    return rows


def main() -> None:
    rows = load_all_samples()
    n = write_jsonl(DERIVED_DIR / "samples.jsonl", rows)
    per_model = Counter(r["model"] for r in rows)
    passing = Counter(r["model"] for r in rows if r["eahc_pass"])
    print(f"wrote {n} samples from {len(per_model)} models to {DERIVED_DIR / 'samples.jsonl'}")
    for m in sorted(per_model):
        print(f"  {m:15s} {per_model[m]:5d} samples, EAHC pass {passing[m]:5d}")


if __name__ == "__main__":
    main()
