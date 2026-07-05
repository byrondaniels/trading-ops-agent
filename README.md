<div align="center">

# trading-ops-agent

**A read-only Claude tool-using agent that answers operational questions about a trading system by driving its structured-JSON diagnostic CLI.**

[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-19%20passing-brightgreen.svg)](tests/)
[![Claude API](https://img.shields.io/badge/Claude%20API-tool%20use-8A2BE2.svg)](https://docs.claude.com/)

</div>

---

You ask a question in natural language; the agent decides which diagnostic
commands to run, reads their JSON output, and answers — grounding every claim in
what the tools actually returned.

The agent can **inspect, never operate**. The tool registry exposes only
read/diagnostic commands, so the agent cannot mutate trading state, publish
dashboards, or deploy anything.

## Worked example

The centerpiece: a real run of the agent loop. The model orients with a health
check, drills into the specific symbol, and answers from the JSON the tools
returned. (This transcript is produced by the mocked multi-step conversation in
[`tests/test_agent.py`](tests/test_agent.py).)

```console
$ ops-agent ask "Why is symbol DOCN not on the watchlist?"
```

**Step 1 — orient with a system health check**

```jsonc
[tool call] status({})
[tool result: ok]
{
  "ok": true,
  "database": { "connected": true },
  "last_evening_run": { "ran_at": "2026-07-04T21:05:00Z", "ok": true },
  "dashboard": { "ok": true },
  "known_failures": []
}
```

**Step 2 — drill into the symbol**

```jsonc
[assistant] System is healthy. Checking whether DOCN qualifies.

[tool call] explain_symbol({ "symbol": "DOCN" })
[tool result: ok]
{
  "symbol": "DOCN",
  "appears_on": { "oneill_leaders": false, "watchlist": false },
  "include_exclude": {
    "status": "excluded",
    "primary_reason": "Below 200-day moving average; fails Stage 2 trend gate"
  },
  "canslim_oneill": { "on": false },
  "fundamentals": { "score": 9, "status": "weak" }
}
```

**Answer**

> DOCN is not on the watchlist because it is excluded by the trend gate: the
> diagnostic reports `include_exclude.status = "excluded"` with primary reason
> *"Below 200-day moving average; fails Stage 2 trend gate,"* and
> `canslim_oneill.on = false`. Its fundamental score is 9 (*"weak"*). To be
> added it would need to reclaim its 200-day MA and improve fundamentals.

Every claim points back to a field the tool returned — no guessing from scattered
files.

## Architecture

```mermaid
flowchart TD
    U["ops-agent ask '...'"] --> L

    subgraph loop["agent.py — manual agentic loop"]
        L["loop"] -->|"tools + messages"| M["Claude (API)"]
        M -->|"tool_use"| L
        L -->|"dispatch(name, input)"| RG["registry.py<br/>ToolRegistry"]
        RG -->|"argv = prefix + subcommand"| CLI["subprocess -> JSON CLI<br/>weekend-trader codex ..."]
        CLI -->|"tool_result JSON"| L
    end
```

- **[`registry.py`](src/ops_agent/registry.py)** — a generic, pluggable
  `ToolRegistry`. Each `Tool` is a thin wrapper that maps a validated tool input
  to a CLI argument list; the registry shells out (via a configurable runner) and
  returns parsed JSON. The loop never runs a command that wasn't registered.
- **[`adapters/weekend_trader.py`](src/ops_agent/adapters/weekend_trader.py)** —
  the reference toolset. It registers the seven read-only `weekend-trader codex`
  diagnostic commands with a configurable command prefix.
- **[`agent.py`](src/ops_agent/agent.py)** — the loop itself, CLI-agnostic. It
  calls Claude with the registry's tools, dispatches each `tool_use`, feeds
  results back, and stops when Claude stops calling tools or the iteration guard
  trips.
- **[`transcript.py`](src/ops_agent/transcript.py)** — records and renders every
  model turn, tool call, and tool result.

## Quickstart

Requires Python 3.11+.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run against your trading system's diagnostic CLI
ops-agent ask "why is symbol XYZ not on the watchlist?"
```

Credentials for the Claude API come from `ANTHROPIC_API_KEY` or an `ant auth
login` profile. The model defaults to `claude-sonnet-5` (override with `--model`
or `OPS_AGENT_MODEL`).

The diagnostic CLI defaults to `weekend-trader codex` and must be on your PATH.
Point at a different command prefix with `--cli` or the `WTT_CLI` env var:

```bash
ops-agent ask "..." --cli "weekend-trader codex"
WTT_CLI="python -m weekend_trader codex" ops-agent ask "..."
```

Other flags: `--max-iterations N` (tool-call budget, default 8), `-v` for
untruncated tool results.

## The reference toolset (all read-only)

| Tool | Wraps | Answers |
|---|---|---|
| `status` | `codex status` | Overall health: repo, DB, last run, dashboard |
| `diagnose_job` | `codex diagnose-job` | Why the nightly pipeline did/didn't run |
| `diagnose_dashboard` | `codex diagnose-dashboard` | Why the dashboard looks stale/empty |
| `explain_symbol` | `codex explain-symbol` | Why a symbol is on/off a list |
| `explain_signal` | `codex explain-signal` | Why we bought/sold/held a symbol |
| `data_gaps` | `codex data-gaps` | Missing/stale data, classified by severity |
| `eval_screener` | `codex eval-screener` | Golden-case screener explainability evals |

## Plugging in your own CLI toolset

The agent loop knows nothing about `weekend-trader`. To drive a different
JSON-emitting CLI, write an adapter that builds its own tools and a registry:

```python
from ops_agent.registry import Tool, ToolRegistry, default_subprocess_runner
from ops_agent.agent import run_agent

def build_registry():
    reg = ToolRegistry(command_prefix=["my-cli", "diagnostics"])
    reg.register(Tool(
        name="get_health",
        description="Return service health as JSON. Call first to orient.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        argv_builder=lambda _in: ["health", "--json"],   # -> my-cli diagnostics health --json
    ))
    reg.register(Tool(
        name="explain_entity",
        description="Explain an entity's current state, by id.",
        input_schema={
            "type": "object",
            "properties": {"id": {"type": "string"}},
            "required": ["id"], "additionalProperties": False,
        },
        argv_builder=lambda i: ["explain", str(i["id"]), "--json"],
    ))
    return reg

result = run_agent("why is entity 42 unhealthy?", build_registry())
print(result.answer)
```

Each tool needs a name, a description (tell Claude *when* to use it, not just what
it does), a JSON input schema, and an `argv_builder` mapping input to CLI
arguments. Anything that emits JSON on stdout works.

## Safety

This agent is **read-only by design**, enforced structurally rather than by
prompt alone:

- **The registry only exposes registered tools.** The loop calls
  `registry.dispatch(name, input)`; a name that isn't registered returns an
  error, never a command. The agent cannot construct an arbitrary command line.
- **The reference adapter registers only diagnostic commands.** `status`,
  `diagnose-*`, `explain-*`, `data-gaps`, and `eval-screener` all inspect
  persisted state and emit JSON. No `publish-dashboard`, `run-job`, or deploy
  command is registered, so none can be called.
- **Iteration cap.** `--max-iterations` (default 8) bounds the tool-call budget; a
  model that never stops calling tools is cut off with a clear message rather
  than looping forever.
- **Tool errors are handled, not fatal.** A non-zero exit, timeout, missing
  binary, or non-JSON output becomes a `tool_result` with `is_error: true` fed
  back to the model — the loop never crashes, and the model can react (retry
  differently or explain the gap).
- **The system prompt reinforces it.** Claude is told the tools only inspect
  state and not to claim it fixed, deployed, or restarted anything.

If you adapt this to your own CLI, preserve the guarantee: register only
read/diagnostic subcommands. The registry will faithfully run whatever you give
it, so the read-only property lives in *what you register*.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

Two suites (19 tests), both offline — no API key, no production CLI:

- **[`test_registry.py`](tests/test_registry.py)** — tool registration, Anthropic
  schema shape, argv construction for each command, and the real subprocess
  runner exercised against a tiny Python program (JSON stdout, non-zero exit,
  non-JSON output, missing binary).
- **[`test_agent.py`](tests/test_agent.py)** — the loop driven by a fully mocked,
  scripted Anthropic client through single- and multi-step tool-use
  conversations, plus tool-error handling (error fed back, not raised) and the
  max-iterations guard.

Fixtures under [`tests/fixtures/`](tests/fixtures/) are canned JSON authored to
match the shapes `weekend-trader codex` emits; the tests never invoke the real
CLI against production state.

## Layout

```text
src/ops_agent/
  registry.py                pluggable Tool/ToolRegistry + subprocess runner
  agent.py                   the manual agentic loop + system prompt
  transcript.py              records and renders each step
  cli.py                     argparse CLI: ops-agent ask
  adapters/
    weekend_trader.py        reference toolset (read-only codex commands)
tests/
  test_registry.py
  test_agent.py
  fixtures/                  canned codex JSON responses
```

## License

[MIT](LICENSE)
