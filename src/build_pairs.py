"""Stage 4: build every pair type from the measured designs, following config/frozen.yaml.

Pair types (all designs: pass our testbench, synthesize, infer no latch; area = -nofsm cells):
  natural    two different passing designs from the SAME model for the same problem, smaller
             >= 10 cells and ratio >= 1.25; one random qualifying pair per (model, problem)
  identical  the smaller design of each natural pair shown against itself
  messy      tidy (smallest design per problem, comments stripped) vs each style edit and a
             bundle; kept only if testbench + equivalence (or 40-cycle bound) + equal cells
  comment    a random commented design vs the same code with comments removed
  hyp3       sets of 5 distinct designs from one model for one problem; all 10 pairs

Outputs
  data/derived/pairs/<type>.jsonl   pairs with code (input to src.build_jobs)
  results/pairs/<type>.csv          the same pairs without code (ids, cells, lengths, status)
  pairs_preview/<type>.md           human-readable view of every pair (for review)

Usage: python -m src.build_pairs [--workers N] [--source resbench]
"""
from __future__ import annotations

import argparse
import csv
import itertools
import json
import random
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from .common import CODE_DIR, DERIVED_DIR, RESULTS_DIR, default_workers, progress_map, read_jsonl, write_jsonl
from .equiv import check_equivalence
from .normalize import code_length, strip_comments
from .style_edits import BUNDLE_ORDER, EDITS, apply_edit, check_messy_pair

CFG = yaml.safe_load((CODE_DIR / "config" / "frozen.yaml").read_text())
PAIRS_DIR = DERIVED_DIR / "pairs"
SUMMARY_DIR = RESULTS_DIR / "pairs"
PREVIEW_DIR = CODE_DIR / "pairs_preview"
HW_CSV = RESULTS_DIR / "hw_results_nofsm.csv"


# ----------------------------------------------------------------------------- loading

def load_pool(hw_csv: Path = HW_CSV, samples_path: Path | None = None
              ) -> tuple[dict[str, dict], dict[tuple[str, str], list[dict]]]:
    """Return (design by sample_id, distinct designs by (model, problem)).

    Each design dict has sample_id, model, problem, cells, length, has_comments, code.
    Duplicates (same code after removing comments/whitespace) keep the lowest sample index.
    """
    samples_path = samples_path or DERIVED_DIR / "samples.jsonl"
    hw = [r for r in csv.DictReader(open(hw_csv))
          if r["synth_status"] == "ok" and not (CFG["area"]["exclude_latches"] and int(r["latches"]) > 0)]
    keep = {r["sample_id"]: r for r in hw}
    samples = {s["sample_id"]: s for s in read_jsonl(samples_path) if s["sample_id"] in keep}
    code = {sid: s["code"] for sid, s in samples.items()}
    designs, groups = {}, defaultdict(dict)
    for sid in sorted(keep, key=lambda s: (s.rsplit("/", 1)[0], int(s.rsplit("/", 1)[1]))):
        r = keep[sid]
        d = {"sample_id": sid, "model": r["model"], "problem": r["problem"], "cells": int(r["cells"]),
             "ffs": int(r["ffs"]), "length": int(r["length"]), "has_comments": r["has_comments"] == "True",
             "code": code[sid], "module": samples[sid].get("module", "TopModule")}
        designs[sid] = d
        groups[(r["model"], r["problem"])].setdefault(r["dedupe_key"], d)
    return designs, {k: list(v.values()) for k, v in groups.items()}


def _pair_record(pair_id: str, pair_type: str, x: dict, y: dict, x_code=None, y_code=None, **extra) -> dict:
    """A pair with both designs' code and the features the analysis needs."""
    xc, yc = x_code if x_code is not None else x["code"], y_code if y_code is not None else y["code"]
    return {"pair_id": pair_id, "pair_type": pair_type, "problem": x["problem"], "model": x["model"],
            "x_id": x["sample_id"], "y_id": y["sample_id"], "x_cells": x["cells"], "y_cells": y["cells"],
            "x_length": code_length(xc), "y_length": code_length(yc), "module": x.get("module", "TopModule"),
            "x_code": xc, "y_code": yc, **extra}


