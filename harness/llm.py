"""Just a wee lil' Ollama wrapper. We're just handling the ctx window."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any

import ollama

from .env import Environment


@dataclass
class LLMConfig:
    model: str
    host: str = field(default_factory=lambda: os.environ.get("OLLAMA_HOST", "http://localhost:11434"))
    num_ctx: int = 32768
    temperature: float = 0.6
    seed: int | None = None  # set to None if you want variance
    think: bool | None = None  # for if you can toggle reasoning


class LLM:
    def __init__(self, cfg: LLMConfig):
        self.cfg = cfg
        self.client = ollama.Client(host=cfg.host)

    def chat(self, env: Environment, messages: list[dict], tools: list | None = None, label: str = "") -> Any:
        opts: dict[str, Any] = {"num_ctx": self.cfg.num_ctx, "temperature": self.cfg.temperature}
        if self.cfg.seed is not None:
            opts["seed"] = self.cfg.seed
        kwargs: dict[str, Any] = {}
        if self.cfg.think is not None:
            kwargs["think"] = self.cfg.think

        t0 = time.monotonic()
        resp = self.client.chat(model=self.cfg.model, messages=messages, tools=tools, options=opts, **kwargs)
        tin, tout = resp.prompt_eval_count or 0, resp.eval_count or 0
        env.record_llm(
            tin, tout, label=label, model=self.cfg.model, duration=round(time.monotonic() - t0, 2),
            response=resp.message.model_dump(exclude_none=True),
        )
        if tin >= self.cfg.num_ctx * 0.95:
            env.tracer.log("warning", msg=f"prompt ({tin} tok) is at the num_ctx limit; context is being truncated")
        return resp.message
