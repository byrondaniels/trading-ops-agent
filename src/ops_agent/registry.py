"""Pluggable tool registry.

A tool is a thin wrapper that shells out to a configurable, JSON-emitting CLI
command and returns parsed JSON. The registry:

  - holds a set of Tool definitions,
  - renders them as Anthropic tool schemas for the agent loop,
  - dispatches a tool call by name and returns the parsed result.

READ-ONLY GUARANTEE: the registry only ever exposes commands you register on it.
The reference adapter (`weekend_trader.py`) registers exclusively read/diagnostic
commands. Nothing in the loop or registry can invoke a command that was not
registered, so the agent cannot mutate state.
"""

from __future__ import annotations

import json
import shlex
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolResult:
    """Outcome of running a tool. `ok=False` carries an error for the model."""

    ok: bool
    data: Any = None
    error: str | None = None

    def to_model_content(self) -> str:
        """Serialize for a tool_result block sent back to Claude."""
        if self.ok:
            return json.dumps(self.data, indent=2, default=str)
        return json.dumps({"error": self.error}, indent=2)


# A runner takes the resolved argv list and returns a ToolResult. Injected so
# tests can supply canned JSON without a real subprocess.
Runner = Callable[[Sequence[str]], ToolResult]


@dataclass
class Tool:
    """One diagnostic command exposed to the agent."""

    name: str
    """Tool name the model calls (e.g. "explain_symbol")."""
    description: str
    input_schema: dict[str, Any]
    argv_builder: Callable[[Mapping[str, Any]], list[str]]
    """Maps validated tool input → CLI argument list (the subcommand + flags)."""

    def to_anthropic_schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }


def default_subprocess_runner(argv: Sequence[str], *, timeout: int = 60) -> ToolResult:
    """Run argv, expect JSON on stdout, return a parsed ToolResult.

    A non-zero exit, a timeout, a missing binary, or unparseable stdout all
    become `ok=False` with an error message rather than an exception — the loop
    hands that error back to the model to react to.
    """
    try:
        proc = subprocess.run(
            list(argv),
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        return ToolResult(ok=False, error=f"command not found: {exc}")
    except subprocess.TimeoutExpired:
        return ToolResult(ok=False, error=f"command timed out after {timeout}s: {shlex.join(argv)}")

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return ToolResult(ok=False, error=f"command exited {proc.returncode}: {detail[:1000]}")

    stdout = proc.stdout.strip()
    if not stdout:
        return ToolResult(ok=False, error="command produced no output")
    try:
        return ToolResult(ok=True, data=json.loads(stdout))
    except json.JSONDecodeError as exc:
        return ToolResult(ok=False, error=f"command output was not valid JSON: {exc}; got: {stdout[:500]}")


@dataclass
class ToolRegistry:
    """Holds tools and a command prefix; dispatches calls to a runner."""

    command_prefix: list[str]
    """Base argv for every tool, e.g. ["weekend-trader", "codex"]."""
    runner: Runner = field(default=default_subprocess_runner)
    _tools: dict[str, Tool] = field(default_factory=dict)

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def names(self) -> list[str]:
        return sorted(self._tools)

    def anthropic_tools(self) -> list[dict[str, Any]]:
        """Tool schemas for the Anthropic `tools` request field."""
        return [self._tools[name].to_anthropic_schema() for name in self.names()]

    def dispatch(self, name: str, tool_input: Mapping[str, Any]) -> ToolResult:
        """Resolve `name`, build argv, and run it. Unknown tool → error result."""
        tool = self._tools.get(name)
        if tool is None:
            return ToolResult(
                ok=False,
                error=f"unknown tool: {name!r}. Available: {', '.join(self.names())}",
            )
        try:
            argv = [*self.command_prefix, *tool.argv_builder(tool_input)]
        except Exception as exc:  # noqa: BLE001 - bad input becomes a model-visible error
            return ToolResult(ok=False, error=f"could not build command for {name}: {exc}")
        return self.runner(argv)