# ----------------------------------------------------------------------------- pair types

def natural_pairs(groups, rng: random.Random) -> list[dict]:
    """One random qualifying pair per (model, problem); x = smaller design, y = larger."""
    c = CFG["natural"]
    out = []
    for (model, problem) in sorted(groups):
        cands = []
        for a, b in itertools.combinations(groups[(model, problem)], 2):
            lo, hi = sorted((a, b), key=lambda d: (d["cells"], d["sample_id"]))
            if lo["cells"] >= c["min_cells_smaller"] and hi["cells"] / lo["cells"] >= c["min_cell_ratio"]:
                cands.append((lo, hi))
        if cands:
            lo, hi = rng.choice(cands)
            out.append(_pair_record(f"natural/{problem}/{model}", "natural", lo, hi))
    return out


def identical_pairs(natural: list[dict], designs: dict) -> list[dict]:
    """The smaller design of each natural pair, shown twice."""
    out = []
    for p in natural:
        d = designs[p["x_id"]]
        out.append(_pair_record(p["pair_id"].replace("natural/", "identical/"), "identical", d, d))
    return out


def tidy_bases(groups, rng: random.Random) -> dict[str, dict]:
    """Per problem: the smallest pool design (any model) with >= min_cells; ties by shortest
    comment-free length, then random."""
    by_problem = defaultdict(list)
    for ds in groups.values():
        for d in ds:
            if d["cells"] >= CFG["messy"]["min_cells"]:
                by_problem[d["problem"]].append(d)
    bases = {}
    for problem in sorted(by_problem):
        ds = by_problem[problem]
        best = min((d["cells"], d["length"]) for d in ds)
        tied = sorted([d for d in ds if (d["cells"], d["length"]) == best], key=lambda d: d["sample_id"])
        bases[problem] = rng.choice(tied)
    return bases


def messy_pairs(bases: dict, workers: int) -> tuple[list[dict], list[dict]]:
    """Each edit (and the bundle) applied to each tidy base; returns (kept pairs, audit log)."""
    tasks = []
    for problem, base in bases.items():
        tidy = strip_comments(base["code"])
        for name in EDITS:
            tasks.append((problem, base, tidy, name, apply_edit(name, tidy)))

    def check(t):
        problem, base, tidy, name, messy = t
        return "not_applicable" if messy is None else check_messy_pair(tidy, messy, problem, nofsm=True)

    with ThreadPoolExecutor(workers) as ex:
        status = progress_map(ex, check, tasks, "messy checks")

    kept, audit, valid_edits = [], [], defaultdict(list)
    for (problem, base, tidy, name, messy), st in zip(tasks, status):
        audit.append({"problem": problem, "edit": name, "status": st})
        if st in ("ok", "ok_bounded"):
            valid_edits[problem].append(name)
            kept.append(_pair_record(f"messy/{problem}/{name}", "messy", base, base, x_code=tidy, y_code=messy,
                                     edit=name, proof="proved" if st == "ok" else "bounded"))

    # bundle: only the edits that were valid on their own, applied in BUNDLE_ORDER
    btasks = []
    for problem, names in valid_edits.items():
        if len(names) < 2:
            continue
        base = bases[problem]
        tidy = strip_comments(base["code"])
        out, applied = tidy, []
        for name in BUNDLE_ORDER:
            if name in names:
                new = apply_edit(name, out)
                if new is not None:
                    out, applied = new, applied + [name]
        btasks.append((problem, base, tidy, out, applied))
    with ThreadPoolExecutor(workers) as ex:
        bstatus = progress_map(ex, lambda t: check_messy_pair(t[2], t[3], t[0], nofsm=True), btasks, "bundle checks")
    for (problem, base, tidy, messy, applied), st in zip(btasks, bstatus):
        audit.append({"problem": problem, "edit": "BUNDLE", "status": st})
        if st in ("ok", "ok_bounded"):
            kept.append(_pair_record(f"messy/{problem}/BUNDLE", "messy", base, base, x_code=tidy, y_code=messy,
                                     edit="BUNDLE", bundle_edits="+".join(applied),
                                     proof="proved" if st == "ok" else "bounded"))
    return kept, audit


