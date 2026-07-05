"""Tests for the tool registry and the subprocess runner, using canned JSON."""

import json
import sys
from pathlib import Path

import pytest

from ops_agent.adapters.weekend_trader import DEFAULT_CLI, build_registry
from ops_agent.registry import ToolResult, default_subprocess_runner

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name):
    return json.loads((FIXTURES / name).read_text())


def test_adapter_registers_read_only_tools():
    reg = build_registry("weekend-trader codex", runner=lambda argv: ToolResult(ok=True, data={}))
    names = set(reg.names())
    assert names == {
        "status",
        "diagnose_job",
        "diagnose_dashboard",
        "explain_symbol",
        "explain_signal",
        "data_gaps",
        "eval_screener",
    }
    # Nothing that mutates state is exposed.
    forbidden = {"publish_dashboard", "run_job", "deploy", "local_evening_run"}
    assert names.isdisjoint(forbidden)


def test_anthropic_schemas_are_well_formed():
    reg = build_registry(runner=lambda argv: ToolResult(ok=True, data={}))
    for schema in reg.anthropic_tools():
        assert set(schema) == {"name", "description", "input_schema"}
        assert schema["input_schema"]["type"] == "object"


def test_argv_builder_includes_prefix_and_flags():
    captured = {}

    def spy(argv):
        captured["argv"] = list(argv)
        return ToolResult(ok=True, data=_load("explain_symbol_MU.json"))

    reg = build_registry("weekend-trader codex", runner=spy)
    result = reg.dispatch("explain_symbol", {"symbol": "MU"})
    assert result.ok
    assert captured["argv"] == ["weekend-trader", "codex", "explain-symbol", "MU", "--json"]
    assert result.data["symbol"] == "MU"


def test_explain_signal_argv_shape():
    captured = {}
    reg = build_registry(
        "weekend-trader codex",
        runner=lambda argv: (captured.setdefault("argv", list(argv)), ToolResult(ok=True, data={}))[1],
    )
    reg.dispatch("explain_signal", {"symbol": "SLS", "date": "2026-07-03"})
    assert captured["argv"] == [
        "weekend-trader", "codex", "explain-signal", "SLS", "--date", "2026-07-03", "--json"
    ]


def test_data_gaps_argv_shape():
    captured = {}
    reg = build_registry(
        runner=lambda argv: (captured.setdefault("argv", list(argv)), ToolResult(ok=True, data={}))[1],
    )
    reg.dispatch("data_gaps", {"scope": "canslim"})
    assert captured["argv"][-3:] == ["data-gaps", "--scope", "canslim"] or captured["argv"][-4:] == [
        "data-gaps", "--scope", "canslim", "--json"
    ]


def test_eval_screener_optional_date():
    seen = []
    reg = build_registry(
        runner=lambda argv: (seen.append(list(argv)), ToolResult(ok=True, data={}))[1],
    )
    reg.dispatch("eval_screener", {})
    reg.dispatch("eval_screener", {"signal_date": "2026-07-01"})
    assert "--signal-date" not in seen[0]
    assert seen[1][-2:] == ["--signal-date", "2026-07-01"]


def test_default_cli_prefix_used_when_none():
    reg = build_registry(None, runner=lambda argv: ToolResult(ok=True, data={}))
    assert reg.command_prefix == DEFAULT_CLI.split()


def test_dispatch_unknown_tool_returns_error():
    reg = build_registry(runner=lambda argv: ToolResult(ok=True, data={}))
    result = reg.dispatch("nonexistent", {})
    assert not result.ok
    assert "unknown tool" in result.error


def test_tool_result_serialization():
    ok = ToolResult(ok=True, data={"symbol": "MU"})
    assert json.loads(ok.to_model_content()) == {"symbol": "MU"}
    err = ToolResult(ok=False, error="boom")
    assert json.loads(err.to_model_content()) == {"error": "boom"}


# --- default_subprocess_runner tests: exercise the real subprocess path with a
# tiny Python program instead of the production CLI (no production state) ---

def test_subprocess_runner_parses_json_stdout():
    argv = [sys.executable, "-c", "import json; print(json.dumps({'ok': True, 'v': 1}))"]
    result = default_subprocess_runner(argv)
    assert result.ok
    assert result.data == {"ok": True, "v": 1}


def test_subprocess_runner_nonzero_exit_is_error():
    argv = [sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(3)"]
    result = default_subprocess_runner(argv)
    assert not result.ok
    assert "exited 3" in result.error


def test_subprocess_runner_non_json_output_is_error():
    argv = [sys.executable, "-c", "print('not json')"]
    result = default_subprocess_runner(argv)
    assert not result.ok
    assert "not valid JSON" in result.error


def test_subprocess_runner_missing_binary_is_error():
    result = default_subprocess_runner(["this-binary-does-not-exist-xyz"])
    assert not result.ok
    assert "not found" in result.error.lower()
