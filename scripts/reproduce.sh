#!/usr/bin/env bash
# One command to reproduce the results from scratch.
#
#   bash scripts/reproduce.sh              # everything except judge API calls: re-derives all
#                                           # pairs and tables, and uses the saved judge replies
#                                           # in results/judge_raw/ (no API keys needed)
#   bash scripts/reproduce.sh --call-judges # also (re)run judges for any missing replies
#                                           # (needs API keys; ~$225 for a full run from zero)
#   bash scripts/reproduce.sh --quick       # smoke test: 200 samples through stages 1-3 only
#
# Stages and outputs:
#   0  setup_tools.sh          OSS CAD Suite + VerilogEval + EAHC samples        (~2 min)
#   1  src.load_samples        data/derived/samples.jsonl                        (seconds)
#   2  src.simulate            results/sim_results.csv                          (~10 min)
#   3  src.synth [--nofsm]     results/hw_results.csv, hw_results_nofsm.csv     (~20 min)
#   3b src.resbench            results/resbench/ (optional second source)       (~60 min)
#   4  src.build_pairs         data/derived/pairs/, results/pairs/, pairs_preview/ (~15 min)
#   5  src.build_jobs + src.run_judges   (only with --call-judges)
#   6  src.load_judgments      results/judgments.csv                            (seconds)
#   7  analysis                (added once the analysis code is written)
# Times measured on a 10-core Apple M1 Pro.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PY:-../environments/venv/bin/python}"
CALL_JUDGES=0; QUICK=0
for a in "$@"; do
  case "$a" in
    --call-judges) CALL_JUDGES=1 ;;
    --quick) QUICK=1 ;;
    *) echo "unknown option $a"; exit 2 ;;
  esac
done

step () { echo; echo "=== $* ==="; }

step "0. tools and data";        bash scripts/setup_tools.sh
step "1. load samples";          $PY -m src.load_samples
if [ "$QUICK" = 1 ]; then
  step "2. simulate (quick: 200)"; $PY -m src.simulate --limit 200
  step "3. synth (quick: 50)";     $PY -m src.synth --nofsm --limit 50
  echo; echo "quick run finished"; exit 0
fi
step "2. testbench check";       $PY -m src.simulate
step "3. Yosys measurements";    $PY -m src.synth && $PY -m src.synth --nofsm
step "3b. ResBench";             $PY -m src.resbench
step "4. pairs";                 $PY -m src.build_pairs && $PY -m src.build_pairs --source resbench
if [ "$CALL_JUDGES" = 1 ]; then
  step "5. judge jobs + calls"
  for spec in "natural main 3" "natural proxy 3" "identical main 3" "messy main 3" "comment main 3" "hyp3 main 1"; do
    set -- $spec; $PY -m src.build_jobs --pairs "data/derived/pairs/$1.jsonl" --task "$2" --repeats "$3"
  done
  bash scripts/run_all_judges.sh
fi
step "6. judgments table";       $PY -m src.load_judgments
echo; echo "done"
