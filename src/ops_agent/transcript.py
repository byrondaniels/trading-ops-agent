"""Transcript recording and printing for an agent run.

Every step — model text, each tool call with its input, and each tool result —
is recorded as a TranscriptEntry so a run can be printed for a human or
inspected in tests.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class TranscriptEntry:
    kind: str  # "assistant_text" | "tool_call" | "tool_result" | "final"
    text: str | None = None
    tool_name: str | None = None
    tool_input: dict[str, Any] | None = None
    ok: bool | None = None


@dataclass
class Transcript:
    entries: list[TranscriptEntry] = field(default_factory=list)

    def add_assistant_text(self, text: str) -> None:
        if text.strip():
            self.entries.append(TranscriptEntry(kind="assistant_text", text=text))

    def add_tool_call(self, name: str, tool_input: dict[str, Any]) -> None:
        self.entries.append(TranscriptEntry(kind="tool_call", tool_name=name, tool_input=tool_input))

    def add_tool_result(self, name: str, ok: bool, content: str) -> None:
        self.entries.append(TranscriptEntry(kind="tool_result", tool_name=name, ok=ok, text=content))

    def add_final(self, text: str) -> None:
        self.entries.append(TranscriptEntry(kind="final", text=text))

    def tool_calls(self) -> list[TranscriptEntry]:
        return [e for e in self.entries if e.kind == "tool_call"]


def _truncate(text: str, limit: int = 800) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n… ({len(text) - limit} more chars)"


def render(transcript: Transcript, *, verbose: bool = False) -> str:
    """Render the transcript as human-readable text.

    In non-verbose mode, tool results are truncated. The final answer is always
    shown in full.
    """
    lines: list[str] = []
    for entry in transcript.entries:
        if entry.kind == "assistant_text":
            lines.append(f"\n[assistant] {entry.text.strip()}")
        elif entry.kind == "tool_call":
            args = json.dumps(entry.tool_input or {}, sort_keys=True)
            lines.append(f"\n[tool call] {entry.tool_name}({args})")
        elif entry.kind == "tool_result":
            status = "ok" if entry.ok else "ERROR"
            body = entry.text or ""
            if not verbose:
                body = _truncate(body)
            lines.append(f"[tool result: {status}]\n{body}")
        elif entry.kind == "final":
            lines.append(f"\n{'=' * 60}\n[answer]\n{entry.text.strip()}")
    return "\n".join(lines).strip()
