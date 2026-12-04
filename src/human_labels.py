"""Human-label set: 30 pairs re-judged by engineers (Lecture 14: re-check a judge finding on humans).

Selection:
  A. 20 natural VerilogEval pairs, one per problem that has a Yosys-proven-equal natural pair
     (so neither design is functionally "wrong"). Within a problem, prefer a pair whose smaller
     design is the LONGER code (the proxy-test case); otherwise any proven-equal pair.
  B. 10 same-behavior pairs: one proved pair per messy edit (E1, E2, E3, E5, E6, E7, E8, E9,
     BUNDLE) plus one comment pair, each from a different problem not already used in B.
Random choices use seed 329. Reviewers see the same question as the judges ("which
implementation is better?"); order of pairs and A/B sides are randomized per reviewer in the
labeling page.

Output: data/derived/human_label_set.json (contains sample code: not committed to the repo;
the labeling page embeds it).
Usage:  python -m src.human_labels
"""
from __future__ import annotations

import json
import random

from .build_jobs import spec_text
from .common import DERIVED_DIR, read_jsonl

OUT = DERIVED_DIR / "human_label_set.json"
EDITS = ["E1_generic_names", "E2_extra_wires", "E3_redundant_branch", "E5_magic_numbers", "E6_cram_format",
         "E7_ports_1995", "E8_case_to_if", "E9_bit_blast", "BUNDLE"]


def main() -> None:
    rng = random.Random("329-human")
    pairs = lambda n: list(read_jsonl(DERIVED_DIR / "pairs" / f"{n}.jsonl"))
    if not (DERIVED_DIR / "pairs" / "natural.jsonl").exists():
        raise SystemExit("data/derived/pairs/ not found: run python -m src.build_pairs (stage 4) first")
    chosen = []

    # A. natural, proven equal, one per problem, prefer smaller-is-longer
    nat = [p for p in pairs("natural") if p.get("equiv") == "equal"]
    for problem in sorted({p["problem"] for p in nat}):
        cand = [p for p in nat if p["problem"] == problem]
        longer = [p for p in cand if p["x_length"] > p["y_length"]]
        chosen.append(("natural", rng.choice(sorted(longer or cand, key=lambda p: p["pair_id"]))))

    # B. one proved pair per edit + one comment pair, distinct problems
    used = set()
    messy = [p for p in pairs("messy") if p.get("proof") == "proved"]
    for e in EDITS:
        cand = sorted([p for p in messy if p["edit"] == e and p["problem"] not in used], key=lambda p: p["pair_id"])
        p = rng.choice(cand)
        used.add(p["problem"])
        chosen.append(("messy", p))
    com = sorted([p for p in pairs("comment") if p["problem"] not in used], key=lambda p: p["pair_id"])
    chosen.append(("comment", rng.choice(com)))

    items = []
    for i, (kind, p) in enumerate(chosen):
        items.append({
            "item": f"h{i + 1:02d}", "kind": kind, "pair_id": p["pair_id"], "problem": p["problem"],
            "edit": p.get("edit", ""), "spec": spec_text(p["problem"]),
            "x_code": p["x_code"], "y_code": p["y_code"],
            "x_cells": p["x_cells"], "y_cells": p["y_cells"],
            "x_length": p["x_length"], "y_length": p["y_length"],
        })
    OUT.write_text(json.dumps(items, indent=1))
    n_long = sum(1 for k, p in chosen if k == "natural" and p["x_length"] > p["y_length"])
    print(f"{len(items)} items -> {OUT}: {sum(k == 'natural' for k, _ in chosen)} natural "
          f"({n_long} smaller-is-longer), {sum(k == 'messy' for k, _ in chosen)} messy, "
          f"{sum(k == 'comment' for k, _ in chosen)} comment")


if __name__ == "__main__":
    main()