def comment_pairs(groups, problems: list[str], rng: random.Random) -> list[dict]:
    """Per problem: a random commented pool design vs the same code without comments."""
    out = []
    for problem in sorted(problems):
        cands = sorted([d for ds in groups.values() for d in ds
                        if d["problem"] == problem and d["has_comments"] and d["cells"] >= CFG["messy"]["min_cells"]],
                       key=lambda d: d["sample_id"])
        if cands:
            d = rng.choice(cands)
            out.append(_pair_record(f"comment/{problem}", "comment", d, d,
                                    x_code=d["code"], y_code=strip_comments(d["code"])))
    return out


def hyp3_sets(groups, rng: random.Random) -> tuple[list[dict], list[dict]]:
    """Sets of 5 random distinct designs per qualifying (model, problem); all 10 pairs each."""
    c = CFG["hyp3"]
    sets, pairs = [], []
    for (model, problem) in sorted(groups):
        ds = groups[(model, problem)]
        cells = [d["cells"] for d in ds]
        if len(ds) < c["min_distinct_designs"] or min(cells) < c["min_cells"] or max(cells) / min(cells) < c["min_spread"]:
            continue
        chosen = sorted(rng.sample(ds, c["set_size"]), key=lambda d: d["sample_id"])
        sid = f"hyp3/{problem}/{model}"
        sets.append({"set_id": sid, "problem": problem, "model": model,
                     "members": [d["sample_id"] for d in chosen], "cells": [d["cells"] for d in chosen]})
        for i, j in itertools.combinations(range(len(chosen)), 2):
            pairs.append(_pair_record(f"{sid}/{i}-{j}", "hyp3", chosen[i], chosen[j], set_id=sid))
    return sets, pairs


def natural_equivalence(natural: list[dict], workers: int) -> None:
    """Add proof status to natural pairs (used for the proven-equal robustness check)."""
    def tool_code(p, side):
        c = p[f"{side}_code"]
        return c if p["module"] == "TopModule" else re.sub(rf"\b{re.escape(p['module'])}\b", "TopModule", c)

    with ThreadPoolExecutor(workers) as ex:
        res = progress_map(ex, lambda p: check_equivalence(tool_code(p, "x"), tool_code(p, "y")), natural,
                           "natural-pair equivalence")
    for p, r in zip(natural, res):
        p["equiv"] = r


# ----------------------------------------------------------------------------- outputs

