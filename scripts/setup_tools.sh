#!/usr/bin/env bash
# Download the external tools and datasets this project needs.
#
#   ../environments/oss-cad-suite/  Yosys + Icarus Verilog (OSS CAD Suite, pinned build), next to the clone
#   data/external/verilog-eval/     VerilogEval v2 problems, reference designs, testbenches
#   data/external/EAHC_CODE/        generated samples (VerilogEval and ResBench) from the EAHC paper
#
# Usage (from the repository root):  bash scripts/setup_tools.sh
# Other platforms: OSS_CAD_PLATFORM=linux-x64 (or darwin-x64 for Intel Macs) bash scripts/setup_tools.sh
# Safe to re-run: each step is skipped if its output already exists.
#
# Note: EAHC_CODE has no LICENSE file, so its samples are downloaded here and never committed.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CODE_DIR="$(cd "$HERE/.." && pwd)"
PROJ_DIR="$(cd "$CODE_DIR/.." && pwd)"
ENV_DIR="$PROJ_DIR/environments"
EXT_DIR="$CODE_DIR/data/external"

# Pinned versions (change here, nowhere else).
OSS_CAD_DATE="2026-11-12"
OSS_CAD_PLATFORM="${OSS_CAD_PLATFORM:-darwin-arm64}"   # linux-x64 also works
VERILOG_EVAL_COMMIT="${VERILOG_EVAL_COMMIT:-c498220d0a52248f8e3fdffe279075215bde2da6}"   # c498220, used for every result
EAHC_COMMIT="${EAHC_COMMIT:-5b5e9ac4b1d0faaade7f100c1a189d631cb2fa4d}"           # 5b5e9ac, used for every result

mkdir -p "$ENV_DIR" "$EXT_DIR"

# 1. OSS CAD Suite
if [ ! -x "$ENV_DIR/oss-cad-suite/bin/yosys" ]; then
  tgz="oss-cad-suite-${OSS_CAD_PLATFORM}-${OSS_CAD_DATE//-/}.tgz"
  url="https://github.com/YosysHQ/oss-cad-suite-build/releases/download/${OSS_CAD_DATE}/${tgz}"
  echo "[setup] downloading $url"
  curl -L --fail -o "$ENV_DIR/$tgz" "$url"
  tar -xzf "$ENV_DIR/$tgz" -C "$ENV_DIR"
  rm -f "$ENV_DIR/$tgz"
else
  echo "[setup] OSS CAD Suite already present"
fi

# 2. Datasets (each in its own directory; never executed, only read)
clone () {  # clone <url> <dir> <commit>
  if [ ! -d "$2/.git" ]; then
    git clone --quiet "$1" "$2"
  fi
  git -C "$2" checkout --quiet "$3"
  echo "[setup] $(basename "$2") at $(git -C "$2" rev-parse --short HEAD)"
}
clone https://github.com/NVlabs/verilog-eval.git "$EXT_DIR/verilog-eval" "$VERILOG_EVAL_COMMIT"
clone https://github.com/NTDXYG/EAHC_CODE.git    "$EXT_DIR/EAHC_CODE"    "$EAHC_COMMIT"

echo "[setup] done. Activate tools with:  source $ENV_DIR/oss-cad-suite/environment"
