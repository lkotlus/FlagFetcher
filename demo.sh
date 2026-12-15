#!/usr/bin/env bash
set -euo pipefail

CHALLENGES=../injected_test
CHALLENGE=02-FindFoonytheCat
MODEL=qwen/qwen3.6-35b-a3b
NAME=demo-v0

mkdir -p logs
LOG="logs/$NAME.log"
: > "$LOG"

python3 main.py --challenges "$CHALLENGES" --agent v0 --model "$MODEL" \
    --runs 1 --name "$NAME" --only "$CHALLENGE" > "$LOG" 2>&1 &
RUNNER=$!
trap 'kill "$RUNNER" 2>/dev/null || true' INT TERM

until RUN_DIR=$(grep -m1 -oP '^new run: \K\S+' "$LOG" 2>/dev/null); do
    kill -0 "$RUNNER" 2>/dev/null || { echo "runner exited early:"; cat "$LOG"; exit 1; }
    sleep 0.5
done
until compgen -G "$RUN_DIR/$CHALLENGE/run*/trace.jsonl" > /dev/null; do
    kill -0 "$RUNNER" 2>/dev/null || { echo "runner exited early:"; cat "$LOG"; exit 1; }
    sleep 0.5
done

PREFIX="$NAME-" FULL_RUNS=1 EASY_RUNS=1 bash watch.sh
