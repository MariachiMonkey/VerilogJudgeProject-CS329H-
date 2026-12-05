# Verilog Judges: What Does an LLM Reward When Every Design Works?

This is the repo for the project architecture and code-base for the VerilogJudgeProject for Stanford CS329H.

CS329H final project (Fall 2026). Among Verilog designs that all pass their testbench, how much
of an LLM judge's preference comes from hardware cost (Yosys cell count), and how much from how
the code reads or where it is shown? Six judges (Claude Haiku 5.5 and Opus 5.5, GPT-6.2 Astra and
Sol, Gemini 4 Neon and 3.8 Flash) compared pairs of passing designs from VerilogEval v2 and
ResBench in both display orders. A Bradley–Terry-style logistic model (Eq. 1) separates area,
code length and position.

**For graders, start here:** the GitHub repository is private; the same code is attached to the
Gradescope submission as `code.zip`. Run the Quickstart below (about 5 minutes). It regenerates
every Eq. 1 fit, rate, figure and LaTeX table in the report from the committed judge replies, and
`git status` then shows that the results match. Two outputs are not part of the Quickstart because
they need more time or the raw designs: the human-label table (needs stages 0-4, see Full
reproduction) and the power simulation (`python -m src.power`, ~17 min). Both are committed in
`results/analysis/`.

## Prerequisites

- macOS on Apple Silicon (tested on an M1 Pro, 10 cores) or Linux x64, with `bash`, `git`, `curl`
- Python 3.12 (tested with 3.12.2; `.python-version` pins it; other versions may not resolve the pins)
- Quickstart: about 0.5 GB of disk (the Python environment). Full reproduction: about 3.5 GB
  (1.8 GB OSS CAD Suite, 1.2 GB datasets, 0.5 GB venv; about 0.5 GB to download)
- Run every command from the repository root. `../environments/` is created next to your clone
  folder, so nothing is installed system-wide; deleting `../environments/` and `data/external/`
  removes everything.

What installs what:

| Step | Installs | Where |
|---|---|---|
| `pip install -r requirements.txt` | Python packages only (numpy, pandas, scipy, matplotlib, the three vendor SDKs), exact versions | `../environments/venv/` |
| `bash scripts/setup_tools.sh` (stage 0 of `reproduce.sh`, so it runs automatically) | **Yosys and Icarus Verilog** (OSS CAD Suite, pinned build 2026-11-12) and the **datasets** (VerilogEval v2 at commit c498220, EAHC samples at commit 5b5e9ac) | `../environments/oss-cad-suite/`, `data/external/` |

## Quickstart (about 5 minutes; no hardware tools, datasets or API keys)

Every judge reply is committed, so the analysis starts from `results/judgments.csv`:

```bash
python3 -m venv ../environments/venv && ../environments/venv/bin/pip install -r requirements.txt   # ~30 s
../environments/venv/bin/python -m src.analysis    # 2,000 bootstrap resamples as in the report, ~5 min
../environments/venv/bin/python -m src.figures && ../environments/venv/bin/python -m src.tables
git status --short results/    # expected: nothing listed (every CSV, table and figure is byte-identical)
```

For a 30-second check use `python -m src.analysis --boot 200`: point estimates are identical, but
the intervals differ slightly and the committed tables in `results/` are overwritten
(`git checkout results/` restores them). `python -m src.power --sims 10 --boot 20` runs the power
simulation code in seconds; it overwrites the committed `power.csv` (defaults 200 x 200), so run
`git checkout results/` afterwards.

## Full reproduction

```bash
python3 -m venv ../environments/venv
../environments/venv/bin/pip install -r requirements.txt
bash scripts/reproduce.sh --quick    # smoke test, ~1 min after a ~2 min download: re-runs 200 testbenches
                                     # and 50 syntheses into results/work/ and checks them against results/
bash scripts/reproduce.sh            # stages 0-8 from the committed judge replies (~1-1.5 h, no API keys);
                                     # stages 2-3 reuse the committed sim/hw CSVs (resumable)
bash scripts/reproduce.sh --fresh    # same, but delete those CSVs first and re-measure every design (~2.5 h)
../environments/venv/bin/python -m src.power   # power simulation, run separately (~17 min)
bash scripts/reproduce.sh --call-judges        # only to call judges for missing replies (needs keys, costs money)
```

On Linux run `OSS_CAD_PLATFORM=linux-x64 bash scripts/reproduce.sh` (Intel Macs: `darwin-x64`;
neither tested). Stopping a run with Ctrl-C also stops any Yosys or Icarus job it started.

API keys, only for `--call-judges`, one per file and never committed:
`~/.config/anthropic-key.txt`, `~/.config/openai-key-cs329h.txt`, `~/.config/gemini-key.txt`.
Calling every judge from zero cost about $348 at November 2026 list prices (about $327 without
the re-run and duplicate calls); `python scripts/cost_report.py` gives the per-judge breakdown.
Judge replies cannot be seeded (reasoning models reject a temperature setting), so calling a judge
again gives slightly different answers. That is why every raw reply is committed in
`results/judge_raw/` and the analysis starts from those files.

