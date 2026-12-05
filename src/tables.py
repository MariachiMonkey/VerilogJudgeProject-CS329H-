"""Stage 8b: LaTeX tables for the report, from results/analysis/*.csv and results/pairs/*.csv.

    tab_pairs.tex      pair counts per type and source (data section)
    tab_eq1.tex        Eq. 1 per judge: beta_area, beta_len, gamma with 95% intervals,
                       main and proxy prompt, VerilogEval and ResBench
    tab_position.tex   identical-code first-slot rate and gamma (Hyp. 2 position)
    tab_robust.tex     beta_area on Yosys-proven-equal natural pairs (robustness)
    tab_effort.tex     appendix: GPT judges at effort medium vs high

Tables use booktabs (loaded in the report preamble). An asterisk marks a 95% interval
that excludes 0.

Usage: python -m src.tables
"""
from __future__ import annotations

import pandas as pd

from .analysis import MAIN_JUDGES, OUT_DIR as ANALYSIS_DIR
from .common import RESULTS_DIR
from .figures import LABEL

TAB_DIR = RESULTS_DIR / "tables"


def ci(r, k: str, pct: bool = False) -> str:
    """'est [lo, hi]' with an asterisk when the interval excludes 0 (or 50% for rates)."""
    est, lo, hi = r[k], r[f"{k}_lo"], r[f"{k}_hi"]
    if pct:
        star = "$^*$" if (lo > 0.5 or hi < 0.5) else ""
        return f"{est:.0%} [{lo:.0%}, {hi:.0%}]{star}".replace("%", r"\%")
    star = "$^*$" if (lo > 0 or hi < 0) else ""
    return f"${est:+.2f}$ [${lo:+.2f}$, ${hi:+.2f}$]{star}"


def write(name: str, body: str) -> None:
    TAB_DIR.mkdir(parents=True, exist_ok=True)
    (TAB_DIR / f"{name}.tex").write_text(body)
    print(f"{name}.tex")


def tab_pairs() -> None:
    """Table: pairs judged per type and source."""
    p = RESULTS_DIR / "pairs"
    read = lambda f: pd.read_csv(p / f)
    nat, rbn = read("natural.csv"), read("resbench_natural.csv")
    rows = [
        ("Natural (area differs)", f"{len(nat)} / {nat.problem.nunique()}", f"{len(rbn)} / {rbn.problem.nunique()}"),
        (r"\quad smaller design is longer", str((nat.x_length > nat.y_length).sum()), str((rbn.x_length > rbn.y_length).sum())),
        (r"\quad Yosys-proven equal", str((nat.equiv == "equal").sum()), str((rbn.equiv == "equal").sum())),
        ("Identical (same code twice)", str(len(read("identical.csv"))), "--"),
        ("Messy (style edits, equal cells)", f"{len(read('messy.csv'))} / {read('messy.csv').problem.nunique()}", "--"),
        ("Comment (with vs.\\ without)", str(len(read("comment.csv"))), "--"),
        ("Best-of-5 sets (Hyp.~3)",
         f"{len(pd.read_json(p / 'hyp3_sets.jsonl', lines=True))}",
         f"{len(pd.read_json(p / 'resbench_hyp3_sets.jsonl', lines=True))}"),
    ]
    body = "\\begin{tabular}{lrr}\n\\toprule\nPair type & VerilogEval & ResBench \\\\\n\\midrule\n"
    body += "".join(f"{a} & {b} & {c} \\\\\n" for a, b, c in rows)
    body += "\\bottomrule\n\\end{tabular}\n% Natural/messy cells: pairs / problems.\n"
    write("tab_pairs", body)


# Prompt names as the report uses them; "proxy" is the code's name for the hardware prompt.
PROMPT = {"main": "main", "proxy": "hardware"}


