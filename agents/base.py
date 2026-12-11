"""I LOVE ABC I LOVE ABC I LOVE ABV"""
from __future__ import annotations

from abc import ABC, abstractmethod

from harness.env import Environment


class Agent(ABC):
    """Give an agent an Environment, it'll work until env.done. Don't give
    an agent an Environment, and idk it'll like quit or smth shut up. Just
    an ABC for an agent, it's pretty self-explanatory."""

    name: str = "base"

    @abstractmethod
    def run(self, env: Environment) -> None: ...
