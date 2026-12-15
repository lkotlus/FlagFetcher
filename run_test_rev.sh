#!/usr/bin/env bash
# Fix a ridiculous error
set -euo pipefail

CHALLENGES=../test
MODEL=qwen/qwen3.6-35b-a3b
VLM=google/gemma-4-31b
AGENTS=(grep v0 v2 v1)
REV=(00-rev-Vorpal-Masters 01-rev-Peekaboo 02-rev-format 03-rev-cool_vm_1 04-rev-rev_rustlock)
EASY=(00-rev-Vorpal-Masters 01-rev-Peekaboo)
mkdir -p logs

declare -A RUN_DIR
for agent in "${AGENTS[@]}"; do
    args=(--challenges "$CHALLENGES" --agent "$agent" --runs 1 --name "testrev-$agent" --only "${REV[@]}")
    [[ $agent != grep ]] && args+=(--model "$MODEL")
    [[ $agent == v1 || $agent == v2 ]] && args+=(--vlm "$VLM")
    python3 main.py "${args[@]}" 2>&1 | tee "logs/testrev-$agent.log"
    RUN_DIR[$agent]=$(grep -m1 -oP '^new run: results/\K\S+' "logs/testrev-$agent.log")
done

for agent in "${AGENTS[@]}"; do
    python3 main.py --resume "${RUN_DIR[$agent]}" --runs 2 --only "${REV[@]}" 2>&1 | tee -a "logs/testrev-$agent.log"
done

for agent in "${AGENTS[@]}"; do
    python3 main.py --resume "${RUN_DIR[$agent]}" --runs 3 --only "${EASY[@]}" 2>&1 | tee -a "logs/testrev-$agent.log"
done

echo "done:"
for agent in "${AGENTS[@]}"; do echo "  $agent -> results/${RUN_DIR[$agent]}"; done
