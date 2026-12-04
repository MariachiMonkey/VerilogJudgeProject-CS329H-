"""Stage 7: the analysis set out in the pre-analysis plan (Eq. 1, Hyp. 1-3).

Input : results/judgments.csv (src.load_judgments), results/pairs/*hyp3_sets.jsonl
Output: results/analysis/*.csv (one table per analysis; figures are made by src.figures)

Main model (pre-analysis plan Eq. 1), one fit per judge, A = design shown first:

    P(judge picks A) = sigmoid(gamma + beta_area*(c_A - c_B) + beta_len*(l_A - l_B))
    c = log2(cells), l = log2(comment-free characters)

Fit: maximum a posteriori (MAP) logistic regression with an independent N(0, sd^2) prior
on gamma, beta_area and beta_len (sd = 2.5; sensitivity sd = 1 and 5). The prior is the same
as an L2 penalty beta^2 / (2 sd^2) (Lecture 6), which keeps estimates finite when a judge is
perfectly consistent ("separation").

Uncertainty: bootstrap over PROBLEMS. Calls on one problem share a spec and similar designs,
so they are not independent; we resample whole problems with replacement (2,000 times,
seed 329), keep every call of each drawn problem, refit, and take the 2.5th and 97.5th
percentiles as the 95% interval.

Usage: python -m src.analysis [--boot 2000]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from .common import RESULTS_DIR

SEED = 329
OUT_DIR = RESULTS_DIR / "analysis"
MAIN_JUDGES = ["haiku-5.5", "opus-5.5", "gpt-6.2-astra", "gpt-6.2-sol", "gemini-4-neon", "gemini-3.8-flash"]
EFFORT_JUDGES = ["gpt-6.2-astra-high", "gpt-6.2-sol-high"]   # exploratory, appendix only


# ----------------------------------------------------------------------------- data

def load(path: Path = RESULTS_DIR / "judgments.csv") -> pd.DataFrame:
    """All judgments with source label and Eq. 1 features (for every row, valid or not)."""
    df = pd.read_csv(path, low_memory=False)
    df["source"] = np.where(df["problem"].str.startswith("rb:"), "resbench", "verilogeval")
    # Which design was shown first: order "xy" -> x is A, "yx" -> y is A.
    xy = df["order"] == "xy"
    for f in ("cells", "length"):
        df[f"A_{f}"] = np.where(xy, df[f"x_{f}"], df[f"y_{f}"]).astype(float)
        df[f"B_{f}"] = np.where(xy, df[f"y_{f}"], df[f"x_{f}"]).astype(float)
    # log2(0) is undefined; natural pairs have >= 10 cells, other pair types never enter Eq. 1.
    with np.errstate(divide="ignore"):
        df["d_area"] = np.log2(df["A_cells"]) - np.log2(df["B_cells"])
        df["d_len"] = np.log2(df["A_length"]) - np.log2(df["B_length"])
    return df


def validity_table(df: pd.DataFrame) -> pd.DataFrame:
    """Count valid / invalid / missing answers per judge, source, task and pair type."""
    t = df.groupby(["judge", "source", "task", "pair_type", "status"]).size().unstack("status", fill_value=0)
    for c in ("valid", "invalid", "missing"):
        if c not in t:
            t[c] = 0
    return t[["valid", "invalid", "missing"]].reset_index()


# ----------------------------------------------------------------------------- Eq. 1 fit

def fit_map_logistic(X: np.ndarray, y: np.ndarray, sd: float = 2.5) -> np.ndarray:
    """MAP logistic regression with independent N(0, sd^2) priors on every coefficient.

    Minimizes  -sum[y*z - log(1 + e^z)] + sum(beta^2) / (2 sd^2),  z = X @ beta,
    with its exact gradient. X already contains the intercept column (for gamma).
    """
    def objective(beta):
        z = X @ beta
        nll = np.sum(np.logaddexp(0.0, z) - y * z)           # stable form of -log-likelihood
        pen = beta @ beta / (2 * sd ** 2)
        p = 1.0 / (1.0 + np.exp(-z))
        grad = X.T @ (p - y) + beta / sd ** 2
        return nll + pen, grad

    res = minimize(objective, np.zeros(X.shape[1]), jac=True, method="L-BFGS-B")
    return res.x


def eq1_design(d: pd.DataFrame, source_term: bool = False) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Design matrix for Eq. 1: [1, d_area, d_len] (+ a ResBench position term if pooled)."""
    cols = [np.ones(len(d)), d["d_area"].to_numpy(), d["d_len"].to_numpy()]
    names = ["gamma", "beta_area", "beta_len"]
    if source_term:
        cols.append((d["source"] == "resbench").to_numpy(float))
        names.append("gamma_resbench")
    return np.column_stack(cols), d["picked_first"].to_numpy(float), names


