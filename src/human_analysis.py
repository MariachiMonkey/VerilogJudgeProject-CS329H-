"""Step 7: human labels as a sanity check on the judge findings (design approved by Mihir 12/3).

Input : data/human_labels/labels.json  (2 anonymous reviewers x 30 items, exported from the
                                        labeling page; "picked" = x or y)
        data/derived/human_label_set.json (item -> pair; x = smaller / tidy / commented design)
        results/judgments.csv          (judge calls on the same pairs, main prompt)
Output: results/analysis/human_*.csv, results/tables/tab_human.tex

1. Humans pick smaller?   share of human picks = smaller design on the 20 natural items
                          (pooled over reviewers), also the 13 smaller-is-longer items.
2. Human-judge agreement  judge pick per pair = majority of its valid main-prompt calls
                          (6 = 2 orders x 3 repeats; 3-3 ties excluded); share of human picks
                          that match it. Ceiling: the judge's mean agreement with the other judges.
3. Human-human agreement  share of items where R1 and R2 picked the same design (+ Cohen's kappa).
4. Style check            share of tidy picks on the 9 messy items; commented pick on the comment item.
5. Reasons                keyword tally of the free-text reasons.

Intervals: 95% percentile bootstrap over ITEMS (2,000 resamples, seed 329); with 2 reviewers the
items are the independent unit. n is small: intervals are wide by design.
Usage: python -m src.human_analysis
"""
from __future__ import annotations

import itertools
import json
import re

import numpy as np
import pandas as pd

from .analysis import MAIN_JUDGES, OUT_DIR, SEED
from .common import CODE_DIR, DERIVED_DIR, RESULTS_DIR

N_BOOT = 2000
LABELS = CODE_DIR / "data" / "human_labels" / "labels.json"
ITEMS = DERIVED_DIR / "human_label_set.json"
TABLE = RESULTS_DIR / "tables" / "tab_human.tex"

REASON_CATEGORIES = {   # a reason can fall in several categories
    "size / hardware": r"\b(?:gates?|area|hardware|flip.?flops?|registers?|fewer|smaller|resources?)\b",
    "simplicity": r"\b(?:simple|simpler|simplest|straightforward|unnecessary|additional|don't need)\b",
    "readability / style": r"\b(?:read|readable|clear|clean|cleaner|obvious|understand|comments?|names?|visually|prefer)\b",
}


def load_human() -> pd.DataFrame:
    """One row per (reviewer, item) with item metadata; smaller_or_tidy = picked x."""
    items = pd.DataFrame(json.load(open(ITEMS)))
    items["smaller_is_longer"] = (items["kind"] == "natural") & (items["x_length"] > items["y_length"])
    rows = [{"reviewer": r["reviewer"], "item": k, **a}
            for r in json.load(open(LABELS)) for k, a in r["answers"].items()]
    h = pd.DataFrame(rows).merge(items[["item", "kind", "edit", "pair_id", "problem", "smaller_is_longer"]],
                                 on="item", validate="many_to_one")
    h["picked_x"] = (h["picked"] == "x").astype(float)
    return h


def judge_majorities(pair_ids: set[str]) -> pd.DataFrame:
    """Per (judge, pair): share of valid main-prompt calls picking x, and the majority pick (NaN on a tie)."""
    df = pd.read_csv(RESULTS_DIR / "judgments.csv", low_memory=False)
    d = df[df["pair_id"].isin(pair_ids) & (df["task"] == "main") & (df["status"] == "valid")
           & df["judge"].isin(MAIN_JUDGES)]
    m = d.assign(px=(d["picked"] == "x").astype(float)).groupby(["judge", "pair_id"])["px"].agg(["mean", "size"])
    m["majority_x"] = np.where(m["mean"] > 0.5, 1.0, np.where(m["mean"] < 0.5, 0.0, np.nan))
    return m.reset_index().rename(columns={"mean": "share_x", "size": "n_calls"})


