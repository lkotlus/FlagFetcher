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
from datetime import datetime
from typing import Any
from pathlib import Path

from agents.av import MediaAgent
from agents.base import Agent
from agents.grep_baseline import GrepBaseline
from agents.tooled import ToolAgent
from agents.single import SingleAgent
from harness.challenge import discover
from harness.env import Budget, Environment
from harness.llm import LLM, LLMConfig
from harness.sandbox import Sandbox, cleanup_orphans
from harness.trace import Tracer


RESUME_RESTORES = ("challenges", "agent", "model", "embed_model", "host", "max_tokens",
                   "max_call_tokens", "max_tool_calls", "max_submissions", "wall_clock",
                   "cmd_timeout", "num_ctx", "temperature", "reveal_category", "vlm",
                   "vlm_temperature")

def build_agent(name: str, llm: LLM | None, vlm: LLM | None) -> Agent:
    registry = {
        "grep": lambda: GrepBaseline(),
        "v0": lambda: SingleAgent(llm),  # type: ignore
        "v1": lambda: MediaAgent(llm, vlm),  # type: ignore
        "v2": lambda: ToolAgent(llm, vlm),  # type: ignore
    }
    needs_llm = {"v0", "v1", "v2"}
    needs_vlm = {"v1", "v2"}
    if name not in registry:
        sys.exit(f"unknown agent {name!r}; known: {', '.join(registry)}")
    if name in needs_llm and llm is None:
        sys.exit(f"agent {name!r} needs --model")
    if name in needs_vlm and vlm is None:
        sys.exit(f"agent {name!r} needs --vlm")
    return registry[name]()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--challenges", type=Path)
    p.add_argument("--only", nargs="*", help="challenge ids to run")
    p.add_argument("--agent")
    p.add_argument("--model", help="ollama model tag (required for LLM agents)")
    p.add_argument("--host", default=os.environ.get("FLAGFETCHER_LLM_HOST", "http://10.0.0.223:1234"))
    p.add_argument("--vlm", help="vision model for the AV sub-agent (v1, v2)")
    p.add_argument("--vlm-temperature", type=float, default=0.2, help="low by default: the AV sub-agent transcribes")
    p.add_argument("--vlm-max-tokens", type=int, default=4096, help="output cap per AV call; a report needs a few hundred tokens")
    p.add_argument("--embed-model", default="text-embedding-nomic-embed-text-v1.5")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument(
        "--name",
        help="label for the run directory (default: <agent>-<model>-<set>); a timestamp is always appended"
    )
    p.add_argument(
        "--resume",
        metavar="RUN_DIR",
        help="continue results/RUN_DIR with its saved settings, skipping finished attempts"
    )
    p.add_argument("--out", type=Path, default=Path("results"))
    p.add_argument("--max-tokens", type=int, default=500_000)
    p.add_argument("--max-call-tokens", type=int, default=32_768)
    p.add_argument("--max-tool-calls", type=int, default=200)
    p.add_argument("--max-submissions", type=int, default=3)
    p.add_argument("--wall-clock", type=int, default=3600)
    p.add_argument("--cmd-timeout", type=int, default=60)
    p.add_argument("--num-ctx", type=int, default=32_768)
    p.add_argument("--temperature", type=float, default=0.6)
    p.add_argument("--reveal-category", action="store_true")
    args = p.parse_args()

    saved: dict[str, Any] | None = None
    if args.resume:
        cfg_path = args.out / args.resume / "config.json"
        if not cfg_path.exists():
            sys.exit(f"nothing to resume: {cfg_path} not found")
        saved = json.loads(cfg_path.read_text())
        for k in RESUME_RESTORES:
            if k in saved: #type: ignore
                setattr(args, k, Path(saved[k]) if k == "challenges" else saved[k]) #type: ignore
    if args.challenges is None or args.agent is None:
        p.error("--challenges and --agent are required (unless using --resume)")

    llm = None
    if args.model:
        llm = LLM(LLMConfig(
            model=args.model,
            host=args.host,
            embed_model=args.embed_model,
            num_ctx=args.num_ctx,
            temperature=args.temperature,
            max_tokens=args.max_call_tokens
        ))

    vlm = None
    if args.vlm:
        vlm = LLM(LLMConfig(
            model=args.vlm,
            host=args.host,
            embed_model=args.embed_model,
            num_ctx=args.num_ctx,
            temperature=args.vlm_temperature,
            max_tokens=args.vlm_max_tokens
        ))

    for name, client in (("--model", llm), ("--vlm", vlm)):
        if client is None:
            continue
        try:
            client.client.chat.completions.create(
                model=client.cfg.model, messages=[{"role": "user", "content": "Reply with OK."}], max_tokens=5)
        except Exception as e:
            sys.exit(f"{name} {client.cfg.model} is not usable: {e}")

    agent = build_agent(args.agent, llm, vlm)

    challenges = discover(args.challenges, args.only)
    if saved is not None:
        out_root = args.out / args.resume
        print(f"resuming {out_root}")
    else:
        label = args.name or f"{args.agent}-{(args.model or 'nollm').replace(':', '_').replace('/', '_')}-{args.challenges.name}"
        out_root = args.out / f"{label}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        out_root.mkdir(parents=True, exist_ok=False)
        config: dict[str, Any] = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
        if llm:
            config["model_info"] = llm.describe()
        if vlm:
            config["vlm_info"] = vlm.describe()
        (out_root / "config.json").write_text(json.dumps(config, indent=2))
        print(f"new run: {out_root}")

    budget = Budget(
        max_tokens=args.max_tokens,
        max_tool_calls=args.max_tool_calls,
        max_submissions=args.max_submissions,
        wall_clock_s=args.wall_clock,
        cmd_timeout_s=args.cmd_timeout
    )

    cleanup_orphans()
    total = len(challenges) * args.runs
    done = 0
    for ch in challenges:
        for k in range(args.runs):
            done += 1
            attempt_dir = out_root / ch.id / f"run{k}"
            if (attempt_dir / "result.json").exists():
                print(f"[{done}/{total}] {ch.id} run{k}: already finished, skipping")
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
                print(f"[{done}/{total}] {ch.id} run{k}: INFRA ERROR {e!r} (rerun with --resume {out_root.name} to retry)")
                continue
            result |= {"agent": args.agent, "model": args.model, "run": k}
            tracer.log("attempt_end", **result)
            tracer.close()
            (attempt_dir / "result.json").write_text(json.dumps(result, indent=2))
            mark = "SOLVED" if result["solved"] else result["stop_reason"]
            print(f"[{done}/{total}] {ch.id} run{k}: {mark}  ({result['tool_calls']} calls, {result['wall_s']}s)")


if __name__ == "__main__":
    main()
