"""Tests for the agent loop with a fully mocked Anthropic client.

The fake client is a scripted sequence of responses: each call to
`messages.create` returns the next canned response, letting us simulate a
multi-step tool-use conversation deterministically and without an API key.
"""

import json
from pathlib import Path

from ops_agent.adapters.weekend_trader import build_registry
from ops_agent.agent import run_agent
from ops_agent.registry import ToolResult
from ops_agent.transcript import render

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name):
    return json.loads((FIXTURES / name).read_text())


# --- Minimal fakes mirroring the Anthropic SDK response shape ---

class _Text:
    type = "text"

    def __init__(self, text):
        self.text = text


class _ToolUse:
    type = "tool_use"

    def __init__(self, id, name, input):
        self.id = id
        self.name = name
        self.input = input


class _Response:
    def __init__(self, content, stop_reason):
        self.content = content
        self.stop_reason = stop_reason
        self.model = "claude-sonnet-5"


class _ScriptedClient:
    """Returns a pre-scripted response per call; records requests it received."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.requests = []
        self.messages = self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return self._responses.pop(0)


def _canned_runner(mapping):
    """A registry runner that returns canned data keyed by the subcommand."""

    def run(argv):
        # argv looks like: [..prefix.., "explain-symbol", "MU", "--json"]
        subcommand = argv[len(argv) - 3] if "explain-symbol" in argv else argv[2]
        for key, value in mapping.items():
            if key in argv:
                return ToolResult(ok=True, data=value)
        return ToolResult(ok=False, error=f"no fixture for {argv}")

    return run


def test_single_tool_then_answer():
    """One tool call, then a final answer — the common case."""
    responses = [
        _Response(
            content=[
                _Text("Let me check that symbol."),
                _ToolUse("tu_1", "explain_symbol", {"symbol": "MU"}),
            ],
            stop_reason="tool_use",
        ),
        _Response(
            content=[_Text("MU is included as a ranked O'Neill leader [strong fundamentals, score 21].")],
            stop_reason="end_turn",
        ),
    ]
    client = _ScriptedClient(responses)
    registry = build_registry(runner=_canned_runner({"explain-symbol": _load("explain_symbol_MU.json")}))

    result = run_agent("Why is MU on the watchlist?", registry, client=client)

    assert result.stopped_reason == "end_turn"
    assert result.iterations == 2
    assert "ranked O'Neill leader" in result.answer
    # The tool result was fed back on the second request.
    assert len(client.requests) == 2
    second_messages = client.requests[1]["messages"]
    assert second_messages[-1]["role"] == "user"
    assert second_messages[-1]["content"][0]["type"] == "tool_result"
    assert second_messages[-1]["content"][0]["is_error"] is False


def test_two_step_tool_use_conversation():
    """status → explain_symbol → answer (3 model turns, 2 tool calls)."""
    responses = [
        _Response(
            content=[_ToolUse("tu_1", "status", {})],
            stop_reason="tool_use",
        ),
        _Response(
            content=[
                _Text("System healthy; now checking the symbol."),
                _ToolUse("tu_2", "explain_symbol", {"symbol": "DOCN"}),
            ],
            stop_reason="tool_use",
        ),
        _Response(
            content=[_Text("DOCN is excluded: below its 200-day MA, failing the Stage 2 trend gate.")],
            stop_reason="end_turn",
        ),
    ]
    client = _ScriptedClient(responses)
    registry = build_registry(
        runner=_canned_runner(
            {"status": _load("status.json"), "explain-symbol": _load("explain_symbol_DOCN.json")}
        )
    )

    result = run_agent("Why isn't DOCN on the list?", registry, client=client)

    assert result.iterations == 3
    assert result.stopped_reason == "end_turn"
    tool_calls = result.transcript.tool_calls()
    assert [c.tool_name for c in tool_calls] == ["status", "explain_symbol"]
    assert "200-day MA" in result.answer


def test_tool_error_is_fed_back_not_raised():
    """A failing tool must not crash the loop; the error goes back to the model."""
    responses = [
        _Response(content=[_ToolUse("tu_1", "explain_symbol", {"symbol": "BOGUS"})], stop_reason="tool_use"),
        _Response(content=[_Text("That symbol lookup failed, so I can't confirm its status.")], stop_reason="end_turn"),
    ]
    client = _ScriptedClient(responses)
    registry = build_registry(runner=lambda argv: ToolResult(ok=False, error="database unavailable"))

    result = run_agent("Explain BOGUS", registry, client=client)

    assert result.stopped_reason == "end_turn"
    # The tool_result fed back was flagged as an error.
    tool_result_block = client.requests[1]["messages"][-1]["content"][0]
    assert tool_result_block["is_error"] is True
    assert "database unavailable" in tool_result_block["content"]


def test_max_iterations_guard_trips():
    """A model that never stops calling tools is bounded by max_iterations."""
    # Always return a tool_use; the loop must give up after the budget.
    def always_tool(**kwargs):
        return _Response(content=[_ToolUse("tu", "status", {})], stop_reason="tool_use")

    class _Loop:
        messages = property(lambda self: self)

        def create(self, **kwargs):
            return always_tool(**kwargs)

    registry = build_registry(runner=lambda argv: ToolResult(ok=True, data={"ok": True}))
    result = run_agent("loop forever", registry, client=_Loop(), max_iterations=3)

    assert result.iterations == 3
    assert result.stopped_reason == "max_iterations"
    assert "maximum tool-call budget" in result.answer


def test_tools_passed_on_every_request():
    responses = [_Response(content=[_Text("done")], stop_reason="end_turn")]
    client = _ScriptedClient(responses)
    registry = build_registry(runner=lambda argv: ToolResult(ok=True, data={}))

    run_agent("hi", registry, client=client)

    tools = client.requests[0]["tools"]
    tool_names = {t["name"] for t in tools}
    assert "explain_symbol" in tool_names
    assert client.requests[0]["system"]  # system prompt present


def test_transcript_renders_calls_and_answer():
    responses = [
        _Response(content=[_ToolUse("tu_1", "explain_symbol", {"symbol": "MU"})], stop_reason="tool_use"),
        _Response(content=[_Text("MU is included.")], stop_reason="end_turn"),
    ]
    client = _ScriptedClient(responses)
    registry = build_registry(runner=_canned_runner({"explain-symbol": _load("explain_symbol_MU.json")}))

    result = run_agent("why MU", registry, client=client)
    rendered = render(result.transcript)

    assert "[tool call] explain_symbol" in rendered
    assert "[tool result: ok]" in rendered
    assert "[answer]" in rendered
    assert "MU is included." in rendered
