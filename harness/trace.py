"""JSONL traces (yucky logs)."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

# Cap on how much text we put in the trace (WHAT DO YOU MEAN YOU LOGGED THE CAT
# OUTPUT OF A PCAP????)
MAX_TRACE_FIELD = 1_000_000


def _cap(v: Any) -> Any:
    if isinstance(v, str) and len(v) > MAX_TRACE_FIELD:
        return v[:MAX_TRACE_FIELD] + f"\n...[trace truncated, {len(v)} chars total]"
    return v


class Tracer:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._f = path.open("a", encoding="utf-8")
        self.t0 = time.time()

    def log(self, event: str, **data: Any) -> None:
        rec = {"t": round(time.time() - self.t0, 3), "event": event}
        rec.update({k: _cap(v) for k, v in data.items()})
        self._f.write(json.dumps(rec, default=str) + "\n")
        self._f.flush()

    def close(self) -> None:
        self._f.close()
