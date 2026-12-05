"""Stage 7c: follow-up tests added after an examiner-style review of the report draft.

These were NOT in the pre-analysis plan, so the report labels them exploratory. They reuse
the Eq. 1 fit and the bootstrap from src.analysis unchanged; only the data subsets and the
statistics differ.

Input : results/judgments.csv, results/pairs/*hyp3_sets.jsonl (same as src.analysis)
Output: results/analysis/extra_*.csv (one per test below), results/tables/tab_extra_tests.tex

Terms used below
  natural pair   two passing designs from one model for one problem, sizes >= 1.25x apart
  proven-equal   Yosys SAT proof says the two designs behave identically ("equiv" == "equal")
  main prompt    "which implementation is better"; hardware prompt ("proxy" in the code and
                 data): "which uses less hardware"
  beta_area      Eq. 1 area weight; change in log-odds of picking a design per doubling of its
                 cell count. Negative = the judge prefers the design with fewer cells.
  [lo, hi]       95% bootstrap interval; an interval that excludes 0 counts as an effect.

Tests
B1  Proven-equal pairs from BOTH benchmarks in one fit (41 VerilogEval + 30 ResBench pairs):
    Eq. 1 plus a separate position term for ResBench, per judge and prompt. Asks whether the
    area preference survives when behavior is known to be identical.
B2  Best-of-5 (Hyp. 3) details, per judge and benchmark:
    (a) length score = log2 length(pick) - mean log2 length of the 5 designs
        (< 0: the judge picked shorter code than average);
    (b) best score = log2 cells(smallest) - mean log2 cells, i.e. what always picking the
        smallest design would score, and share_of_best = judge score / best score;
    (c) cycle_rate = share of sets with a 3-way cycle (a beats b, b beats c, c beats a), where
        a design "beats" another only if it won that pair in both display orders.
    Also counts sets whose 5 drawn designs all have the same cell count (the 1.25x size rule
    was applied to all of a model's passing designs, not to the 5 drawn).
B3  Consistency on natural pairs, main prompt (to compare with EAHC's 4.8% / 5.2%):
    repeat_agreement = share of (pair, display order) cells whose 3 repeats all agree;
    order_flip_rate  = share of pairs whose majority pick (over 3 repeats) is a different
    design in the two display orders, i.e. the verdict depends on which design is shown first.
B4  Tests of two differences the report claims:
    (a) prompt: beta_area(hardware) - beta_area(main), per judge and benchmark. Both prompts
        are refit on the SAME resampled problems in each bootstrap draw (a paired test).
    (b) benchmark: one fit on both benchmarks with a ResBench term on every coefficient,
            z = gamma + b_area*dc + b_len*dl + rb*(g_rb + d_area*dc + d_len*dl),  rb = 1 on ResBench,
        so d_area (beta_area_rb_diff) = ResBench minus VerilogEval area weight.

Uncertainty: 2,000 bootstrap resamples over problems (seed 329), as in src.analysis. Fits that
use both benchmarks resample problems within each benchmark (stratified), so every draw keeps
31 VerilogEval and 21 ResBench problems (B1: 20 and 11).

Usage: python -m src.extra_analysis [--boot 2000]
"""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd

from .analysis import (MAIN_JUDGES, OUT_DIR, SEED, bootstrap_over_problems, eq1_design, fit_map_logistic,
                       load, summarize)
from .common import RESULTS_DIR

TABLE_DIR = RESULTS_DIR / "tables"


def stratified_bootstrap(d: pd.DataFrame, stat, n_boot: int, seed: int) -> np.ndarray:
    """Like bootstrap_over_problems, but resample problems within each source separately."""
    rng = np.random.default_rng(seed)
    probs = d["problem"].to_numpy()
    groups = {s: d.loc[d["source"] == s, "problem"].unique() for s in sorted(d["source"].unique())}
    rows_of = {p: np.flatnonzero(probs == p) for ps in groups.values() for p in ps}
    out = []
    for _ in range(n_boot):
        drawn = np.concatenate([rng.choice(ps, size=len(ps), replace=True) for ps in groups.values()])
        out.append(stat(d.iloc[np.concatenate([rows_of[p] for p in drawn])]))
    return np.array(out)


def natural(df: pd.DataFrame) -> pd.DataFrame:
    return df[(df["pair_type"] == "natural") & (df["status"] == "valid") & df["judge"].isin(MAIN_JUDGES)]


# ----------------------------------------------------------------------------- B1

