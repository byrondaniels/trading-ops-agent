"""Reference adapter: the Weekend Trend Trader `codex` diagnostic toolset.

This wraps the read-only `weekend-trader codex ...` structured-diagnostic
commands as agent tools. Every command here is READ-ONLY — it inspects
persisted repo/runtime/database state and emits JSON. None of them mutate
trading state, publish dashboards, or deploy anything. That is the design
principle: the agent can diagnose, never operate.

The command prefix is configurable (env `WTT_CLI`, default `weekend-trader codex`),
so the same tools can point at a wrapper script, a different binary path, or a
dry-run shim without code changes.

To adapt this agent to a different JSON CLI, write a sibling module that builds
its own list of `Tool`s and a `ToolRegistry` with the right command prefix —
the agent loop itself is CLI-agnostic.
"""

from __future__ import annotations

import os
import shlex
from collections.abc import Mapping

from ..registry import Runner, Tool, ToolRegistry, default_subprocess_runner

DEFAULT_CLI = "weekend-trader codex"


def _no_arg(_: Mapping[str, object]) -> list[str]:
    return []


def _build_tools() -> list[Tool]:
    """Define the read-only codex diagnostic tools.

    Each tool's description tells Claude when to prefer it, and its
    `argv_builder` produces the subcommand + flags. `--json` is passed
    everywhere for stable machine-readable output (codex emits JSON by default,
    but the flag is explicit and harmless).
    """
    return [
        Tool(
            name="status",
            description=(
                "One-shot structured health summary of the trading system: repo state, "
                "database connectivity, last evening run, runner status, dashboard freshness, "
                "and known failures. Call this first to orient before drilling into a specific "
                "symbol, signal, or job."
            ),
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            argv_builder=lambda _in: ["status", "--json"],
        ),
        Tool(
            name="diagnose_job",
            description=(
                "Diagnose the scheduled local evening job: whether it ran, failures, log lines "
                "that matter, launchd/cron configuration, and whether it is currently stuck. "
                "Use when asked why the nightly pipeline did or didn't run."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "job": {
                        "type": "string",
                        "enum": ["local-evening-run"],
                        "description": "The scheduled job to diagnose.",
                    }
                },
                "required": ["job"],
                "additionalProperties": False,
            },
            argv_builder=lambda i: ["diagnose-job", str(i["job"]), "--json"],
        ),
        Tool(
            name="diagnose_dashboard",
            description=(
                "Diagnose the dashboard artifact and static UI: artifact freshness, schema "
                "validity, publisher/commit match, and data-contract gaps. Use when the "
                "dashboard looks stale, empty, or out of date."
            ),
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            argv_builder=lambda _in: ["diagnose-dashboard", "--json"],
        ),
        Tool(
            name="explain_symbol",
            description=(
                "Explain a symbol's CANSLIM/O'Neill and stock-rating state: which pages it "
                "appears on, why it is included or excluded, fundamentals, data quality, and "
                "provenance. Use FIRST for any question about why a symbol is or isn't on a "
                "list, instead of guessing from scattered files."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "Ticker symbol, e.g. MU or NBIS."}
                },
                "required": ["symbol"],
                "additionalProperties": False,
            },
            argv_builder=lambda i: ["explain-symbol", str(i["symbol"]), "--json"],
        ),
        Tool(
            name="explain_signal",
            description=(
                "Explain why a buy/sell/hold signal did or did not trigger for a symbol on a "
                "given date: the action, the strategy, the rule path, input prices, stop/risk "
                "math, and any stale/missing-data flags. Use for 'why did we buy/sell/hold X?'."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "Ticker symbol."},
                    "date": {
                        "type": "string",
                        "description": "Signal date in YYYY-MM-DD format.",
                    },
                },
                "required": ["symbol", "date"],
                "additionalProperties": False,
            },
            argv_builder=lambda i: ["explain-signal", str(i["symbol"]), "--date", str(i["date"]), "--json"],
        ),
        Tool(
            name="data_gaps",
            description=(
                "List missing or stale data for a scope, classified as expected / recoverable / "
                "bug, with the safest command to populate each gap. Use FIRST when a dashboard "
                "field is blank or a screen looks incomplete, before guessing at the cause."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "scope": {
                        "type": "string",
                        "enum": ["canslim", "venture", "dashboard"],
                        "description": "Which data scope to check.",
                    }
                },
                "required": ["scope"],
                "additionalProperties": False,
            },
            argv_builder=lambda i: ["data-gaps", "--scope", str(i["scope"]), "--json"],
        ),
        Tool(
            name="eval_screener",
            description=(
                "Run golden-case screener explainability evals and report pass/fail per case. "
                "Use before proposing or reasoning about screener rule changes to confirm the "
                "current explanations are sound."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "signal_date": {
                        "type": "string",
                        "description": "Optional override date (YYYY-MM-DD) for signal golden cases.",
                    }
                },
                "additionalProperties": False,
            },
            argv_builder=lambda i: (
                ["eval-screener", "--json"]
                + (["--signal-date", str(i["signal_date"])] if i.get("signal_date") else [])
            ),
        ),
    ]


def build_registry(
    cli: str | None = None,
    *,
    runner: Runner | None = None,
) -> ToolRegistry:
    """Construct a registry wired to the weekend-trader codex CLI.

    `cli` is the command prefix as a shell string (env `WTT_CLI` if omitted,
    else the default). `runner` defaults to the real subprocess runner; tests
    inject a fake runner that returns canned JSON.
    """
    prefix_str = cli if cli is not None else os.environ.get("WTT_CLI", DEFAULT_CLI)
    command_prefix = shlex.split(prefix_str)
    registry = ToolRegistry(
        command_prefix=command_prefix,
        runner=runner or default_subprocess_runner,
    )
    for tool in _build_tools():
        registry.register(tool)
    return registry
