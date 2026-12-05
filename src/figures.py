"""Stage 8: report figures from results/analysis/*.csv (run src.analysis first).

    fig1_area_coefficients.pdf   Hyp. 1 + proxy: beta_area per judge, main vs proxy prompt,
                                 VerilogEval and ResBench panels (95% bootstrap intervals)
    fig2_style_heatmap.pdf       Hyp. 2: % of calls choosing the tidy (or commented) version,
                                 per edit x judge; 50% = no preference
    fig3_hyp3_scores.pdf         Hyp. 3: mean log2-cell score of the judge's best-of-5 pick
                                 (< 0 = smaller than a random pick), per judge and source

Blue and orange mark the two prompts because the pair stays distinguishable under common
color blindness. Orange has low contrast on white, so every series also has a legend entry.
The heatmap runs red to gray to blue, with gray at 50% (no preference).

Usage: python -m src.figures
"""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

from .analysis import MAIN_JUDGES, OUT_DIR as ANALYSIS_DIR  # noqa: E402
from .common import RESULTS_DIR  # noqa: E402

FIG_DIR = RESULTS_DIR / "figures"
BLUE, ORANGE = "#257de0", "#f47230"
INK, INK2, GRID = "#1f1f1f", "#6b6b6b", "#e6e6e6"
LABEL = {"haiku-5.5": "Haiku 5.5", "opus-5.5": "Opus 5.5", "gpt-6.2-astra": "GPT-6.2 Astra",
         "gpt-6.2-sol": "GPT-6.2 Sol", "gemini-4-neon": "Gemini 4 Neon", "gemini-3.8-flash": "Gemini 3.8 Flash"}
EDIT_LABEL = {"E1_generic_names": "Generic names", "E2_extra_wires": "Extra wires",
              "E3_redundant_branch": "Redundant branch", "E5_magic_numbers": "Magic numbers",
              "E6_cram_format": "Crammed format", "E7_ports_1995": "Verilog-1995 ports",
              "E8_case_to_if": "case -> if chain", "E9_bit_blast": "Bit-blasted",
              "BUNDLE": "All edits (bundle)", "COMMENT": "Comments kept*"}

plt.rcParams.update({
    "font.size": 8, "axes.titlesize": 8.5, "axes.labelsize": 8, "xtick.labelsize": 7.5,
    "ytick.labelsize": 7.5, "legend.fontsize": 7.5, "axes.edgecolor": INK2, "axes.labelcolor": INK,
    "xtick.color": INK2, "ytick.color": INK, "text.color": INK, "font.family": "DejaVu Sans",
    "pdf.fonttype": 42, "axes.spines.top": False, "axes.spines.right": False,
})


def _interval_rows(ax, t: pd.DataFrame, key: str, judges: list[str], offset: float, color: str, label: str):
    """Dot + 95% interval line for each judge, nudged vertically by `offset`."""
    for i, j in enumerate(judges):
        r = t[t["judge"] == j]
        if r.empty:
            continue
        r = r.iloc[0]
        y = i + offset
        ax.plot([r[f"{key}_lo"], r[f"{key}_hi"]], [y, y], color=color, lw=1.6, solid_capstyle="round", zorder=2)
        ax.plot(r[key], y, "o", ms=5, color=color, mec="white", mew=1.2, zorder=3,
                label=label if i == 0 else None)


def fig1_area(eq: pd.DataFrame) -> None:
    """Fig. 1: beta_area per judge with 95% intervals, main vs proxy prompt, one panel per source."""
    sel = eq[(eq["subset"] == "all") & (eq["prior_sd"] == 2.5)]
    judges = MAIN_JUDGES
    fig, axes = plt.subplots(1, 2, figsize=(5.5, 2.5), sharey=True)
    for ax, (src, name) in zip(axes, [("verilogeval", "VerilogEval"), ("resbench", "ResBench")]):
        s = sel[sel["source"] == src]
        title = f"{name} ({int(s['n_problems'].max())} problems)"
        ax.axvline(0, color=INK2, lw=0.8, zorder=1)
        ax.grid(axis="x", color=GRID, lw=0.6, zorder=0)
        _interval_rows(ax, s[s["task"] == "main"], "beta_area", judges, -0.17, BLUE, "Main prompt (\"better\")")
        _interval_rows(ax, s[s["task"] == "proxy"], "beta_area", judges, +0.17, ORANGE, "Hardware prompt (\"less hardware\")")
        ax.set_title(title, loc="left", color=INK)
    axes[0].set_yticks(range(len(judges)), [LABEL[j] for j in judges])
    axes[0].invert_yaxis()
    fig.supxlabel(r"$\beta_{\mathrm{area}}$: change in log-odds per doubling of cells  (< 0 = prefers the smaller design)",
                  fontsize=7.5, y=0.02)
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=2, frameon=False, bbox_to_anchor=(0.55, 1.04))
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    fig.savefig(FIG_DIR / "fig1_area_coefficients.pdf", bbox_inches="tight", metadata={"CreationDate": None})  # no timestamp: reruns give identical files
    fig.savefig(FIG_DIR / "fig1_area_coefficients.png", dpi=200, bbox_inches="tight")
    plt.close(fig)


