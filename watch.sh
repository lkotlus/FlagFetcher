#!/usr/bin/env bash
# Vibe coded progress checker
JQ='
def k: if . >= 1000 then "\((. / 100 | floor) / 10)k" else tostring end;
def dur: (. | tonumber | floor) as $s | if $s >= 60 then "\($s / 60 | floor)m\($s % 60)s" else "\($s)s" end;
def block($n): split("\n") | (if length > $n then .[:$n] + ["... (\(length - $n) more lines)"] else . end) | map("      " + .) | join("\n");
def parsed: try fromjson catch .;
def args: parsed | if type == "object" then (if has("command") then .command else (to_entries | map("\(.key): \(.value | tostring)") | join("\n")) end) else tostring end;
foreach inputs as $e ({tok: 0, calls: 0, subs: 0, pending: 0};
  if $e.event == "llm_call" then .tok += ($e.tokens_in + $e.tokens_out) | .pending = (if $e.label == "av" then .pending else ($e.response.tool_calls // [] | length) end)
  elif $e.event == "tool_call" then .calls = $e.n | .pending -= 1 | (if $e.tool == "submit_flag" then .subs += 1 else . end)
  else . end;
  (if $e.event == "llm_call" then
    "\n== [\($e.label) \($c) \($r)] \($e.t | dur) elapsed | \($e.tokens_in | k) in / \($e.tokens_out | k) out | \($e.duration)s"
    + " | total \(.tok | k) / \($budget | k) (\(100 * .tok / $budget | floor)%) | \(.calls) tool calls | \(.subs)/\($maxsub) submissions"
    + (($e.response.content // "" | gsub("^\\s+|\\s+$"; "")) | if . == "" then "" else "\n" + . end)
    + (($e.response.tool_calls // []) | map(
        if .function.name == "submit_flag" then "\n  FLAG >> \(.function.arguments | parsed | .flag? // .)"
        else "\n  -> \(.function.name)\n" + (.function.arguments | args | block(25)) end) | join(""))
  elif $e.event == "tool_call" and $e.tool == "submit_flag" then
    "  FLAG << \($e.args.flag): \($e.result // $e.error)"
  elif $e.event == "tool_call" then
    "  <- \($e.tool) (\($e.duration)s)\n" + (($e.result // $e.error // "") | (if type == "object" then .output else . end) | tostring | block(20))
  elif $e.event == "attempt_end" then
    "\n==== \($c) \($r): \(if $e.solved then "SOLVED" else $e.stop_reason end) | \($e.wall_s | dur) | \($e.tool_calls) calls | \($e.tokens_total | k) tokens | \($e.submissions)/\($maxsub) submissions"
  else empty end),
  (if ($e.event == "llm_call" and $e.label != "av" and .pending == 0) or ($e.event == "tool_call" and .pending == 0) or $e.event == "attempt_end"
   then "__PROGRESS__" else empty end))
'
follow() {
    set +m  # AGENTMSG: keep this pipeline in the follower's own process group, so the watcher can kill it as one
    local f=$1 c r cfg b m
    c=$(basename "$(dirname "$(dirname "$f")")"); r=$(basename "$(dirname "$f")")
    cfg="$(dirname "$(dirname "$(dirname "$f")")")/config.json"
    b=$(jq '.max_tokens // 500000' "$cfg" 2>/dev/null || echo 500000)
    m=$(jq '.max_submissions // 3' "$cfg" 2>/dev/null || echo 3)
    tail -n +1 -F "$f" 2>/dev/null | jq -nr --unbuffered --arg c "$c" --arg r "$r" --argjson budget "$b" --argjson maxsub "$m" "$JQ" |
        while IFS= read -r line; do
            if [ "$line" = "__PROGRESS__" ]; then progress; else printf '%s\n' "$line"; fi
        done
}
# AGENTMSG: overall progress across the newest run of each config: FULL_RUNS per challenge, EASY_RUNS for easy ones,
# AGENTMSG: with a time estimate from each config's average attempt time per difficulty
PREFIX=${PREFIX:-test-}
FULL_RUNS=${FULL_RUNS:-2}
EASY_RUNS=${EASY_RUNS:-3}
progress() {
    python3 - "$PREFIX" "$FULL_RUNS" "$EASY_RUNS" <<'PY'
import json, sys
from pathlib import Path
prefix, full, easy_runs = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
newest = {}
for d in sorted(Path("results").glob(prefix + "*")):
    if (d / "config.json").exists():
        newest[d.name.rsplit("-", 2)[0]] = d
parts, done_all, want_all, eta = [], 0, 0, 0.0
for group, d in sorted(newest.items()):
    cfg = json.loads((d / "config.json").read_text())
    root = Path(cfg["challenges"])
    ids = cfg.get("only") or sorted(p.name for p in root.iterdir() if (p / "challenge.json").exists())
    fin = want = 0
    walls, remaining = {}, []
    for c in ids:
        try:
            diff = json.loads((root / c / "challenge.json").read_text())["difficulty"]
        except Exception:
            diff = "?"
        target = easy_runs if diff == "easy" else full
        want += target
        for k in range(target):
            f = d / c / f"run{k}" / "result.json"
            if f.exists():
                fin += 1
                walls.setdefault(diff, []).append(json.loads(f.read_text())["wall_s"])
            else:
                remaining.append(diff)
    every = [w for ws in walls.values() for w in ws]
    fallback = sum(every) / len(every) if every else 0
    eta += sum(sum(walls[x]) / len(walls[x]) if walls.get(x) else fallback for x in remaining)
    parts.append(f"{group[len(prefix):]} {fin}/{want}")
    done_all, want_all = done_all + fin, want_all + want
print(f"progress: {' | '.join(parts)} | total {done_all}/{want_all} | ~{int(eta) // 3600}h{int(eta) % 3600 // 60:02d}m left")
PY
}
if [ "${1:-}" = "--progress" ]; then progress; exit; fi
if [ "${1:-}" = "--once" ]; then follow "$(ls -t results/*/*/run*/trace.jsonl | head -1)"; exit; fi
# AGENTMSG: job control puts each follower (tail | jq | read loop) in its own process group, so one kill stops all of it
set -m
last=; p=
trap '[ -n "$p" ] && kill -- -"$p" 2>/dev/null; exit' INT TERM
while :; do
    f=$(ls -t results/*/*/run*/trace.jsonl 2>/dev/null | head -1)
    if [ -n "$f" ] && [ "$f" != "$last" ]; then
        [ -n "$p" ] && kill -- -"$p" 2>/dev/null
        echo -e "\n################ $f"
        follow "$f" & p=$!
        last=$f
    fi
    sleep 5
done
