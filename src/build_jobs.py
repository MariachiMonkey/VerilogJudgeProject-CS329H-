"""Turn a pairs file into a judge jobs file: every pair in both display orders x N repeats.

Input pairs file (JSON lines), one pair per line, at least:
    pair_id, pair_type, problem, x_id, y_id, x_code, y_code
plus any metadata (cells, lengths, edit name, proof status...), copied into each job.
"x" and "y" are just the two designs; which one is shown as A depends on the order:
    order "xy": x shown first (as A), y second (as B)
    order "yx": y shown first (as A), x second (as B)

Output jobs file (JSON lines), one judge call per line:
    job_id = "<task>/<pair_id>/<order>/r<k>", task, order, repeat, shown_A, shown_B, prompt, ...
`task` is "main" or "proxy" (prompt templates in config/prompts.yaml).

Usage:
    python -m src.build_jobs --pairs data/derived/pairs/natural.jsonl --task main --repeats 3
    -> data/derived/jobs/main__natural.jsonl
"""
from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from .common import CODE_DIR, DERIVED_DIR, problem_files, read_jsonl, write_jsonl

PROMPTS = yaml.safe_load((CODE_DIR / "config" / "prompts.yaml").read_text())
JOBS_DIR = DERIVED_DIR / "jobs"


def spec_text(problem: str) -> str:
    """The problem statement shown to judges, unchanged apart from surrounding whitespace.

    VerilogEval ids look like 'Prob001_zero'; ResBench ids look like 'rb:parity_8bit' and use
    the ResBench description plus its given module header (see src/resbench.py).
    """
    if problem.startswith("rb:"):
        from .resbench import load_problems, spec_text as rb_spec
        return rb_spec(load_problems()[problem[3:]])
    return problem_files(problem)["prompt"].read_text().strip()


def make_prompt(task: str, spec: str, a: str, b: str) -> str:
    """Fill the task's template. str.replace (not .format) so braces in Verilog are safe."""
    return (PROMPTS[task].replace("{spec}", spec)
            .replace("{a}", a.rstrip()).replace("{b}", b.rstrip()))


def build(pairs_path: Path, task: str, repeats: int) -> Path:
    """Write the jobs file for one pairs file and task; return its path."""
    jobs = []
    for pair in read_jsonl(pairs_path):
        spec = spec_text(pair["problem"])
        meta = {k: v for k, v in pair.items() if k not in ("x_code", "y_code")}
        for order in ("xy", "yx"):
            first, second = ("x", "y") if order == "xy" else ("y", "x")
            prompt = make_prompt(task, spec, pair[f"{first}_code"], pair[f"{second}_code"])
            for k in range(repeats):
                jobs.append({**meta, "job_id": f"{task}/{pair['pair_id']}/{order}/r{k}",
                             "task": task, "order": order, "repeat": k,
                             "shown_A": pair[f"{first}_id"], "shown_B": pair[f"{second}_id"],
                             "prompt": prompt})
    out = JOBS_DIR / f"{task}__{pairs_path.stem}.jsonl"
    n = write_jsonl(out, jobs)
    print(f"{n} jobs -> {out}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pairs", type=Path, required=True)
    ap.add_argument("--task", choices=sorted(PROMPTS), default="main")
    ap.add_argument("--repeats", type=int, default=3)
    args = ap.parse_args()
    build(args.pairs, args.task, args.repeats)


if __name__ == "__main__":
    main()