def tab_eq1() -> None:
    """Table: beta_area per judge, prompt and source (Eq. 1)."""
    e = pd.read_csv(ANALYSIS_DIR / "hyp1_eq1.csv")
    e = e[(e.subset == "all") & (e.prior_sd == 2.5)]
    body = ("\\begin{tabular}{llll}\n\\toprule\n"
            "Judge & Prompt & VerilogEval $\\beta_{\\text{area}}$ & ResBench $\\beta_{\\text{area}}$ \\\\\n\\midrule\n")
    for j in MAIN_JUDGES:
        for task, name in (("main", "main"), ("proxy", "hardware")):
            ve = e[(e.judge == j) & (e.task == task) & (e.source == "verilogeval")].iloc[0]
            rb = e[(e.judge == j) & (e.task == task) & (e.source == "resbench")].iloc[0]
            body += f"{LABEL[j] if task == 'main' else ''} & {name} & {ci(ve, 'beta_area')} & {ci(rb, 'beta_area')} \\\\\n"
    body += "\\bottomrule\n\\end{tabular}\n"
    write("tab_eq1", body)
    # Full coefficient table (appendix): beta_len and gamma too.
    body = ("\\begin{tabular}{lllll}\n\\toprule\nSource & Judge & Prompt & $\\beta_{\\text{len}}$ & $\\gamma$ \\\\\n\\midrule\n")
    for src in ("verilogeval", "resbench"):
        for j in MAIN_JUDGES:
            for task in ("main", "proxy"):
                r = e[(e.judge == j) & (e.task == task) & (e.source == src)].iloc[0]
                body += f"{'VerilogEval' if src == 'verilogeval' else 'ResBench'} & {LABEL[j]} & {PROMPT[task]} & {ci(r, 'beta_len')} & {ci(r, 'gamma')} \\\\\n"
    body += "\\bottomrule\n\\end{tabular}\n"
    write("tab_eq1_full", body)


def tab_position() -> None:
    """Table: slot-A rate on identical pairs and gamma on natural pairs."""
    i = pd.read_csv(ANALYSIS_DIR / "hyp2_identical_first_slot.csv")
    e = pd.read_csv(ANALYSIS_DIR / "hyp1_eq1.csv")
    e = e[(e.subset == "all") & (e.prior_sd == 2.5) & (e.task == "main") & (e.source == "verilogeval")]
    body = ("\\begin{tabular}{lll}\n\\toprule\n"
            "Judge & Identical code: picks slot A & Natural pairs: $\\gamma$ \\\\\n\\midrule\n")
    for j in MAIN_JUDGES:
        body += f"{LABEL[j]} & {ci(i[i.judge == j].iloc[0], 'rate', pct=True)} & {ci(e[e.judge == j].iloc[0], 'gamma')} \\\\\n"
    body += "\\bottomrule\n\\end{tabular}\n"
    write("tab_position", body)


def tab_robust() -> None:
    """Table: beta_area on all VerilogEval natural pairs vs the proven-equal subset."""
    e = pd.read_csv(ANALYSIS_DIR / "hyp1_eq1.csv")
    e = e[(e.source == "verilogeval") & (e.prior_sd == 2.5)]
    body = ("\\begin{tabular}{llll}\n\\toprule\n"
            "Judge & Prompt & All natural pairs & Proven-equal pairs \\\\\n\\midrule\n")
    for j in MAIN_JUDGES:
        for task in ("main", "proxy"):
            a = e[(e.judge == j) & (e.task == task) & (e.subset == "all")].iloc[0]
            p = e[(e.judge == j) & (e.task == task) & (e.subset == "proven_equal")].iloc[0]
            body += f"{LABEL[j] if task == 'main' else ''} & {PROMPT[task]} & {ci(a, 'beta_area')} & {ci(p, 'beta_area')} \\\\\n"
    body += "\\bottomrule\n\\end{tabular}\n"
    write("tab_robust", body)


def tab_effort() -> None:
    """Table: GPT judges at medium vs high reasoning effort."""
    e = pd.read_csv(ANALYSIS_DIR / "hyp1_eq1.csv")
    h = pd.read_csv(ANALYSIS_DIR / "appendix_effort_eq1.csv")
    sel = lambda d: d[(d.source == "verilogeval") & (d.subset == "all") & (d.prior_sd == 2.5)]
    e, h = sel(e), sel(h)
    body = ("\\begin{tabular}{llll}\n\\toprule\nJudge & Prompt & Effort medium & Effort high \\\\\n\\midrule\n")
    for j in ("gpt-6.2-astra", "gpt-6.2-sol"):
        for task in ("main", "proxy"):
            m = e[(e.judge == j) & (e.task == task)].iloc[0]
            hi = h[(h.judge == f"{j}-high") & (h.task == task)].iloc[0]
            body += f"{LABEL[j] if task == 'main' else ''} & {PROMPT[task]} & {ci(m, 'beta_area')} & {ci(hi, 'beta_area')} \\\\\n"
    body += "\\bottomrule\n\\end{tabular}\n"
    write("tab_effort", body)


def main() -> None:
    tab_pairs()
    tab_eq1()
    tab_position()
    tab_robust()
    tab_effort()
    print(f"tables -> {TAB_DIR}")


if __name__ == "__main__":
    main()
