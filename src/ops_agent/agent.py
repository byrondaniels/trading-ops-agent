"""The agent loop: Claude + a read-only tool registry.

A manual agentic loop (rather than the SDK tool runner) so we control the
iteration guard, tool-error handling, and transcript recording explicitly.

Flow per iteration:
  1. Call Claude with the running message history and the registry's tools.
  2. Record any assistant text.
  3. If Claude stopped without a tool call, we're done — record the final answer.
  4. Otherwise dispatch each requested tool via the registry (which shells out
     to the JSON CLI), record the call and result, and feed all results back.
  5. Repeat, up to `max_iterations`.

Tool errors never crash the loop: a failed tool returns a tool_result with
is_error=True so the model can react (retry differently, or explain the gap).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from .registry import ToolRegistry
from .transcript import Transcript

DEFAULT_MODEL = os.environ.get("OPS_AGENT_MODEL", "claude-sonnet-5")
DEFAULT_MAX_ITERATIONS = 8

SYSTEM_PROMPT = """You are an operations assistant for a systematic trading system.

You answer questions about the system's state by calling READ-ONLY diagnostic \
tools that return structured JSON. You cannot change anything — every tool only \
inspects state. Do not claim to have fixed, deployed, restarted, or modified \
anything; recommend actions in words instead.

How to work:
- Start broad when unsure (a status or data-gaps tool orients you), then drill \
into the specific symbol, signal, or job the question is about.
- Prefer the most specific tool for the question. For "why is symbol X on/off a \
list", explain the symbol. For "why did we buy/sell X", explain the signal.
- Base every claim on the JSON a tool actually returned. Quote the field that \
supports it. If a tool errors or the data is missing, say so plainly rather \
than guessing.
- When you have enough information, give a direct answer. Do not call more tools \
than the question needs."""


@dataclass
class AgentResult:
    answer: str
    transcript: Transcript
    iterations: int
    stopped_reason: str  # "end_turn" | "max_iterations"


def _text_from_content(content: list[Any]) -> str:
    parts = []
    for block in content:
        if getattr(block, "type", None) == "text":
            parts.append(block.text)
    return "".join(parts).strip()


def _tool_use_blocks(content: list[Any]) -> list[Any]:
    return [b for b in content if getattr(b, "type", None) == "tool_use"]


def run_agent(
    question: str,
    registry: ToolRegistry,
    *,
    client=None,
    model: str = DEFAULT_MODEL,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    max_tokens: int = 2048,
) -> AgentResult:
    """Run the agent loop until Claude stops calling tools or the guard trips.

    `client` is an Anthropic-SDK-compatible client; when omitted, one is built
    from the environment. Injecting a client is what lets tests drive a fully
    mocked multi-step conversation without a live key.
    """
    if client is None:
        import anthropic

        client = anthropic.Anthropic()

    tools = registry.anthropic_tools()
    transcript = Transcript()
    messages: list[dict[str, Any]] = [{"role": "user", "content": question}]

    stopped_reason = "max_iterations"
    iterations = 0
    for iterations in range(1, max_iterations + 1):
        response = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=SYSTEM_PROMPT,
            tools=tools,
            messages=messages,
        )

        assistant_text = _text_from_content(response.content)
        transcript.add_assistant_text(assistant_text)

        if response.stop_reason != "tool_use":
            transcript.add_final(assistant_text)
            stopped_reason = response.stop_reason or "end_turn"
            return AgentResult(
                answer=assistant_text,
                transcript=transcript,
                iterations=iterations,
                stopped_reason=stopped_reason,
            )

        # Preserve the full assistant turn (text + tool_use blocks) in history.
        messages.append({"role": "assistant", "content": response.content})

        tool_results = []
        for block in _tool_use_blocks(response.content):
            tool_input = dict(block.input or {})
            transcript.add_tool_call(block.name, tool_input)
            result = registry.dispatch(block.name, tool_input)
            content = result.to_model_content()
            transcript.add_tool_result(block.name, result.ok, content)
            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": content,
                    "is_error": not result.ok,
                }
            )

        messages.append({"role": "user", "content": tool_results})

    # Loop exhausted without a natural stop.
    final_text = (
        "Reached the maximum tool-call budget "
        f"({max_iterations} iterations) before finishing. Partial findings are in the transcript above."
    )
    transcript.add_final(final_text)
    return AgentResult(
        answer=final_text,
        transcript=transcript,
        iterations=iterations,
        stopped_reason=stopped_reason,
    )
