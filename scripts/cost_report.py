"""API cost per judge, from the token counts saved with every judge response.

Prices ($ per 1M tokens, input / output) are list prices checked 2026-11-28. The OpenAI and
Gemini prices come from third-party listings, so treat the totals as estimates, not invoices.
Output tokens include reasoning ("thinking") tokens, which every vendor bills as output.

Every saved response is counted, including the extra calls a clean run would not need:
truncated Gemini 4 Neon replies that were re-run and jobs answered twice after a restart.
Those are reported separately as "extra". Failed requests (e.g. 402 out-of-credit) carry no
tokens and cost nothing. The 20-call dry run is excluded.

Outputs: console summary, results/analysis/cost.csv, results/tables/tab_cost.tex
Usage:   python scripts/cost_report.py
"""
import glob
import json
import os
from collections import defaultdict

PRICES = {  # judge: (vendor, $ in / 1M, $ out / 1M)
    "haiku-5.5": ("Anthropic", 0.10, 0.50), "opus-5.5": ("Anthropic", 4, 20),
    "gpt-6.2-astra": ("OpenAI", 8, 40), "gpt-6.2-sol": ("OpenAI", 2, 10),
    "gemini-4-neon": ("Google", 3, 15), "gemini-3.8-flash": ("Google", 0.75, 3.75),
    "gpt-6.2-astra-high": ("OpenAI", 8, 40), "gpt-6.2-sol-high": ("OpenAI", 2, 10),  # effort test (appendix)
}
NAMES = {"haiku-5.5": "Haiku 5.5", "opus-5.5": "Opus 5.5", "gpt-6.2-astra": "GPT-6.2 Astra",
         "gpt-6.2-sol": "GPT-6.2 Sol", "gemini-4-neon": "Gemini 4 Neon", "gemini-3.8-flash": "Gemini 3.8 Flash",
         "gpt-6.2-astra-high": "Astra, high effort$^\\dagger$", "gpt-6.2-sol-high": "Sol, high effort$^\\dagger$"}

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")


def judge_costs(judge, pin, pout):
    """Tokens and dollars for one judge; the first response per job is 'used', the rest 'extra'."""
    seen = set()
    s = defaultdict(float)
    for f in sorted(glob.glob(os.path.join(ROOT, "results", "judge_raw", judge, "*.jsonl"))):
        if "dryrun" in f:
            continue
        for line in open(f):
            r = json.loads(line)
            if r.get("error"):
                s["failed"] += 1
                continue
            cost = ((r.get("input_tokens") or 0) * pin + (r.get("output_tokens") or 0) * pout) / 1e6
            key = (os.path.basename(f), r["job_id"])
            part = "extra" if key in seen else "used"
            seen.add(key)
            s[f"{part}_calls"] += 1
            s[f"{part}_cost"] += cost
            s[f"{part}_in"] += r.get("input_tokens") or 0
            s[f"{part}_out"] += r.get("output_tokens") or 0
    return s


def main():
    rows, total = [], 0.0
    for judge, (vendor, pin, pout) in PRICES.items():
        s = judge_costs(judge, pin, pout)
        cost = s["used_cost"] + s["extra_cost"]
        total += cost
        n = s["used_calls"]
        rows.append({"judge": judge, "vendor": vendor, "price_in": pin, "price_out": pout, "calls": int(n),
                     "mean_in_tokens": s["used_in"] / n, "mean_out_tokens": s["used_out"] / n,
                     "cost_used": s["used_cost"], "extra_calls": int(s["extra_calls"]),
                     "cost_extra": s["extra_cost"], "cost_total": cost,
                     "cost_per_1000_calls": 1000 * s["used_cost"] / n, "failed_requests": int(s["failed"])})
        r = rows[-1]
        print(f"{judge:19s} calls {r['calls']:5d}  out/call {r['mean_out_tokens']:6.0f}  "
              f"used ${r['cost_used']:7.2f}  extra {r['extra_calls']:3d} ${r['cost_extra']:6.2f}  "
              f"total ${cost:7.2f}  per 1k ${r['cost_per_1000_calls']:6.2f}")
    print(f"{'TOTAL':19s} ${total:.2f}")

    os.makedirs(os.path.join(ROOT, "results", "analysis"), exist_ok=True)
    with open(os.path.join(ROOT, "results", "analysis", "cost.csv"), "w") as fh:
        fh.write(",".join(rows[0]) + "\n")
        for r in rows:
            fh.write(",".join(f"{v:.4f}" if isinstance(v, float) else str(v) for v in r.values()) + "\n")

    lines = [r"\begin{tabular}{llrrrrr}", r"\toprule",
             r"Judge & Vendor & \$/1M in / out & Calls & Output tok./call & Cost (\$) & \$ per 1k calls \\",
             r"\midrule"]
    for r in rows:
        if r["judge"] == "gpt-6.2-astra-high":
            lines.append(r"\midrule")
        extra = f" (+{r['cost_extra']:.2f})" if r["extra_calls"] else ""
        lines.append(f"{NAMES[r['judge']]} & {r['vendor']} & {r['price_in']:g} / {r['price_out']:g} & "
                     f"{r['calls']:,} & {r['mean_out_tokens']:,.0f} & {r['cost_used']:.2f}{extra} & "
                     f"{r['cost_per_1000_calls']:.2f} \\\\")
    lines += [r"\midrule", f"Total & & & & & {total:.2f} & \\\\", r"\bottomrule", r"\end{tabular}"]
    path = os.path.join(ROOT, "results", "tables", "tab_cost.tex")
    with open(path, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("->", path)


if __name__ == "__main__":
    main()