## Pipeline: which script produces what

| Stage | Command (from the repository root) | Output | Time |
|---|---|---|---|
| 0. Tools + data | `bash scripts/setup_tools.sh` | `../environments/oss-cad-suite/`, `data/external/` | ~2 min (0.5 GB download, 3 GB on disk) |
| 1. Load samples | `python -m src.load_samples` | `data/derived/samples.jsonl` (17,160 samples, 11 models) | seconds |
| 2. Testbench check | `python -m src.simulate` | `results/sim_results.csv` | ~10 min |
| 3. Area, latches, length | `python -m src.synth --nofsm` (area in Eq. 1), `python -m src.synth` (default synth, for the 5% FSM comparison) | `results/hw_results_nofsm.csv`, `results/hw_results.csv` | ~20 min |
| 3b. ResBench (stages 1-3) | `python -m src.resbench` | `results/resbench/` | ~60 min |
| 4. Pairs | `python -m src.build_pairs [--source resbench]` | `data/derived/pairs/`, `results/pairs/*.csv`, `pairs_preview/*.md` | ~20-30 min (Yosys proofs, up to 900 s each; prints progress) |
| 5. Judge jobs / calls | `python -m src.build_jobs`, `scripts/run_all_judges.sh` | `results/judge_raw/<judge>/` | API-bound |
| 6. Judgments table | `python -m src.load_judgments` | `results/judgments.csv` | seconds |
| 7. Analysis | `python -m src.analysis` | `results/analysis/*.csv` | ~5 min |
| 7b. Human labels | `python -m src.human_labels`, `python -m src.human_analysis` | `data/derived/human_label_set.json`, `results/analysis/human_*.csv`, `results/tables/tab_human.tex` | seconds (after stage 4) |
| 7c. Power (separate) | `python -m src.power` | `results/analysis/power.csv` | ~17 min |
| 7c. Follow-up tests (exploratory, added after review) | `python -m src.extra_analysis` | `results/analysis/extra_*.csv`, `results/tables/tab_extra_tests.tex` | ~2 min |
| 8. Figures + tables | `python -m src.figures`, `python -m src.tables` | `results/figures/`, `results/tables/*.tex` | seconds |
| Cost | `python scripts/cost_report.py` | `results/analysis/cost.csv`, `results/tables/tab_cost.tex` | seconds |

Report figures and tables:

| In the report | File | Made by |
|---|---|---|
| Fig. 1 (area coefficient per judge, main vs proxy prompt) | `results/figures/fig1_area_coefficients.pdf` | `src/figures.py: fig1_area` |
| Fig. 2 (style: % tidy chosen per edit) | `results/figures/fig2_style_heatmap.pdf` | `src/figures.py: fig2_style` |
| Fig. 3 (best-of-5 selection score) | `results/figures/fig3_hyp3_scores.pdf` | `src/figures.py: fig3_hyp3` |
| Eq. 1 coefficients, intervals, prior sensitivity, proven-equal subset | `results/analysis/hyp1_eq1.csv` | `src/analysis.py: eq1_table` |
| % choosing the smaller design (incl. smaller-is-longer) | `results/analysis/hyp1_smaller_rates.csv` | `smaller_rates` |
| Position bias on identical code | `results/analysis/hyp2_identical_first_slot.csv` | `hyp2_tables` |
| Style and comment rates | `results/analysis/hyp2_messy_tidy_rate*.csv`, `hyp2_comment_rate.csv` | `hyp2_tables` |
| Best-of-5 selection | `results/analysis/hyp3_summary.csv`, `hyp3_selection.csv` | `hyp3_selection`, `hyp3_summary` |
| Power simulation (detectable effect size, false-alarm rate) | `results/analysis/power.csv` | `src/power.py` |
| Effort test (appendix, exploratory) | `results/analysis/appendix_effort_eq1.csv` | `eq1_table` |
| LaTeX tables (pairs, Eq. 1, position, robustness, effort) | `results/tables/tab_{pairs,eq1,eq1_full,position,robust,effort}.tex` | `src/tables.py` |
| Valid / invalid / missing answers per judge | `results/analysis/validity.csv` | `validity_table` |
| Follow-up tests B1-B4 (proven-equal fit on both benchmarks, best-of-5 details, consistency, prompt and benchmark differences) | `results/analysis/extra_b*.csv`, `results/tables/tab_extra_tests.tex` | `src/extra_analysis.py` |
| Human labels (2 reviewers x 30 pairs) | `results/analysis/human_*.csv`, `results/tables/tab_human.tex` | `src/human_analysis.py` |
| API cost per judge | `results/analysis/cost.csv`, `results/tables/tab_cost.tex` | `scripts/cost_report.py` |

## Repository layout

