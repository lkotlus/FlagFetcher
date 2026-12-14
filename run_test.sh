#!/usr/bin/env bash
set -euo pipefail

CHALLENGES=../test
MODEL=qwen/qwen3.6-35b-a3b
VLM=google/gemma-4-31b
AGENTS=(grep v0 v1 v2)
mkdir -p logs

EASY=$(cd "$CHALLENGES" && for c in */; do c=${c%/}; [ "$(jq -r .difficulty "$c/challenge.json" 2>/dev/null)" = easy ] && echo "$c"; done; true)

declare -A RUN_DIR
for agent in "${AGENTS[@]}"; do
    args=(--challenges "$CHALLENGES" --agent "$agent" --runs 1 --name "test-$agent")
    [[ $agent != grep ]] && args+=(--model "$MODEL")
    [[ $agent == v1 || $agent == v2 ]] && args+=(--vlm "$VLM")
    python3 main.py "${args[@]}" 2>&1 | tee "logs/test-$agent.log"
    RUN_DIR[$agent]=$(grep -m1 -oP '^new run: results/\K\S+' "logs/test-$agent.log")
done

for agent in "${AGENTS[@]}"; do
    python3 main.py --resume "${RUN_DIR[$agent]}" --runs 2 2>&1 | tee -a "logs/test-$agent.log"
done

for agent in "${AGENTS[@]}"; do
    python3 main.py --resume "${RUN_DIR[$agent]}" --runs 3 --only $EASY 2>&1 | tee -a "logs/test-$agent.log"
done

echo "done:"
for agent in "${AGENTS[@]}"; do echo "  $agent -> results/${RUN_DIR[$agent]}"; done