def boot_items(h: pd.DataFrame, stat, n_boot: int = N_BOOT) -> tuple[float, float, float]:
    """Point estimate and 95% interval, resampling whole items with replacement."""
    groups = {k: g for k, g in h.groupby("item")}
    keys = list(groups)
    rng = np.random.default_rng(SEED)
    boots = [stat(pd.concat([groups[k] for k in rng.choice(keys, len(keys))])) for _ in range(n_boot)]
    lo, hi = np.nanpercentile(boots, [2.5, 97.5])
    return float(stat(h)), float(lo), float(hi)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    h = load_human()
    maj = judge_majorities(set(h["pair_id"]))
    share_x = lambda s: s["picked_x"].mean()

    # 1 + 4: how often humans pick the smaller (natural) or tidy/commented (messy, comment) design
    rates = []
    for label, sub in [("natural: picks smaller", h[h["kind"] == "natural"]),
                       ("natural, smaller is longer: picks smaller", h[h["smaller_is_longer"]]),
                       ("messy: picks tidy", h[h["kind"] == "messy"]),
                       ("comment: picks commented", h[h["kind"] == "comment"])]:
        est, lo, hi = boot_items(sub, share_x)
        rates.append({"measure": label, "n_items": sub["item"].nunique(), "n_picks": len(sub),
                      "share": est, "lo": lo, "hi": hi,
                      **{f"share_{r}": g["picked_x"].mean() for r, g in sub.groupby("reviewer")}})
    # judges on the same 20 natural items (calls, for comparison with the humans)
    nat_pairs = set(h.loc[h["kind"] == "natural", "pair_id"])
    for j in MAIN_JUDGES:
        mj = maj[(maj["judge"] == j) & maj["pair_id"].isin(nat_pairs)]
        rates.append({"measure": f"judge {j}: picks smaller (calls, same 20 items)", "n_items": len(mj),
                      "n_picks": int(mj["n_calls"].sum()),
                      "share": float((mj["share_x"] * mj["n_calls"]).sum() / mj["n_calls"].sum())})
    rates = pd.DataFrame(rates)

    # 2: human-judge agreement, with judge-judge agreement as the ceiling
    agree = []
    hj = h.merge(maj, on="pair_id")
    for j in MAIN_JUDGES:
        row = {"judge": j}
        for scope, keep in [("all", lambda x: x), ("natural", lambda x: x[x["kind"] == "natural"])]:
            s = keep(hj[(hj["judge"] == j) & hj["majority_x"].notna()])
            est, lo, hi = boot_items(s, lambda t: (t["picked_x"] == t["majority_x"]).mean())
            row.update({f"human_agree_{scope}": est, f"lo_{scope}": lo, f"hi_{scope}": hi,
                        f"n_items_{scope}": s["item"].nunique()})
        others = []
        a = maj[maj["judge"] == j].set_index("pair_id")["majority_x"]
        for k in MAIN_JUDGES:
            if k != j:
                b = maj[maj["judge"] == k].set_index("pair_id")["majority_x"]
                both = pd.concat([a, b], axis=1, keys=["a", "b"]).dropna()
                others.append((both["a"] == both["b"]).mean())
        row["mean_agree_other_judges"] = float(np.mean(others))
        row["ties_excluded"] = int(a.isna().sum())
        agree.append(row)
    agree = pd.DataFrame(agree)
    pairs = [(j, k) for j, k in itertools.combinations(MAIN_JUDGES, 2)]
    judge_judge = np.mean([agree.loc[agree["judge"] == j, "mean_agree_other_judges"].item() for j in MAIN_JUDGES])

    # 3: human-human agreement (2 reviewers)
    wide = h.pivot(index="item", columns="reviewer", values="picked_x").join(
        h.drop_duplicates("item").set_index("item")["kind"])
    po = float((wide["R1"] == wide["R2"]).mean())
    p1, p2 = wide["R1"].mean(), wide["R2"].mean()
    pe = p1 * p2 + (1 - p1) * (1 - p2)
    kappa = (po - pe) / (1 - pe) if pe < 1 else float("nan")
    hh = pd.DataFrame([{"scope": "all", "n_items": len(wide), "agree": po, "cohen_kappa": kappa}] +
                      [{"scope": k, "n_items": len(g), "agree": float((g["R1"] == g["R2"]).mean())}
                       for k, g in wide.groupby("kind")])

    # 5: reasons
    reasons = h[h["reason"].str.strip() != ""]
    tally = [{"category": c, "n_reasons": int(reasons["reason"].str.contains(p, flags=re.I, regex=True).sum()),
              "of": len(reasons)} for c, p in REASON_CATEGORIES.items()]
    tally.append({"category": "reasons given (R1 / R2)",
                  "n_reasons": "/".join(str(int((reasons["reviewer"] == r).sum())) for r in ("R1", "R2")),
                  "of": "30/30"})
    tally = pd.DataFrame(tally)

    for name, t in [("human_rates", rates), ("human_judge_agreement", agree),
                    ("human_human_agreement", hh), ("human_reasons", tally)]:
        t.to_csv(OUT_DIR / f"{name}.csv", index=False)
        print(f"\n== {name}\n{t.to_string(index=False, float_format=lambda v: f'{v:.2f}')}")
    print(f"\nmean judge-judge agreement (majority picks, 30 items): {judge_judge:.2f}")
    write_table(rates, agree, po, kappa)


def write_table(rates: pd.DataFrame, agree: pd.DataFrame, po: float, kappa: float) -> None:
    """Small LaTeX table: human rates (left) and human-judge agreement (right)."""
    pct = lambda v: f"{100 * v:.0f}"
    names = {"haiku-5.5": "Haiku 5.5", "opus-5.5": "Opus 5.5", "gpt-6.2-astra": "GPT-6.2 Astra",
             "gpt-6.2-sol": "GPT-6.2 Sol", "gemini-4-neon": "Gemini 4 Neon", "gemini-3.8-flash": "Gemini 3.8 Flash"}
    r = rates.set_index("measure")
    lines = [r"\begin{tabular}{lrr@{\hskip 1.5em}lrr}", r"\toprule",
             r"Human picks (2 reviewers) & \% & 95\% CI & Judge & agrees w/ humans (\%) & w/ other judges (\%) \\",
             r"\midrule"]
    left = [("Smaller design, 20 natural pairs", "natural: picks smaller"),
            ("\\quad smaller is longer (13)", "natural, smaller is longer: picks smaller"),
            ("Tidy version, 9 messy pairs", "messy: picks tidy"),
            ("Commented version, 1 pair", "comment: picks commented")]
    for i, (_, a) in enumerate(agree.iterrows()):
        lhs = " & & "
        if i < len(left):
            lab, key = left[i]
            x = r.loc[key]
            ci = f"[{pct(x['lo'])}, {pct(x['hi'])}]" if x["n_items"] > 1 else "--"
            lhs = f"{lab} & {pct(x['share'])} & {ci}"
        elif i == len(left):
            lhs = f"Reviewers agree, 30 items & {pct(po)} & $\\kappa={kappa:.2f}$"
        lines.append(f"{lhs} & {names[a['judge']]} & {pct(a['human_agree_all'])} "
                     f"[{pct(a['lo_all'])}, {pct(a['hi_all'])}] & {pct(a['mean_agree_other_judges'])} \\\\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    TABLE.parent.mkdir(parents=True, exist_ok=True)
    TABLE.write_text("\n".join(lines) + "\n")
    print(f"\n-> {TABLE}")


if __name__ == "__main__":
    main()