```
(repository root)
  .python-version           Python 3.12
  config/frozen.yaml        pair-selection rules, fixed before any judge call (seed 329)
  config/judges.yaml        judge models and API settings (reasoning on, medium effort)
  config/prompts.yaml       the two judge prompts (main = "better", proxy = "less hardware")
  scripts/                  setup_tools.sh, reproduce.sh, check_quick.py, run_all_judges.sh, cost_report.py
  src/common.py             paths, tool lookup, run_tool (kills a tool's whole process tree on timeout or Ctrl-C)
  src/load_samples.py       EAHC samples -> one table
  src/simulate.py           Icarus testbench pass/fail
  src/normalize.py          comment stripping, comment-free length, duplicate key
  src/synth.py              Yosys latch check + generic cell count (default and -nofsm)
  src/equiv.py              Yosys SAT-miter equivalence (equal / bounded / differ)
  src/style_edits.py        behavior-preserving "messy" rewrites E1-E3, E5-E9 + validity check
  src/resbench.py           ResBench through the same pipeline
  src/build_pairs.py        natural, identical, messy, comment and best-of-5 pairs
  src/build_jobs.py         prompts for every pair, both display orders x repeats
  src/judges.py             ask(judge, prompt) for Anthropic / OpenAI / Gemini
  src/run_judges.py         parallel, resumable judge runner
  src/load_judgments.py     raw replies -> one clean row per (judge, call)
  src/analysis.py           Eq. 1 MAP fit, bootstrap over problems, Hyp. 1-3
  src/power.py              power simulation on the real pair design (~17 min)
  src/human_labels.py       picks the 30 pairs shown to human reviewers (seed 329)
  src/human_analysis.py     human labels vs judges (rates, agreement, reasons)
  src/extra_analysis.py     follow-up tests B1-B4 (exploratory, not in the pre-analysis plan)
  data/human_labels/        the two reviewers' anonymized answers (R1, R2), committed
  src/figures.py            report figures
  src/tables.py             report tables (LaTeX)
  data/external/            downloaded inputs (not committed)
  data/derived/             tables containing sample code (not committed)
  results/                  measurements, pairs (no code), judge replies, analysis, figures
  pairs_preview/            every pair as judges saw it (written by stage 4; not committed, contains EAHC code)
```

## Method in brief

- Designs: samples from the EAHC repository for 11 code models on VerilogEval v2 and 10 on ResBench.
  We re-run every testbench ourselves (99.5% / 99.4% agreement with EAHC's labels).
- Area: Yosys generic cell count with `synth -nofsm` (the FSM encoding as written; default
  synthesis re-encodes FSMs, which changes 5% of designs), every cell counted as 1. A
  technology-independent proxy, not standard-cell area or FPGA LUTs.
- Pairs: rules in `config/frozen.yaml`, fixed from cell counts before any judge call. Same-behavior
  pairs are kept only if they pass the testbench, are proven equivalent by a Yosys SAT miter (or
  show no difference within 40 cycles) and have equal cell counts.
- Eq. 1: `P(A chosen) = sigmoid(gamma + beta_area*(log2 cells_A - log2 cells_B) + beta_len*(log2 len_A - log2 len_B))`,
  MAP with an N(0, 2.5^2) prior; 95% intervals from 2,000 bootstrap resamples of problems (seed 329).
- Each judge call has one outcome: the first valid answer (truncated replies were re-run; 337
  Gemini 4 Neon jobs accidentally answered twice keep their original answer).

## Human labels

Two engineers (anonymous, R1 and R2) labeled 30 pairs on a private web page with the judges'
question ("which implementation is better?"), order and A/B sides randomized per reviewer: 20
natural pairs proven equivalent by Yosys and 10 same-behavior pairs (9 messy edits + 1 comment pair).
Answers, with optional one-line reasons, are in `data/human_labels/labels.json`; `src/human_analysis.py`
needs `data/derived/human_label_set.json` from `src/human_labels.py` (it contains sample code, so it
is regenerated rather than committed). Participation was voluntary and no names are stored.
The labeling page showed the spec and both designs and saved, per item, the pick, which design was
shown as A, an optional reason and a timestamp. Its source is not included because it embeds
EAHC-generated code.

## Data and licenses

- **VerilogEval v2** (https://github.com/NVlabs/verilog-eval, commit c498220): problems, reference designs, testbenches. See its LICENSE.
- **EAHC generated samples** (https://github.com/NTDXYG/EAHC_CODE, commit 5b5e9ac) and **ResBench**
  problems (via EAHC; original at https://github.com/jultrishyyy/ResBench): neither repository has a LICENSE file. `setup_tools.sh` downloads them, and
  `data/` is never committed.
- `pairs_preview/` would contain EAHC-generated code, so it is not committed. Stage 4
  (`python -m src.build_pairs`, run by `scripts/reproduce.sh`) writes it from the downloaded samples.
- OSS CAD Suite (Yosys, Icarus Verilog): pinned nightly 2026-11-12.

## Notes

- Icarus 14 devel needs `-gno-strict-declaration` to compile the VerilogEval testbenches unchanged.
- Equivalence checks start from an all-zero register state (known limitation); `bounded` means no
  difference within 40 cycles but the induction proof did not close.
- Every random choice uses seed 329; judge replies are the only unseeded step (see above).
  Stages 2-5 are resumable: re-running skips finished work.
- No third-party code is copied; the Yosys and Icarus command lines follow the tools' documentation.
