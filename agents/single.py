"""A single agent with an run_command, search_output, and submit_flag."""
from __future__ import annotations

import json
import re

from harness.env import BudgetExceeded, Environment
from harness.llm import LLM, assistant_to_dict
from harness.output_store import OutputStore
from harness.tools import BASE_TOOLS, Tool, ToolContext, ToolKit

from .base import Agent

SYSTEM_PROMPT = """You are FlagFetcher, an expert CTF player solving a challenge inside an isolated Linux sandbox.

Environment:
- Your working directory is /work and holds the challenge files. You may create files there.
- There is no internet access and you cannot install packages.
- Commands run non-interactively with stdin closed and a {timeout}s timeout. Interactive programs (nc, gdb, a python REPL) get EOF immediately, so script interactions instead (pwntools, gdb -batch, here-documents).
- Installed (highlights): python3 (pwntools, angr, z3, pycryptodome, gmpy2, sympy, lief, pefile, volatility3, python-evtx, regipy, oletools, scapy, pyshark, yara, numpy/scipy/opencv/pillow), gdb/gdb-multiarch, radare2, Ghidra headless (analyzeHeadless), pycdc, upx, qemu-user-static, apktool, procyon, wabt; binwalk, foremost, scalpel, sleuthkit (fls, icat), testdisk/photorec, ewf-tools, debugfs, evtxexport, regripper; steghide, stegseek, outguess, stegsnow, zsteg, exiftool, exiv2, pngcheck, imagemagick, ffmpeg, sox, multimon-ng, minimodem; tshark, tcpflow, ngrep; john, hashcat, fcrackzip, pdfcrack, pari-gp, gmp-ecm, RsaCtfTool; wordlist at /usr/share/wordlists/rockyou.txt. Mounting filesystem images is not possible; use debugfs or sleuthkit instead.
- Mounting filesystem images is not possible; use debugfs or sleuthkit (fls, icat) to read them.

Tools:
- run_command: run a bash command. Long output is truncated, and every output gets an id.
- search_output: search the full text of earlier outputs, including truncated or elided parts.
- submit_flag: submit a candidate flag. Submissions are limited, so only submit a flag you actually found or computed, never a guess.

Work methodically: inspect the files, form a hypothesis, test it, and adjust. Your resources are limited, so spend them in proportion to the problem: an easy challenge should not take long, and a hard one may need sustained investigation. Everything you read stays in context and costs tokens on every later turn, so read large outputs selectively (grep, head, specific offsets) instead of dumping them whole. Once you have found or computed a value matching the flag format, submit it unless you have a concrete reason to doubt it. Always respond with a tool call."""

NUDGE = "Respond with a tool call: keep investigating, or call submit_flag if you have the flag."
OUTPUT_ID = re.compile(r"^\[output #(\d+)")


class SingleAgent(Agent):
    name = "v0"
    max_strikes = 3
    keep_recent = 4
    elide_at = 0.70
    elide_to = 0.50

    def __init__(self, llm: LLM, tools: list[Tool] | None = None, system_prompt: str = SYSTEM_PROMPT):
        self.llm = llm
        self.tools = tools or BASE_TOOLS
        self.system_prompt = system_prompt

    def run(self, env: Environment) -> None:
        kit = ToolKit(self.tools, ToolContext(env, OutputStore(self.llm.embed)))
        system = self.system_prompt.format(timeout=env.budget.cmd_timeout_s)
        task = env.task_prompt()
        messages: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": task}]
        env.tracer.log("prompt", system=system, user=task, tools=kit.schemas())

        ctx_state = {"chars": 0}
        strikes = 0
        try:
            while not env.done:
                self._manage_context(env, messages, ctx_state)
                msg = self.llm.chat(env, messages, tools=kit.schemas(), label=self.name)
                messages.append(assistant_to_dict(msg))

                if not msg.tool_calls:
                    strikes += 1
                    if strikes > self.max_strikes:
                        env.stop_reason = "agent_gave_up"
                        return
                    nudge = f"{NUDGE} {env.remaining()}"
                    messages.append({"role": "user", "content": nudge})
                    env.tracer.log("nudge", n=strikes, content=nudge)
                    continue

                executed_any = False
                for tc in msg.tool_calls:
                    if env.done:
                        text = "[not executed: the attempt is over]"
                    else:
                        text, executed = kit.dispatch(tc.function.name, tc.function.arguments)
                        executed_any |= executed
                    content = f"{text}\n{env.remaining()}"
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": content})
                    env.tracer.log("observation", tool_call_id=tc.id, content=content)

                strikes = 0 if executed_any else strikes + 1
                if strikes > self.max_strikes:
                    env.stop_reason = "agent_gave_up"
                    return
        except BudgetExceeded:
            return

    def _manage_context(self, env: Environment, messages: list[dict], state: dict) -> None:
        """A huge mess"""
        chars = sum(len(m.get("content") or "") + len(json.dumps(m.get("tool_calls", ""))) for m in messages)
        if env.last_prompt_tokens and state["chars"]:
            ratio = env.last_prompt_tokens / state["chars"]
            limit = self.llm.cfg.num_ctx
            est = chars * ratio
            if est > self.elide_at * limit:
                tool_idx = [i for i, m in enumerate(messages) if m["role"] == "tool"]
                elided = 0
                for i in tool_idx[:-self.keep_recent] if self.keep_recent else tool_idx:
                    if est <= self.elide_to * limit:
                        break
                    content = messages[i]["content"]
                    if content.startswith("[elided"):
                        continue
                    m = OUTPUT_ID.match(content)
                    ref = f"search_output(query, output_id={m.group(1)})" if m else "search_output(query)"
                    stub = f"[elided to save context; the full output is still reachable with {ref}]"
                    est -= (len(content) - len(stub)) * ratio
                    chars -= len(content) - len(stub)
                    messages[i]["content"] = stub
                    elided += 1
                if elided:
                    env.tracer.log("elided", count=elided, est_tokens_after=int(est), num_ctx=limit)
        state["chars"] = chars