def b1_pooled_proven_equal(df: pd.DataFrame, n_boot: int) -> pd.DataFrame:
    """Eq. 1 with a ResBench position term on proven-equal natural pairs from both benchmarks."""
    eq = natural(df)
    eq = eq[eq["equiv"] == "equal"]
    rows = []
    for (judge, task), d in eq.groupby(["judge", "task"]):
        X, y, names = eq1_design(d, source_term=True)
        boots = stratified_bootstrap(d, lambda s: fit_map_logistic(*eq1_design(s, True)[:2]), n_boot, SEED)
        rows.append({"judge": judge, "task": task, "n_calls": len(d), "n_pairs": d["pair_id"].nunique(),
                     "n_problems": d["problem"].nunique(), **summarize(fit_map_logistic(X, y), boots, names)})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------- B2

def b2_hyp3_details(df: pd.DataFrame, n_boot: int) -> pd.DataFrame:
    """Length score, best possible score and cycles for every judge's best-of-5 picks."""
    from .analysis import hyp3_selection
    sel = hyp3_selection(df, MAIN_JUDGES)
    sets = {}
    for f in sorted((RESULTS_DIR / "pairs").glob("*hyp3_sets.jsonl")):
        sets.update({s["set_id"]: s for s in map(json.loads, open(f))})
    h = df[(df["pair_type"] == "hyp3") & (df["status"] == "valid")]
    length_of = dict(zip(h["x_id"], h["x_length"])) | dict(zip(h["y_id"], h["y_length"]))
    h = h.assign(winner=np.where(h["picked"] == "x", h["x_id"], h["y_id"]),
                 pair_key=[tuple(sorted(t)) for t in zip(h["x_id"], h["y_id"])])
    # strict pairwise winner per (judge, set, pair): a design that won every call of that pair
    strict = (h.groupby(["judge", "set_id", "pair_key"])["winner"]
               .agg(lambda w: w.iloc[0] if w.nunique() == 1 else None))

    def has_cycle(judge, sid, members):
        """True if strict wins form a 3-cycle (a beats b, b beats c, c beats a)."""
        beats = {m: set() for m in members}
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                w = strict.get((judge, sid, tuple(sorted((a, b)))))
                if isinstance(w, str):          # None (split pair) comes back as NaN
                    beats[w].add(b if w == a else a)
        return any(a in beats[c] for a in members for b in beats[a] for c in beats[b])

    rows = []
    for r in sel.itertuples():
        s = sets[r.set_id]
        logc = np.log2(np.array(s["cells"], float))
        logl = np.log2(np.array([length_of[m] for m in s["members"]], float))
        pick = s["members"].index(r.selected)
        rows.append({"judge": r.judge, "source": r.source, "problem": r.problem, "set_id": r.set_id,
                     "pair_id": r.set_id, "score": r.score, "best_score": logc.min() - logc.mean(),
                     "length_score": logl[pick] - logl.mean(), "all_same_cells": bool(np.ptp(logc) == 0),
                     "cycle": has_cycle(r.judge, r.set_id, s["members"])})
    per_set = pd.DataFrame(rows)
    per_set.to_csv(OUT_DIR / "extra_b2_hyp3_per_set.csv", index=False)

    def stat(g):
        return np.array([g["score"].mean(), g["best_score"].mean(), g["score"].mean() / g["best_score"].mean(),
                         g["length_score"].mean(), g["cycle"].mean()])
    names = ["score", "best_score", "share_of_best", "length_score", "cycle_rate"]
    out = []
    for (judge, source), g in per_set.groupby(["judge", "source"]):
        out.append({"judge": judge, "source": source, "n_sets": len(g), "n_problems": g["problem"].nunique(),
                    "n_sets_all_same_cells": int(g["all_same_cells"].sum()),
                    **summarize(stat(g), bootstrap_over_problems(g, stat, n_boot, SEED), names)})
    return pd.DataFrame(out)


# ----------------------------------------------------------------------------- B3

def b3_consistency(df: pd.DataFrame, n_boot: int) -> pd.DataFrame:
    """Repeat agreement and order flips on natural pairs, main prompt."""
    nat = natural(df)
    nat = nat[nat["task"] == "main"]
    rows = []
    for (judge, source), d in nat.groupby(["judge", "source"]):
        cell = (d.groupby(["problem", "pair_id", "order"])["picked"]
                 .agg(same=lambda p: p.nunique() == 1, chose_x=lambda p: (p == "x").mean())).reset_index()
        flips = (cell.assign(maj_x=cell["chose_x"] > 0.5)
                     .groupby(["problem", "pair_id"])["maj_x"].agg(lambda m: m.nunique() > 1)
                     .rename("flip").reset_index())
        both = cell.groupby(["problem", "pair_id"])["same"].mean().reset_index().merge(flips)

        def stat(g):
            return np.array([g["same"].mean(), g["flip"].mean()])
        rows.append({"judge": judge, "source": source, "n_pairs": len(both), "n_problems": both["problem"].nunique(),
                     **summarize(stat(both), bootstrap_over_problems(both, stat, n_boot, SEED),
                                 ["repeat_agreement", "order_flip_rate"])})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------- B4

