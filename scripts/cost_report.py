"""Spend and progress so far, from the token counts saved with every judge response.

Prices ($ per 1M tokens, input / output) are list prices checked 2026-11-28; third-party
sources for the OpenAI and Gemini models, so treat totals as estimates.

Usage: python scripts/cost_report.py
"""
import glob
import json
import os
from collections import defaultdict

PRICES = {"haiku-5.5": (0.10, 0.50), "opus-5.5": (4, 20), "gpt-6.2-astra": (8, 40),
          "gpt-6.2-sol": (2, 10), "gemini-4-neon": (3, 15), "gemini-3.8-flash": (0.75, 3.75),
          "gpt-6.2-astra-high": (8, 40), "gpt-6.2-sol-high": (2, 10)}   # exploratory effort test (840 calls)
EXPECTED_CALLS = 4556  # per judge: all study job files (messy has 338 pairs), dry run excluded

here = os.path.dirname(os.path.abspath(__file__))
raw = os.path.join(here, "..", "results", "judge_raw")
total = 0.0
for judge, (pin, pout) in PRICES.items():
    ok = err = tin = tout = 0
    errs = defaultdict(int)
    for f in glob.glob(os.path.join(raw, judge, "*.jsonl")):
        if "dryrun" in f:
            continue
        for line in open(f):
            r = json.loads(line)
            if r.get("error"):
                err += 1
                errs[r["error"][:60]] += 1
            else:
                ok += 1
            tin += r.get("input_tokens") or 0
            tout += r.get("output_tokens") or 0
    cost = (tin * pin + tout * pout) / 1e6
    total += cost
    top = max(errs, key=errs.get) if errs else ""
    print(f"{judge:17s} ok {ok:5d}/{EXPECTED_CALLS}  errors {err:4d}  ${cost:7.2f}  {top}")
print(f"{'TOTAL':17s} {'':23s}${total:7.2f}")
