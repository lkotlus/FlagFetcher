"""Search every file for the flag format (idiotic approach, but "scientific")."""
from __future__ import annotations

import re
import shlex

from harness.env import BudgetExceeded, Environment
from harness.sandbox import ExecResult

from agents.base import Agent

SWEEPS = [
    "grep -raohP {rx} /work",
    "find /work -type f -exec strings -a -n 6 {{}} + | grep -aoP {rx}",
    "find /work -type f -exec strings -a -el -n 6 {{}} + | grep -aoP {rx}",
    "find /work -type f \\( -name '*.gz' -o -name '*.zip' -o -name '*.tar' \\) -exec sh -c "
    "'7z x -so \"$1\" 2>/dev/null' _ {{}} \\; | grep -aoP {rx}",
]


class GrepBaseline(Agent):
    name = "grep"

    def run(self, env: Environment) -> None:
        rx = shlex.quote(env.challenge.flag_format)  # PCRE
        tried: set[str] = set()
        try:
            for sweep in SWEEPS:
                res = env.run_command(sweep.format(rx=rx))
                out = res.output if isinstance(res, ExecResult) else ""
                for cand in dict.fromkeys(out.split()):  # no duplicates, preserve order
                    if cand in tried or not re.fullmatch(env.challenge.flag_format, cand):
                        continue
                    tried.add(cand)
                    env.submit_flag(cand)
                    if env.done:
                        return
        except BudgetExceeded:
            return
