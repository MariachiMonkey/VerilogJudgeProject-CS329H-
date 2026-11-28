# Verilog Judges: What Does an LLM Reward When Every Design Works?

This is the repo for the project architecture and code-base for the VerilogJudgeProject for Stanford CS329H.

CS329H final project. Among Verilog designs that all pass their testbench, how much of an
LLM judge's preference comes from hardware cost (Yosys cell count), and how much from how
the code reads or where it is shown?

> Status: work in progress. Stages 1–3 and the judge tooling are done; pair construction,
> judge runs and analysis are still being written. A one-command reproduce script and a
> quickstart will be added before submission.

## Setup

Tested on macOS 27 (Apple M1 Pro, 10 cores, 32 GB). Linux x64 should work with
`OSS_CAD_PLATFORM=linux-x64`.

```bash
# 1. EDA tools + datasets (OSS CAD Suite 2026-11-12: Yosys 0.70, Icarus Verilog 14 devel;
#    VerilogEval v2 and EAHC generated samples). ~2 GB download, ~2 min.
bash scripts/setup_tools.sh

# 2. Python 3.12 environment with pinned packages
python3 -m venv ../environments/venv
../environments/venv/bin/pip install -r requirements.txt

# 3. API keys (only needed for the judge stage), one per file, never committed:
#    ~/.config/anthropic-key.txt  ~/.config/openai-key-cs329h.txt  ~/.config/gemini-key.txt
```

## Pipeline

Run from `Code/` with the venv's Python (`PY=../environments/venv/bin/python`).

| Stage | Command | Output | Time (10 cores) |
|---|---|---|---|
| 1. Load samples | `$PY -m src.load_samples` | `data/derived/samples.jsonl` (17,160 samples, 11 models) | seconds |
| 2. Testbench check | `$PY -m src.simulate` | `results/sim_results.csv` | ~10 min |
| 3. Cells, latches, text features | `$PY -m src.synth` | `results/hw_results.csv` | ~10 min |
| 4. Pair construction | *in progress* | | |
| 5. Judge runs | `$PY -m src.run_judges --jobs <jobs.jsonl> --judges <names>` | `results/judge_raw/<judge>/` | depends on API |
| 6. Analysis / figures | *in progress* | | |

Stages 2, 3 and 5 are resumable: re-running skips finished work and retries failures.

## Repository layout

```
Code/
  scripts/setup_tools.sh   download pinned tools + datasets
  config/judges.yaml       judge models and API settings (all: reasoning on, medium effort)
  src/common.py            paths, tool lookup, JSONL helpers
  src/load_samples.py      stage 1: EAHC samples -> one table
  src/simulate.py          stage 2: Icarus testbench pass/fail
  src/normalize.py         comment stripping, comment-free length, duplicate key
  src/synth.py             stage 3: Yosys latch check + generic cell count
  src/equiv.py             Yosys SAT-miter equivalence check
  src/judges.py            one ask(judge, prompt) for Anthropic / OpenAI / Gemini
  src/run_judges.py        parallel, resumable judge runner
  data/external/           downloaded inputs (not committed)
  data/derived/            tables that contain sample code (not committed)
  results/                 tables without code (committed)
```

## Data and licenses

- **VerilogEval v2** (NVlabs/verilog-eval, commit c498220): problems, reference designs and
  testbenches. See its LICENSE.
- **EAHC generated samples** (NTDXYG/EAHC_CODE, commit 5b5e9ac): 10 samples x 156 problems
  for 12 models. The repository has no LICENSE file, so the samples are downloaded by
  `setup_tools.sh` and are **not** redistributed here; committed tables contain sample ids
  and measurements only, not code. RTLCoder is excluded (0/1560 passing).

## Notes on tools

- Icarus 14 devel needs `-gno-strict-declaration` to compile the VerilogEval testbenches
  unchanged. Our pass labels agree with EAHC's on 99.5% of samples; most disagreements are
  designs Icarus 14 rejects at compile time.
- Area is the Yosys generic cell count after `synth -flatten; abc -g AND,OR,XOR,MUX`, with
  every cell (gate, mux, flip-flop) counted as 1. It is a technology-independent proxy,
  not a standard-cell area. Pure-wiring designs have 0 cells.
- Equivalence checks start from an all-zero register state (known limitation).

## Pair previews

`pairs_preview/*.md` shows every pair a judge sees (both designs, cells, lengths, edit and
proof status). These files contain EAHC-generated sample code, which has no license; they
are included only because this repository is private and shared for grading. Do not
redistribute them.
