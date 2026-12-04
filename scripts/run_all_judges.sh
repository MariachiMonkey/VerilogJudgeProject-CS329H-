#!/usr/bin/env bash
# Run every judge on every jobs file, in priority order (most important data first).
# One background process per judge; each is resumable (re-run to retry failures).
# Usage: bash scripts/run_all_judges.sh [judge ...]   (default: all judges in config/judges.yaml)
set -uo pipefail
cd "$(dirname "$0")/.."
PY="${PY:-../environments/venv/bin/python}"
LOGDIR=results/run_logs; mkdir -p "$LOGDIR"
JOBS="${JOBS:-main__natural proxy__natural main__identical main__messy main__comment main__hyp3}"   # override: JOBS="..." bash scripts/run_all_judges.sh
JUDGES="${*:-$($PY -c 'from src.judges import load_judges; print(" ".join(load_judges()))')}"
for j in $JUDGES; do
  (
    for f in $JOBS; do
      $PY -m src.run_judges --jobs "data/derived/jobs/$f.jsonl" --judges "$j" --retry-truncated
    done
  ) > "$LOGDIR/$j.log" 2>&1 &
  echo "started $j (pid $!) -> $LOGDIR/$j.log"
done
wait
echo "all judges finished"