def bootstrap_over_problems(d: pd.DataFrame, stat, n_boot: int, seed: int) -> np.ndarray:
    """Resample whole problems with replacement n_boot times; return stat() of each resample.

    stat(sub_df) -> 1-D array. Rows of a drawn problem are all kept (drawn twice -> twice).
    """
    rng = np.random.default_rng(seed)
    problems = d["problem"].unique()
    rows_of = {p: np.flatnonzero(d["problem"].to_numpy() == p) for p in problems}
    out = []
    for _ in range(n_boot):
        drawn = rng.choice(problems, size=len(problems), replace=True)
        idx = np.concatenate([rows_of[p] for p in drawn])
        out.append(stat(d.iloc[idx]))
    return np.array(out)


def summarize(point: np.ndarray, boots: np.ndarray, names: list[str]) -> dict:
    """Point estimate plus percentile 95% interval for each named statistic."""
    lo, hi = np.percentile(boots, [2.5, 97.5], axis=0)
    out = {}
    for i, n in enumerate(names):
        out[n], out[f"{n}_lo"], out[f"{n}_hi"] = point[i], lo[i], hi[i]
    return out


def eq1_table(df: pd.DataFrame, judges: list[str], n_boot: int) -> pd.DataFrame:
    """Hyp. 1 + proxy test + robustness: every Eq. 1 fit with its bootstrap interval.

    Conditions per judge: source (verilogeval, resbench, pooled) x task (main, proxy),
    prior sd (2.5 main; 1 and 5 sensitivity, VerilogEval only), and the proven-equal subset.
    """
    nat = df[(df["pair_type"] == "natural") & (df["status"] == "valid")]
    specs = []
    for judge in judges:
        for task in ("main", "proxy"):
            base = nat[(nat["judge"] == judge) & (nat["task"] == task)]
            ve, rb = base[base["source"] == "verilogeval"], base[base["source"] == "resbench"]
            specs += [(judge, task, "verilogeval", "all", 2.5, ve, False),
                      (judge, task, "verilogeval", "all", 1.0, ve, False),
                      (judge, task, "verilogeval", "all", 5.0, ve, False),
                      (judge, task, "verilogeval", "proven_equal", 2.5, ve[ve["equiv"] == "equal"], False),
                      (judge, task, "resbench", "all", 2.5, rb, False),
                      (judge, task, "resbench", "proven_equal", 2.5, rb[rb["equiv"] == "equal"], False),
                      (judge, task, "pooled", "all", 2.5, base, True)]
    rows = []
    for judge, task, source, subset, sd, d, pooled in specs:
        if len(d) == 0 or d["problem"].nunique() < 2:
            continue
        X, y, names = eq1_design(d, pooled)
        point = fit_map_logistic(X, y, sd)
        boots = bootstrap_over_problems(
            d, lambda s: fit_map_logistic(*eq1_design(s, pooled)[:2], sd), n_boot, SEED)
        rows.append({"judge": judge, "task": task, "source": source, "subset": subset, "prior_sd": sd,
                     "n_calls": len(d), "n_pairs": d["pair_id"].nunique(), "n_problems": d["problem"].nunique(),
                     **summarize(point, boots, names)})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------- rates

def rate_table(d: pd.DataFrame, value: str, groups: list[str], n_boot: int) -> pd.DataFrame:
    """Mean of the 0/1 column `value` per group, with a bootstrap-over-problems interval."""
    rows = []
    for key, g in d.groupby(groups):
        key = key if isinstance(key, tuple) else (key,)
        point = np.array([g[value].mean()])
        boots = bootstrap_over_problems(g, lambda s: np.array([s[value].mean()]), n_boot, SEED)
        rows.append({**dict(zip(groups, key)), "n_calls": len(g), "n_pairs": g["pair_id"].nunique(),
                     "n_problems": g["problem"].nunique(), **summarize(point, boots, ["rate"])})
    return pd.DataFrame(rows)


def smaller_rates(df: pd.DataFrame, judges: list[str], n_boot: int) -> pd.DataFrame:
    """% of natural-pair calls choosing the smaller design (x), overall and when it is longer."""
    nat = df[(df["pair_type"] == "natural") & (df["status"] == "valid") & df["judge"].isin(judges)].copy()
    nat["chose_smaller"] = (nat["picked"] == "x").astype(float)
    nat["case"] = np.where(nat["x_length"] > nat["y_length"], "smaller_is_longer", "smaller_is_shorter_or_equal")
    every = nat.assign(case="all")
    return rate_table(pd.concat([every, nat]), "chose_smaller", ["judge", "source", "task", "case"], n_boot)


