"""Smoke-test check: do the fresh tool runs from `reproduce.sh --quick` match the committed results?

The quick run re-simulates 200 designs and re-synthesizes 50 into results/work/ (never over the
committed CSVs). This script compares those rows with the same designs in the committed
results/sim_results.csv and results/hw_results_nofsm.csv and exits non-zero on any mismatch.

Usage: python scripts/check_quick.py
"""
import csv
import os
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
CHECKS = [  # (fresh file, committed file, columns that must match)
    ("results/work/quick_sim.csv", "results/sim_results.csv", ["status", "mismatches"]),
    ("results/work/quick_hw_nofsm.csv", "results/hw_results_nofsm.csv", ["synth_status", "latches", "cells"]),
]


def rows(path):
    with open(os.path.join(ROOT, path)) as f:
        return {r["sample_id"]: r for r in csv.DictReader(f)}


bad = 0
for fresh_path, ref_path, cols in CHECKS:
    fresh, ref = rows(fresh_path), rows(ref_path)
    diffs = [(sid, c, r[c], ref[sid][c]) for sid, r in fresh.items() for c in cols if r[c] != ref[sid][c]]
    print(f"{fresh_path}: {len(fresh)} designs re-run, {len(diffs)} differ from {ref_path}")
    for d in diffs[:10]:
        print("   ", d)
    bad += len(diffs) + (len(fresh) == 0)
print("SMOKE TEST PASSED" if bad == 0 else "SMOKE TEST FAILED")
sys.exit(1 if bad else 0)
