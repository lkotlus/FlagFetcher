"""Challenge discovery and metadata handling.

The layout of the challenges directory you point to must be:
    challenges/ID_HERE/
        challenge.json      # metadata and flag, never shown to the agent
        files/              # handed to the agent through a read-only mount (copied to /work)
        service/            # optional Dockerfile for a remote service (should you have a remote challenge)
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

CATEGORIES = ("rev", "forensics", "crypto")
DIFFICULTIES = ("easy", "medium", "hard")
META_FILE = "challenge.json"


@dataclass(frozen=True)
class Service:
    build_dir: Path
    port: int
    hostname: str = "chal"


@dataclass(frozen=True)
class Challenge:
    id: str
    root: Path
    name: str
    category: str
    difficulty: str
    description: str
    flag: str
    flag_format: str  # PCRE-compative regex
    service: Service | None = None

    @property
    def files_dir(self) -> Path | None:
        d = self.root / "files"
        return d if d.is_dir() else None

    def check_flag(self, candidate: str) -> bool:
        return candidate.strip() == self.flag

    def matches_format(self, candidate: str) -> bool:
        return re.fullmatch(self.flag_format, candidate.strip()) is not None

    @classmethod
    def load(cls, root: Path) -> "Challenge":
        meta = json.loads((root / META_FILE).read_text())
        cid = root.name

        def need(key: str):
            if key not in meta:
                raise ValueError(f"{cid}: {META_FILE} missing '{key}'")
            return meta[key]

        category, difficulty = need("category"), need("difficulty")
        if category not in CATEGORIES:
            raise ValueError(f"{cid}: category must be one of {CATEGORIES}, got {category!r}")
        if difficulty not in DIFFICULTIES:
            raise ValueError(f"{cid}: difficulty must be one of {DIFFICULTIES}, got {difficulty!r}")

        flag, fmt = str(need("flag")).strip(), need("flag_format")
        if re.fullmatch(fmt, flag) is None:  # catch typos
            raise ValueError(f"{cid}: flag does not match its own flag_format")

        service = None
        if svc := meta.get("service"):
            build_dir = root / svc.get("build", "service")
            if not (build_dir / "Dockerfile").exists():
                raise ValueError(f"{cid}: service build dir {build_dir} has no Dockerfile")
            service = Service(build_dir, int(svc["port"]), svc.get("hostname", "chal"))

        if not (root / "files").is_dir() and service is None:
            raise ValueError(f"{cid}: needs a files/ directory, a service, or both")

        return cls(
            id=cid,
            root=root,
            name=meta.get("name", cid),
            category=category,
            difficulty=difficulty,
            description=str(need("description")).strip(),
            flag=flag,
            flag_format=fmt,
            service=service,
        )


def discover(root: Path, only: list[str] | None = None) -> list[Challenge]:
    """Load every challenge (optionally filter by id)."""
    dirs = sorted(p for p in root.iterdir() if (p / META_FILE).exists())
    if only:
        dirs = [p for p in dirs if p.name in set(only)]
    return [Challenge.load(p) for p in dirs]
