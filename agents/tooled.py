"""Same as v1, but additional tools."""
from __future__ import annotations

from harness.llm import LLM
from harness.structured_tools import STRUCTURED_TOOLS

from agents.av import MediaAgent

TOOL_LINES = """- triage: one-call overview of a file or directory (type, entropy, metadata, embedded data, flag-format matches, strings).
- disk_files: list every file in a disk or filesystem image, deleted ones included, or extract one by path or inode.
- decompile: decompile a program to source; the decompiler is chosen from the file type.
- transform: apply a chain of decodings (base64, hex, rot, xor, decompression, ...) to a file, an output id or literal text, or search chains with the recipe magic. Use it instead of retyping data.
- edit_file: replace an exact snippet in a text file, to fix a script without rewriting it.
"""


class ToolAgent(MediaAgent):
    name = "v2"

    def __init__(self, llm: LLM, vlm: LLM):
        super().__init__(llm, vlm, extra_tools=STRUCTURED_TOOLS, extra_lines=TOOL_LINES)
