"""Tool definitions shared by every agent version.

A tool's fn holds only its own logic and returns the text the model sees.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from harness.env import Environment
from harness.output_store import OutputStore

HEAD_CHARS = 3000
TAIL_CHARS = 1000


@dataclass
class ToolContext:
    env: Environment
    store: OutputStore


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    fn: Callable[..., str]  # fn(ctx, **args) returns text shown to the model

    def schema(self) -> dict[str, Any]:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.parameters}}


def show_output(ctx: ToolContext, source: str, text: str) -> tuple[int, str]:
    """Store full text in vector db, return the output ID and truncated text
    for the model."""
    oid = ctx.store.add(source, text)
    if len(text) <= HEAD_CHARS + TAIL_CHARS + 200:
        return oid, text
    view = (
        text[:HEAD_CHARS]
        + f"\n\n...[output #{oid} truncated: {len(text)} chars total, showing the first {HEAD_CHARS} "
        f"and last {TAIL_CHARS}. Use search_output(query, output_id={oid}) to find the rest]...\n\n"
        + text[-TAIL_CHARS:]
    )
    return oid, view


def _run_command(ctx: ToolContext, command: str) -> str:
    t = ctx.env.budget.cmd_timeout_s
    res = ctx.env.sandbox.exec(command, timeout=t)
    oid, view = show_output(ctx, f"$ {command}", res.output)
    ctx.env.tracer.log("command_output", output_id=oid, exit_code=res.exit_code,
                       timed_out=res.timed_out, output=res.output)
    status = f"exit code {res.exit_code}" + (f", killed after {t}s timeout" if res.timed_out else "")
    return f"[output #{oid}, {status}]\n{view if view.strip() else '(no output)'}"


def _submit_flag(ctx: ToolContext, flag: str) -> str:
    return ctx.env.judge_flag(flag)


def _search_output(ctx: ToolContext, query: str, output_id: int | None = None) -> str:
    return ctx.store.search(query, output_id)


RUN_COMMAND = Tool(
    "run_command",
    "Run a bash command in /work inside the sandbox and return its exit code and output. "
    "Output longer than a few thousand characters is truncated but stored under an output id.",
    {"type": "object", "properties": {"command": {"type": "string", "description": "bash command line"}},
     "required": ["command"]},
    _run_command,
)
SUBMIT_FLAG = Tool(
    "submit_flag",
    "Submit a candidate flag. Returns CORRECT or INCORRECT. Submissions are limited.",
    {"type": "object", "properties": {"flag": {"type": "string"}}, "required": ["flag"]},
    _submit_flag,
)
SEARCH_OUTPUT = Tool(
    "search_output",
    "Search the full text of earlier tool outputs, including truncated or elided parts. "
    "Exact substring matches are returned first, then semantically similar passages.",
    {"type": "object", "properties": {
        "query": {"type": "string", "description": "text to find, or a description of what you are looking for"},
        "output_id": {"type": "integer", "description": "restrict the search to one output id (optional)"},
    }, "required": ["query"]},
    _search_output,
)
BASE_TOOLS = [RUN_COMMAND, SUBMIT_FLAG, SEARCH_OUTPUT]


class ToolKit:
    def __init__(self, tools: list[Tool], ctx: ToolContext):
        self.ctx = ctx
        self.by_name = {t.name: t for t in tools}

    def schemas(self) -> list[dict[str, Any]]:
        return [t.schema() for t in self.by_name.values()]

    def dispatch(self, name: str, raw_args: str | dict | None) -> tuple[str, bool]:
        """Returns text for the model and whether a tool ran. Malformed calls are
        reported without spending budget."""
        tool = self.by_name.get(name)
        if tool is None:
            return f"[error] unknown tool {name!r}; available: {', '.join(self.by_name)}", False
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
        except json.JSONDecodeError as e:
            return f"[error] arguments were not valid JSON ({e}); resend the call", False
        if not isinstance(args, dict):
            return "[error] arguments must be a JSON object", False
        result = self.ctx.env.tool_call(name, args, lambda: tool.fn(self.ctx, **args))
        return (result if isinstance(result, str) else str(result)), True