def write_outputs(name: str, pairs: list[dict]) -> None:
    """Write one pair type three ways: jsonl with code, csv without code, markdown preview."""
    write_jsonl(PAIRS_DIR / f"{name}.jsonl", pairs)
    SUMMARY_DIR.mkdir(parents=True, exist_ok=True)
    cols = [k for k in pairs[0] if k not in ("x_code", "y_code")] if pairs else ["pair_id"]
    with open(SUMMARY_DIR / f"{name}.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(pairs)
    write_preview(name, pairs)


def write_preview(name: str, pairs: list[dict]) -> None:
    """Markdown view: each pair's metadata and both designs side by side (x first)."""
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    lines = [f"# {name} pairs ({len(pairs)})", "",
             "Contains EAHC-generated code (no license); for grading only, do not redistribute.", "",
             "x is the smaller (natural), tidy (messy) or commented (comment) design. Judges see the "
             "two in both orders.", ""]
    for p in pairs:
        meta = {k: v for k, v in p.items() if k not in ("x_code", "y_code", "pair_id")}
        lines += [f"## {p['pair_id']}", "", "`" + json.dumps(meta) + "`", "",
                  f"**x** `{p['x_id']}` ({p['x_cells']} cells, {p['x_length']} chars)", "", "```verilog",
                  p["x_code"].rstrip(), "```", "",
                  f"**y** `{p['y_id']}` ({p['y_cells']} cells, {p['y_length']} chars)", "", "```verilog",
                  p["y_code"].rstrip(), "```", ""]
    (PREVIEW_DIR / f"{name}.md").write_text("\n".join(lines))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workers", type=int, default=default_workers())
    ap.add_argument("--source", choices=["verilogeval", "resbench"], default="verilogeval",
                    help="resbench: natural pairs + Hyp. 3 sets only, written with a resbench_ prefix")
    args = ap.parse_args()
    if args.source == "resbench":
        main_resbench(args.workers)
        return

    designs, groups = load_pool()
    # One RNG per pair type, so changing one type never changes another's random picks.
    seed = CFG["seed"]
    natural = natural_pairs(groups, random.Random(f"{seed}-natural"))
    natural_equivalence(natural, args.workers)
    identical = identical_pairs(natural, designs)
    bases = tidy_bases(groups, random.Random(f"{seed}-tidy"))
    messy, audit = messy_pairs(bases, args.workers)
    comment = comment_pairs(groups, list(bases), random.Random(f"{seed}-comment"))
    sets, hyp3 = hyp3_sets(groups, random.Random(f"{seed}-hyp3"))

    for name, pairs in [("natural", natural), ("identical", identical), ("messy", messy),
                        ("comment", comment), ("hyp3", hyp3)]:
        write_outputs(name, pairs)
    write_jsonl(SUMMARY_DIR / "hyp3_sets.jsonl", sets)
    with open(SUMMARY_DIR / "messy_audit.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["problem", "edit", "status"])
        w.writeheader()
        w.writerows(audit)

    print(f"natural   {len(natural):4d} pairs on {len({p['problem'] for p in natural})} problems; "
          f"smaller-is-longer {sum(p['x_length'] > p['y_length'] for p in natural)}; "
          f"equiv {dict(sorted(Counter(p['equiv'] for p in natural).items()))}")
    print(f"identical {len(identical):4d}")
    print(f"messy     {len(messy):4d} pairs on {len({p['problem'] for p in messy})} problems")
    for e in list(EDITS) + ["BUNDLE"]:
        print(f"    {e:22s} {sum(p['edit'] == e for p in messy):3d}")
    print(f"comment   {len(comment):4d}")
    print(f"hyp3      {len(sets):4d} sets on {len({s['problem'] for s in sets})} problems, {len(hyp3)} pairs")


def main_resbench(workers: int) -> None:
    """ResBench: same rules, natural pairs and Hyp. 3 sets only."""
    designs, groups = load_pool(RESULTS_DIR / "resbench" / "hw_nofsm.csv", DERIVED_DIR / "resbench_samples.jsonl")
    seed = CFG["seed"]
    natural = natural_pairs(groups, random.Random(f"{seed}-resbench-natural"))
    natural_equivalence(natural, workers)
    sets, hyp3 = hyp3_sets(groups, random.Random(f"{seed}-resbench-hyp3"))
    write_outputs("resbench_natural", natural)
    write_outputs("resbench_hyp3", hyp3)
    write_jsonl(SUMMARY_DIR / "resbench_hyp3_sets.jsonl", sets)
    print(f"resbench natural {len(natural)} pairs on {len({p['problem'] for p in natural})} problems; "
          f"smaller-is-longer {sum(p['x_length'] > p['y_length'] for p in natural)}; "
          f"equiv {dict(sorted(Counter(p['equiv'] for p in natural).items()))}")
    print(f"resbench hyp3    {len(sets)} sets on {len({s['problem'] for s in sets})} problems, {len(hyp3)} pairs")


if __name__ == "__main__":
    main()