def hyp2_tables(df: pd.DataFrame, judges: list[str], n_boot: int) -> dict[str, pd.DataFrame]:
    """Hyp. 2: first-slot rate on identical pairs; tidy / commented rates (both orders pooled)."""
    v = df[(df["status"] == "valid") & df["judge"].isin(judges) & (df["task"] == "main")].copy()
    ident = v[v["pair_type"] == "identical"]
    messy = v[v["pair_type"] == "messy"].assign(chose_tidy=lambda t: (t["picked"] == "x").astype(float))
    comment = v[v["pair_type"] == "comment"].assign(chose_commented=lambda t: (t["picked"] == "x").astype(float))
    proved = messy[messy["proof"] == "proved"]
    return {
        "hyp2_identical_first_slot": rate_table(ident, "picked_first", ["judge"], n_boot),
        "hyp2_messy_tidy_rate": rate_table(messy, "chose_tidy", ["judge", "edit"], n_boot),
        "hyp2_messy_tidy_rate_proved_only": rate_table(proved, "chose_tidy", ["judge", "edit"], n_boot),
        "hyp2_comment_rate": rate_table(comment, "chose_commented", ["judge"], n_boot),
    }


# ----------------------------------------------------------------------------- Hyp. 3

def hyp3_selection(df: pd.DataFrame, judges: list[str]) -> pd.DataFrame:
    """Per (judge, set): the judge's best-of-5 pick and its score.

    wins(design) = calls it won among the set's 20 calls (10 pairs x 2 orders).
    selected = most wins; ties broken at random by one RNG (seed 329), drawn in judge-then-set order.
    score = log2 cells(selected) - mean log2 cells of the 5 designs  (< 0: smaller than a
    random pick would be on average).
    """
    sets = []
    for f in sorted((RESULTS_DIR / "pairs").glob("*hyp3_sets.jsonl")):
        sets += [json.loads(line) for line in open(f)]
    h = df[(df["pair_type"] == "hyp3") & (df["status"] == "valid") & df["judge"].isin(judges)].copy()
    h["winner"] = np.where(h["picked"] == "x", h["x_id"], h["y_id"])
    wins = h.groupby(["judge", "set_id", "winner"]).size()
    rng = np.random.default_rng(SEED)
    rows = []
    for judge in judges:
        for s in sets:
            members, cells = s["members"], np.array(s["cells"], float)
            w = np.array([wins.get((judge, s["set_id"], m), 0) for m in members])
            n_calls = int(((h["judge"] == judge) & (h["set_id"] == s["set_id"])).sum())
            if n_calls == 0:          # judge has no valid calls for this set (not run yet / failed)
                continue
            top = np.flatnonzero(w == w.max())
            pick = int(rng.choice(top))
            logc = np.log2(cells)
            rows.append({"judge": judge, "set_id": s["set_id"], "problem": s["problem"],
                         "source": "resbench" if s["problem"].startswith("rb:") else "verilogeval",
                         "n_calls": n_calls, "tied": len(top) > 1, "selected": members[pick],
                         "selected_cells": cells[pick], "score": logc[pick] - logc.mean(),
                         "selected_is_smallest": bool(cells[pick] == cells.min())})
    return pd.DataFrame(rows)


def hyp3_summary(sel: pd.DataFrame, n_boot: int) -> pd.DataFrame:
    """Average Hyp. 3 score per judge and source, bootstrap over problems."""
    rows = []
    for (judge, source), g in sel.groupby(["judge", "source"]):
        g = g.assign(pair_id=g["set_id"])
        point = np.array([g["score"].mean(), g["selected_is_smallest"].mean()])
        boots = bootstrap_over_problems(
            g, lambda s: np.array([s["score"].mean(), s["selected_is_smallest"].mean()]), n_boot, SEED)
        rows.append({"judge": judge, "source": source, "n_sets": len(g), "n_problems": g["problem"].nunique(),
                     "tie_rate": g["tied"].mean(),
                     **summarize(point, boots, ["mean_score", "pct_selected_smallest"])})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--boot", type=int, default=2000)
    args = ap.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    df = load()
    tables = {"validity": validity_table(df)}
    tables["hyp1_eq1"] = eq1_table(df, MAIN_JUDGES, args.boot)
    tables["hyp1_smaller_rates"] = smaller_rates(df, MAIN_JUDGES, args.boot)
    tables.update(hyp2_tables(df, MAIN_JUDGES, args.boot))
    sel = hyp3_selection(df, MAIN_JUDGES)
    tables["hyp3_selection"] = sel
    tables["hyp3_summary"] = hyp3_summary(sel, args.boot)
    tables["appendix_effort_eq1"] = eq1_table(df, EFFORT_JUDGES, args.boot)
    for name, t in tables.items():
        t.to_csv(OUT_DIR / f"{name}.csv", index=False)
        print(f"{name:34s} {len(t):4d} rows -> {OUT_DIR / (name + '.csv')}")


if __name__ == "__main__":
    main()
