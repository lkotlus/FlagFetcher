#!/usr/bin/env bash
set -euo pipefail

RUN_DIRS=(test-grep-20261213-012139 test-v0-20261213-012151 test-v1-20261213-050208 test-v2-20261213-083839)
mkdir -p logs

CHALLENGES=$(jq -r .challenges "results/${RUN_DIRS[0]}/config.json")
EASY=$(cd "$CHALLENGES" && for c in */; do c=${c%/}; [ "$(jq -r .difficulty "$c/challenge.json" 2>/dev/null)" = easy ] && echo "$c"; done; true)

for d in "${RUN_DIRS[@]}"; do
    python3 main.py --resume "$d" --runs 2 2>&1 | tee -a "logs/${d%-*-*}.log"
done

for d in "${RUN_DIRS[@]}"; do
    python3 main.py --resume "$d" --runs 3 --only $EASY 2>&1 | tee -a "logs/${d%-*-*}.log"
done
