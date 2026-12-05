#!/usr/bin/env bash
# One command to reproduce the results from scratch.
#
#   bash scripts/reproduce.sh              # everything except judge API calls: rebuilds pairs,
#                                           # jobs, analysis, figures and tables from the saved
#                                           # judge replies in results/judge_raw/ (no API keys).
#                                           # Stages 2-3 reuse the committed sim/hw CSVs (resumable)
#   bash scripts/reproduce.sh --fresh       # same, but delete those CSVs first so stages 2-3
#                                           # re-measure every design (~1 h more)
#   bash scripts/reproduce.sh --quick       # smoke test (~1 min after setup): re-simulates 200
#                                           # designs and re-synthesizes 50 into results/work/,
#                                           # then checks they match the committed results
#   bash scripts/reproduce.sh --call-judges # also call judges for any missing replies
#                                           # (needs API keys; ~$348 at Nov-2026 list prices from zero)
#
# Fastest check (no tools or data needed): see "Quickstart" in README.md.
#
# Stages and outputs:
#   0  setup_tools.sh          OSS CAD Suite + VerilogEval + EAHC samples        (~2 min)
#   1  src.load_samples        data/derived/samples.jsonl                        (seconds)
#   2  src.simulate            results/sim_results.csv                          (~10 min)
#   3  src.synth, --nofsm      results/hw_results.csv, hw_results_nofsm.csv     (~20 min)
#   3b src.resbench            results/resbench/ (second problem source)       (~60 min)
#   4  src.build_pairs         data/derived/pairs/, results/pairs/, pairs_preview/ (~20-30 min;
#                              Yosys equivalence proofs, up to 900 s each)
#   5  src.build_jobs (always) + src.run_judges (only with --call-judges)
#   6  src.load_judgments      results/judgments.csv                            (seconds)
#   7  src.analysis (+ src.human_labels, src.human_analysis)  results/analysis/*.csv  (~5 min)
#   7c src.extra_analysis (follow-up tests, exploratory)      results/analysis/extra_*.csv (~2 min)
#   8  src.figures, src.tables results/figures/fig1-3, results/tables/*.tex     (seconds)
# Times measured on a 10-core Apple M1 Pro.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PY:-../environments/venv/bin/python}"
CALL_JUDGES=0; QUICK=0; FRESH=0
for a in "$@"; do
  case "$a" in
    --call-judges) CALL_JUDGES=1 ;;
    --quick) QUICK=1 ;;
    --fresh) FRESH=1 ;;
    *) echo "unknown option $a"; exit 2 ;;
  esac
done

step () { echo; echo "=== $* ==="; }

if [ "$FRESH" = 1 ]; then
  rm -f results/sim_results.csv results/hw_results.csv results/hw_results_nofsm.csv
  rm -rf results/resbench
fi
step "0. tools and data";        bash scripts/setup_tools.sh
step "1. load samples";          $PY -m src.load_samples
if [ "$QUICK" = 1 ]; then
  # Write to results/work/ (not committed) so the committed CSVs are never touched and the
  # tools really run even though every design is already measured in results/.
  rm -f results/work/quick_sim.csv results/work/quick_hw_nofsm.csv
  step "2. simulate (quick: 200 designs)"; $PY -m src.simulate --limit 200 --out results/work/quick_sim.csv
  step "3. synth -nofsm (quick: 50 designs)"; $PY -m src.synth --nofsm --limit 50 --out results/work/quick_hw_nofsm.csv
  step "check against committed results"; $PY scripts/check_quick.py
  exit $?
fi
step "2. testbench check";       $PY -m src.simulate
step "3. Yosys measurements";    $PY -m src.synth && $PY -m src.synth --nofsm
step "3b. ResBench";             $PY -m src.resbench
step "4. pairs";                 $PY -m src.build_pairs && $PY -m src.build_pairs --source resbench
step "5. judge jobs (prompts; no API calls)"
for spec in "natural main 3" "natural proxy 3" "identical main 3" "messy main 3" "comment main 3" "hyp3 main 1" \
            "resbench_natural main 3" "resbench_natural proxy 3" "resbench_hyp3 main 1"; do
  set -- $spec; $PY -m src.build_jobs --pairs "data/derived/pairs/$1.jsonl" --task "$2" --repeats "$3"
done
if [ "$CALL_JUDGES" = 1 ]; then
  step "5b. judge calls (fills only missing replies)"
  JOBS="main__natural proxy__natural main__identical main__messy main__comment main__hyp3 main__resbench_natural proxy__resbench_natural main__resbench_hyp3" \
    bash scripts/run_all_judges.sh
fi
step "6. judgments table";       $PY -m src.load_judgments
step "7. analysis";              $PY -m src.analysis && $PY -m src.human_labels && $PY -m src.human_analysis \
                                 && $PY -m src.extra_analysis
step "8. figures + tables";      $PY -m src.figures && $PY -m src.tables
echo; echo "done"