def fig2_style(messy: pd.DataFrame, comment: pd.DataFrame) -> None:
    """Fig. 2: heatmap of % tidy chosen per edit and judge, plus the comment row."""
    order = ["E1_generic_names", "E2_extra_wires", "E3_redundant_branch", "E5_magic_numbers", "E6_cram_format",
             "E7_ports_1995", "E8_case_to_if", "E9_bit_blast", "BUNDLE"]
    judges = MAIN_JUDGES
    M = np.full((len(order) + 1, len(judges)), np.nan)
    N = np.zeros_like(M, dtype=int)
    for a, e in enumerate(order):
        for b, j in enumerate(judges):
            r = messy[(messy["edit"] == e) & (messy["judge"] == j)]
            if not r.empty:
                M[a, b], N[a, b] = r.iloc[0]["rate"], r.iloc[0]["n_pairs"]
    for b, j in enumerate(judges):
        r = comment[comment["judge"] == j]
        if not r.empty:
            M[-1, b], N[-1, b] = r.iloc[0]["rate"], r.iloc[0]["n_pairs"]
    cmap = LinearSegmentedColormap.from_list("div", ["#b8292a", "#efefef", "#1757ac"])
    fig, ax = plt.subplots(figsize=(5.5, 3.1))
    im = ax.imshow(M, cmap=cmap, vmin=0, vmax=1, aspect="auto")
    for a in range(M.shape[0]):
        for b in range(M.shape[1]):
            if not np.isnan(M[a, b]):
                ax.text(b, a, f"{M[a, b]:.0%}", ha="center", va="center", fontsize=7,
                        color="white" if abs(M[a, b] - 0.5) > 0.32 else INK)
    rows = [EDIT_LABEL[e] for e in order] + [EDIT_LABEL["COMMENT"]]
    npairs = [int(N[a].max()) for a in range(len(rows))]
    ax.set_yticks(range(len(rows)), [f"{r}  (n={n})" for r, n in zip(rows, npairs)])
    ax.set_xticks(range(len(judges)), [LABEL[j] for j in judges], rotation=25, ha="right")
    ax.axhline(len(order) - 0.5, color="white", lw=2)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.tick_params(length=0)
    cb = fig.colorbar(im, ax=ax, fraction=0.035, pad=0.02, ticks=[0, 0.5, 1])
    cb.ax.set_yticklabels(["0% (prefers\nmessy)", "50%", "100% (prefers\ntidy)"], fontsize=6.5)
    cb.outline.set_visible(False)
    # No in-figure title: it collided with the colorbar label; the report caption says what is shown.
    fig.text(0.01, -0.01, "*Comments row: % choosing the commented version over the same code without comments.",
             fontsize=6.5, color=INK2)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig2_style_heatmap.pdf", bbox_inches="tight", metadata={"CreationDate": None})  # no timestamp: reruns give identical files
    fig.savefig(FIG_DIR / "fig2_style_heatmap.png", dpi=200, bbox_inches="tight")
    plt.close(fig)


def fig3_hyp3(h3: pd.DataFrame) -> None:
    """Fig. 3: best-of-5 selection score per judge with 95% intervals, per source."""
    judges = MAIN_JUDGES
    fig, axes = plt.subplots(1, 2, figsize=(5.5, 2.3), sharey=True)
    for ax, (src, title) in zip(axes, [("verilogeval", "VerilogEval"), ("resbench", "ResBench")]):
        s = h3[h3["source"] == src]
        ax.axvline(0, color=INK2, lw=0.8)
        ax.grid(axis="x", color=GRID, lw=0.6, zorder=0)
        _interval_rows(ax, s, "mean_score", judges, 0.0, BLUE, None)
        n = int(s["n_sets"].max()) if not s.empty else 0
        ax.set_title(f"{title} ({n} sets)", loc="left")
    axes[0].set_yticks(range(len(judges)), [LABEL[j] for j in judges])
    axes[0].invert_yaxis()
    fig.supxlabel("log2 cells of the judge's best-of-5 pick minus the set mean  (< 0 = smaller than a random pick)",
                  fontsize=7.5)
    fig.tight_layout()
    fig.subplots_adjust(wspace=0.12)
    fig.savefig(FIG_DIR / "fig3_hyp3_scores.pdf", bbox_inches="tight", metadata={"CreationDate": None})  # no timestamp: reruns give identical files
    fig.savefig(FIG_DIR / "fig3_hyp3_scores.png", dpi=200, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    fig1_area(pd.read_csv(ANALYSIS_DIR / "hyp1_eq1.csv"))
    fig2_style(pd.read_csv(ANALYSIS_DIR / "hyp2_messy_tidy_rate.csv"), pd.read_csv(ANALYSIS_DIR / "hyp2_comment_rate.csv"))
    fig3_hyp3(pd.read_csv(ANALYSIS_DIR / "hyp3_summary.csv"))
    print(f"figures -> {FIG_DIR}")


if __name__ == "__main__":
    main()
