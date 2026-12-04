"""Power simulation for Hyp. 1 (promised in the pre-analysis plan).

Question: if a judge's TRUE area preference were beta_area = b, how often would this study
(its real natural pairs, both display orders, 3 repeats) produce a 95% bootstrap interval
that excludes 0?

For each source (VerilogEval, ResBench) and each b in BETAS:
  1. Take the real design: every natural pair x order x repeat, with its real
     d_area = log2 cells_A - log2 cells_B and d_len (same rows a judge saw).
  2. Simulate answers from Eq. 1 with gamma = 0, beta_len = 0, beta_area = b.
     Repeats are COPIES of one draw per (pair, order): real judges almost never change
     their answer between repeats, so treating repeats as independent would overstate
     the sample size.
     Scenario "clustered" adds per-problem heterogeneity: problem p uses
     b + u_p with u_p ~ N(0, 0.5^2) (judges care about area more on some problems).
  3. Fit Eq. 1 exactly as in src.analysis (MAP, N(0, 2.5^2) prior) and bootstrap over
     problems (B_BOOT resamples) for a 95% percentile interval.
  4. Power = share of N_SIM simulated studies whose interval excludes 0
     (at b = 0 this is the false-alarm rate, which should be near 5%).

Output: results/analysis/power.csv;  Usage: python -m src.power [--sims 200 --boot 200]
"""
from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from .analysis import OUT_DIR, SEED, bootstrap_over_problems, eq1_design, fit_map_logistic, load

BETAS = [0.0, -0.25, -0.5, -0.75, -1.0, -1.5]
HETERO_SD = 0.5


def design_rows(df: pd.DataFrame, source: str) -> pd.DataFrame:
    """The real natural-pair rows (one judge's worth: pairs x 2 orders x 3 repeats)."""
    # Opus rows are used only for the pair/order/repeat layout; every main judge saw the same calls.
    nat = df[(df["pair_type"] == "natural") & (df["task"] == "main") & (df["source"] == source)
             & (df["judge"] == "opus-5.5")]
    return nat[["problem", "pair_id", "order", "repeat", "d_area", "d_len", "source"]].reset_index(drop=True)


def simulate(rows: pd.DataFrame, beta: float, clustered: bool, rng: np.random.Generator) -> pd.DataFrame:
    """One simulated study: answers drawn once per (pair, order) and copied across repeats."""
    slope = pd.Series(beta, index=rows["problem"].unique())
    if clustered:
        slope = slope + rng.normal(0, HETERO_SD, len(slope))
    po = rows.drop_duplicates(["pair_id", "order"]).copy()
    p = 1 / (1 + np.exp(-(slope.loc[po["problem"]].to_numpy() * po["d_area"].to_numpy())))
    po["picked_first"] = (rng.random(len(po)) < p).astype(float)
    return rows.merge(po[["pair_id", "order", "picked_first"]], on=["pair_id", "order"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sims", type=int, default=200)
    ap.add_argument("--boot", type=int, default=200)
    args = ap.parse_args()
    df = load()
    rng = np.random.default_rng(SEED)
    out = []
    for source in ("verilogeval", "resbench"):
        rows = design_rows(df, source)
        for clustered in (False, True):
            for beta in BETAS:
                hits, ests = 0, []
                for _ in range(args.sims):
                    sim = simulate(rows, beta, clustered, rng)
                    X, y, _ = eq1_design(sim)
                    ests.append(fit_map_logistic(X, y)[1])
                    boots = bootstrap_over_problems(sim, lambda s: fit_map_logistic(*eq1_design(s)[:2]),
                                                    args.boot, int(rng.integers(1 << 31)))
                    lo, hi = np.percentile(boots[:, 1], [2.5, 97.5])
                    hits += (hi < 0) or (lo > 0)
                out.append({"source": source, "scenario": "clustered" if clustered else "homogeneous",
                            "true_beta_area": beta, "power": hits / args.sims,
                            "mean_estimate": float(np.mean(ests)), "n_problems": rows["problem"].nunique(),
                            "n_pairs": rows["pair_id"].nunique(), "sims": args.sims, "boot": args.boot})
                print(f"{source:11s} {out[-1]['scenario']:11s} beta={beta:+.2f}  power={hits / args.sims:.2f}  "
                      f"mean est={np.mean(ests):+.2f}", flush=True)
    pd.DataFrame(out).to_csv(OUT_DIR / "power.csv", index=False)


if __name__ == "__main__":
    main()