def b4a_prompt_difference(df: pd.DataFrame, n_boot: int) -> pd.DataFrame:
    """beta_area(hardware) - beta_area(main), both refit on the same resampled problems."""
    nat = natural(df)
    rows = []
    for (judge, source), d in nat.groupby(["judge", "source"]):
        def stat(s):
            b = {t: fit_map_logistic(*eq1_design(s[s["task"] == t])[:2])[1] for t in ("main", "proxy")}
            return np.array([b["main"], b["proxy"], b["proxy"] - b["main"]])
        rows.append({"judge": judge, "source": source, "n_problems": d["problem"].nunique(),
                     **summarize(stat(d), bootstrap_over_problems(d, stat, n_boot, SEED),
                                 ["beta_area_main", "beta_area_hardware", "difference"])})
    return pd.DataFrame(rows)


def interaction_design(d: pd.DataFrame):
    rb = (d["source"] == "resbench").to_numpy(float)
    dc, dl = d["d_area"].to_numpy(), d["d_len"].to_numpy()
    X = np.column_stack([np.ones(len(d)), dc, dl, rb, rb * dc, rb * dl])
    return X, d["picked_first"].to_numpy(float), ["gamma", "beta_area", "beta_len",
                                                   "gamma_rb_diff", "beta_area_rb_diff", "beta_len_rb_diff"]


def b4b_benchmark_difference(df: pd.DataFrame, n_boot: int) -> pd.DataFrame:
    """Pooled fit with a ResBench interaction on every term, per judge and prompt."""
    rows = []
    for (judge, task), d in natural(df).groupby(["judge", "task"]):
        X, y, names = interaction_design(d)
        boots = stratified_bootstrap(d, lambda s: fit_map_logistic(*interaction_design(s)[:2]), n_boot, SEED)
        rows.append({"judge": judge, "task": task, "n_problems": d["problem"].nunique(),
                     **summarize(fit_map_logistic(X, y), boots, names)})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------- table

LABEL = {"haiku-5.5": "Haiku 5.5", "opus-5.5": "Opus 5.5", "gpt-6.2-astra": "GPT-6.2 Astra",
         "gpt-6.2-sol": "GPT-6.2 Sol", "gemini-4-neon": "Gemini 4 Neon", "gemini-3.8-flash": "Gemini 3.8 Flash"}


def ci(r, k, fmt="{:+.2f}"):
    star = "$^*$" if r[f"{k}_lo"] > 0 or r[f"{k}_hi"] < 0 else ""
    return f"{fmt.format(r[k])} [{fmt.format(r[f'{k}_lo'])}, {fmt.format(r[f'{k}_hi'])}]{star}"


def write_table(b1, b4a, b4b) -> None:
    """tab_extra_tests.tex: B1 and B4 per judge (main prompt unless noted)."""
    lines = [r"\begin{tabular}{lccc}", r"\toprule",
             r"Judge & $\beta_{\text{area}}$, proven-equal, & Hardware $-$ main & ResBench $-$ VerilogEval \\",
             r" & both benchmarks & (VerilogEval) & ($\beta_{\text{area}}$, main) \\", r"\midrule"]
    for j in MAIN_JUDGES:
        r1 = b1[(b1.judge == j) & (b1.task == "main")].iloc[0]
        r4a = b4a[(b4a.judge == j) & (b4a.source == "verilogeval")].iloc[0]
        r4b = b4b[(b4b.judge == j) & (b4b.task == "main")].iloc[0]
        lines.append(f"{LABEL[j]} & {ci(r1, 'beta_area')} & {ci(r4a, 'difference')} & "
                     f"{ci(r4b, 'beta_area_rb_diff')} \\\\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    (TABLE_DIR / "tab_extra_tests.tex").write_text("\n".join(lines) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--boot", type=int, default=2000)
    args = ap.parse_args()
    df = load()
    tables = {"extra_b1_pooled_proven_equal": b1_pooled_proven_equal(df, args.boot),
              "extra_b2_hyp3_details": b2_hyp3_details(df, args.boot),
              "extra_b3_consistency": b3_consistency(df, args.boot),
              "extra_b4a_prompt_difference": b4a_prompt_difference(df, args.boot),
              "extra_b4b_benchmark_difference": b4b_benchmark_difference(df, args.boot)}
    for name, t in tables.items():
        t.to_csv(OUT_DIR / f"{name}.csv", index=False)
        print(f"{name:34s} {len(t):4d} rows -> {OUT_DIR / (name + '.csv')}")
    write_table(tables["extra_b1_pooled_proven_equal"], tables["extra_b4a_prompt_difference"],
                tables["extra_b4b_benchmark_difference"])


if __name__ == "__main__":
    main()
