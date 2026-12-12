"""Vector db store of each attempts tool output. Searchable by substring and
embedding similarity. Useful and good for context."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

CHUNK_CHARS = 1500
CHUNK_OVERLAP = 200
MAX_CHUNKS_PER_OUTPUT = 400
EXACT_WINDOW = 300
TOP_K = 4
EMBED_BATCH = 64

EmbedFn = Callable[[list[str]], list[list[float]]]


@dataclass
class Chunk:
    output_id: int
    start: int
    text: str
    vec: list[float] | None = None


def _normalize(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


class OutputStore:
    def __init__(self, embed_fn: EmbedFn | None = None):
        self.outputs: dict[int, tuple[str, str]] = {}  # id -> (source label, full text)
        self.chunks: list[Chunk] = []
        self.embed_fn = embed_fn

    def add(self, source: str, text: str) -> int:
        oid = len(self.outputs) + 1
        self.outputs[oid] = (source, text)
        step = CHUNK_CHARS - CHUNK_OVERLAP
        for i, start in enumerate(range(0, len(text), step)):
            if i >= MAX_CHUNKS_PER_OUTPUT:
                break
            piece = text[start:start + CHUNK_CHARS]
            if piece.strip():
                self.chunks.append(Chunk(oid, start, piece))
        return oid

    def _embed_pending(self) -> None:
        """Outputs are only embedded the first time a search needs them (lazy)."""
        pending = [c for c in self.chunks if c.vec is None]
        for i in range(0, len(pending), EMBED_BATCH):
            batch = pending[i:i + EMBED_BATCH]
            vecs = self.embed_fn(["search_document: " + c.text for c in batch])  # type: ignore
            for c, v in zip(batch, vecs):
                c.vec = _normalize(v)

    def search(self, query: str, output_id: int | None = None, k: int = TOP_K) -> str:
        if not self.outputs:
            return "No outputs stored yet."
        if output_id is not None and output_id not in self.outputs:
            return f"No output #{output_id}. Valid ids are 1..{len(self.outputs)}."
        ids = [output_id] if output_id is not None else list(self.outputs)
        hits: list[tuple[int, int, int, str]] = []

        q = query.lower()
        for oid in ids:
            low = self.outputs[oid][1].lower()
            pos = low.find(q) if q else -1
            while pos != -1 and len(hits) < k:
                hits.append((oid, max(0, pos - EXACT_WINDOW), pos + len(q) + EXACT_WINDOW, "exact"))
                pos = low.find(q, pos + len(q) + EXACT_WINDOW)
            if len(hits) >= k:
                break

        note = ""
        if len(hits) < k and self.embed_fn is not None:
            try:
                self._embed_pending()
                qv = _normalize(self.embed_fn(["search_query: " + query])[0])
                cands = sorted(
                    (c for c in self.chunks if c.output_id in ids and c.vec is not None),
                    key=lambda c: -_dot(qv, c.vec), #type: ignore
                )
                for c in cands:
                    if len(hits) >= k:
                        break
                    end = c.start + len(c.text)
                    if any(h[0] == c.output_id and h[1] < end and c.start < h[2] for h in hits):
                        continue
                    hits.append((c.output_id, c.start, end, "semantic"))
            except Exception as e:
                note = f"\n[semantic search unavailable ({type(e).__name__}); exact matches only]"

        if not hits:
            return f"No matches for {query!r}.{note}"
        parts = []
        for oid, s, e, kind in hits:
            src, text = self.outputs[oid]
            parts.append(f"--- output #{oid} ({src[:80]}) chars {s}-{min(e, len(text))} [{kind}]\n{text[s:e]}")
        return "\n".join(parts) + note
