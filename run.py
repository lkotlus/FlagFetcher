"""FlagFetcher.

To run:
    python3 run.py --challenges [CHALLENGES_DIR] --agent [AGENT_NAME] --model [MODEL] --runs [N_RUNS]

Results go to results/[RUN_NAME]/[CHALLENGE]/run[K]/{trace.jsonl,result.json}. Runs can be resumed.
"""
from __future__ import annotations

import argparse
import json
import sys
import os
import traceback
from typing import Any
from pathlib import Path

from agents.base import Agent
from agents.grep_baseline import GrepBaseline
from harness.challenge import discover
from harness.env import Budget, Environment
from harness.llm import LLM, LLMConfig
from harness.sandbox import Sandbox, cleanup_orphans
from harness.trace import Tracer


def build_agent(name: str, llm: LLM | None) -> Agent:
    registry = {
        "grep": lambda: GrepBaseline(),
    }
    if name not in registry:
        sys.exit(f"unknown agent {name!r}; known: {', '.join(registry)}")
    return registry[name]()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--challenges", type=Path, required=True)
    p.add_argument("--only", nargs="*", help="challenge ids to run")
    p.add_argument("--agent", required=True)
    p.add_argument("--model", help="ollama model tag (required for LLM agents)")
    p.add_argument("--host", default=os.environ.get("FLAGFETCHER_LLM_HOST", "http://10.0.0.223:1234"))
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--name", help="results subdirectory (default: <agent>-<model>-<set>)")
    p.add_argument("--out", type=Path, default=Path("results"))
    p.add_argument("--max-tool-calls", type=int, default=40)
    p.add_argument("--max-submissions", type=int, default=3)
    p.add_argument("--wall-clock", type=int, default=1800)
    p.add_argument("--cmd-timeout", type=int, default=60)
    p.add_argument("--num-ctx", type=int, default=32768)
    p.add_argument("--temperature", type=float, default=0.6)
    p.add_argument("--reveal-category", action="store_true")
    args = p.parse_args()

    llm = None
    if args.model:
        llm = LLM(LLMConfig(model=args.model, host=args.host, num_ctx=args.num_ctx, temperature=args.temperature))
    agent = build_agent(args.agent, llm)

    challenges = discover(args.challenges, args.only)
    name = args.name or f"{args.agent}-{(args.model or 'nollm').replace(':', '_').replace('/', '_')}-{args.challenges.name}"
    out_root = args.out / name
    out_root.mkdir(parents=True, exist_ok=True)
    config: dict[str, Any] = {k: str(v) for k, v in vars(args).items()}
    if llm:
        config["model_info"] = llm.describe()
    (out_root / "config.json").write_text(json.dumps(config, indent=2))
    budget = Budget(args.max_tool_calls, args.max_submissions, args.wall_clock, args.cmd_timeout)

    cleanup_orphans()
    total = len(challenges) * args.runs
    done = 0
    for ch in challenges:
        for k in range(args.runs):
            done += 1
            attempt_dir = out_root / ch.id / f"run{k}"
            if (attempt_dir / "result.json").exists():
                print(f"[{done}/{total}] {ch.id} run{k}: cached")
                continue
            attempt_dir.mkdir(parents=True, exist_ok=True)
            (attempt_dir / "trace.jsonl").unlink(missing_ok=True)
            tracer = Tracer(attempt_dir / "trace.jsonl")
            tracer.log("attempt_start", challenge=ch.id, agent=args.agent, model=args.model, run=k)
            result: dict
            try:
                with Sandbox(ch) as sb:
                    env = Environment(ch, sb, tracer, budget, reveal_category=args.reveal_category)
                    try:
                        agent.run(env)
                        result = env.summary()
                    except Exception as e:
                        tracer.log("agent_error", error=repr(e), tb=traceback.format_exc())
                        result = env.summary() | {"stop_reason": "agent_error", "error": repr(e)}
            except Exception as e:
                tracer.log("infra_error", error=repr(e), tb=traceback.format_exc())
                tracer.close()
                print(f"[{done}/{total}] {ch.id} run{k}: INFRA ERROR {e!r} (not cached; will retry next launch)")
                continue
            result |= {"agent": args.agent, "model": args.model, "run": k}
            tracer.log("attempt_end", **result)
            tracer.close()
            (attempt_dir / "result.json").write_text(json.dumps(result, indent=2))
            mark = "SOLVED" if result["solved"] else result["stop_reason"]
            print(f"[{done}/{total}] {ch.id} run{k}: {mark}  ({result['tool_calls']} calls, {result['wall_s']}s)")


if __name__ == "__main__":
    main()
