"""Model client for all OpenAI compativel models in /v1 on LM Studio. Also
supports Ollama/vLLM/llama.cpp. Context length is fixed by LM Studio when it
loads the model, num_ctx needs to match that setting."""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from openai import OpenAI

from harness.env import Environment


@dataclass
class LLMConfig:
    model: str
    host: str = field(default_factory=lambda: os.environ.get("FLAGFETCHER_LLM_HOST", "http://10.0.0.223:1234"))
    num_ctx: int = 32_768
    temperature: float = 0.6
    seed: int | None = None
    max_tokens: int = 16_384 # per-call ceiling
    timeout_s: float = 900.0
    embed_model: str = "text-embedding-nomic-embed-text-v1.5"


class LLM:
    def __init__(self, cfg: LLMConfig):
        self.cfg = cfg
        self.host = cfg.host.rstrip("/")
        self.client = OpenAI(base_url=self.host + "/v1", api_key="not-needed", timeout=cfg.timeout_s, max_retries=0)

    def describe(self) -> dict[str, Any]:
        url = f"{self.host}/api/v0/models/{urllib.parse.quote(self.cfg.model, safe='/')}"
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                return json.loads(r.read())
        except Exception as e:
            return {"model": self.cfg.model, "describe_error": repr(e)}

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of texts."""
        resp = self.client.embeddings.create(model=self.cfg.embed_model, input=texts)
        return [d.embedding for d in sorted(resp.data, key=lambda d: d.index)]

    def chat(self, env: Environment, messages: list[dict], tools: list | None = None, label: str = "") -> Any:
        kwargs: dict[str, Any] = {"model": self.cfg.model, "messages": messages, "temperature": self.cfg.temperature}
        if tools:
            kwargs["tools"] = tools
        if self.cfg.seed is not None:
            kwargs["seed"] = self.cfg.seed
        if self.cfg.max_tokens:
            remaining = env.budget.max_tokens - (env.tokens_in + env.tokens_out)
            kwargs["max_tokens"] = max(256, min((self.cfg.max_tokens, remaining)))

        t0 = time.monotonic()
        resp = self.client.chat.completions.create(**kwargs)
        choice = resp.choices[0]
        usage = resp.usage
        tin = usage.prompt_tokens if usage else 0
        tout = usage.completion_tokens if usage else 0
        details = getattr(usage, "completion_tokens_details", None) if usage else None
        env.record_llm(
            tin, tout, label=label, model=self.cfg.model, duration=round(time.monotonic() - t0, 2),
            finish_reason=choice.finish_reason,
            reasoning_tokens=getattr(details, "reasoning_tokens", None),
            response=choice.message.model_dump(exclude_none=True),
        )
        if tin >= self.cfg.num_ctx * 0.95:
            env.tracer.log("warning", msg=f"prompt ({tin} tok) is near the loaded context ({self.cfg.num_ctx}); server may truncate")
        if choice.finish_reason == "length":
            env.tracer.log("warning", msg="generation hit max_tokens / context limit mid-response")

        choice.message._ff_finish = choice.finish_reason
        return choice.message


def assistant_to_dict(msg: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
    if msg.tool_calls:
        d["tool_calls"] = [
            {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
            for tc in msg.tool_calls
        ]
    return d
