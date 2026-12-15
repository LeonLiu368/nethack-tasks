#!/usr/bin/env bash
# Rerun every result. Controls need no API key. Model runs need RIVER_API_KEY.
#   ./reproduce.sh            -> controls only
#   MODELS="small-model big-model" ./reproduce.sh   -> controls + models
set -euo pipefail
cd "$(dirname "$0")"
export UV_NO_PROGRESS=1
mkdir -p results
DEV="0:100"   # seeds for controls
EVAL="1000:20" # seeds for model runs (never used while writing prompts)

rm -f results/controls.jsonl results/keyboard.jsonl
# 1) controls on every task: should all be ~0% on a good task
for a in random constant walker; do
  uv run nh-run --agent "$a" --tasks all --seeds "$DEV" --out results/controls.jsonl
done
# 2) oracle: proves the lava tasks are solvable and the evidence check fires
uv run nh-run --agent oracle --tasks lava_potion,lava_ring --seeds "$DEV" --out results/controls.jsonl
# 3) ablation: MiniHack's tiny native key sets vs the full keyboard
uv run nh-run --agent random --tasks all --seeds "$DEV" --keyboard native --out results/keyboard.jsonl

# 4) models (optional)
for m in ${MODELS:-}; do
  out="results/llm_${m//\//_}.jsonl"
  uv run nh-run --agent llm --model "$m" --tasks all --seeds "$EVAL" --samples 4 --out "$out"
  uv run nh-run --agent llm --model "$m" --tasks train --seeds "$EVAL" --hint-level 3 --out "$out"
  uv run nh-run --agent llm --model "$m" --tasks all --seeds "$EVAL" --cheat --out "$out"
done

uv run nh-analyze results/*.jsonl | tee results/summary.txt
