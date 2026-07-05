"""Command-line interface for trading-ops-agent.

    ops-agent ask "why is symbol XYZ not on the watchlist?"

Wires the weekend-trader codex adapter to the agent loop and prints the
transcript (each tool call + result) followed by the final answer.
"""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .adapters.weekend_trader import DEFAULT_CLI, build_registry
from .agent import DEFAULT_MAX_ITERATIONS, DEFAULT_MODEL, run_agent
from .transcript import render


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ops-agent", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ask = sub.add_parser("ask", help="Ask a question; the agent uses read-only diagnostic tools")
    p_ask.add_argument("question", help="Natural-language question about the trading system")
    p_ask.add_argument(
        "--cli",
        default=None,
        help=f"Command prefix for the JSON diagnostic CLI (default env WTT_CLI or '{DEFAULT_CLI}')",
    )
    p_ask.add_argument("--model", default=DEFAULT_MODEL, help=f"Claude model (default: {DEFAULT_MODEL})")
    p_ask.add_argument(
        "--max-iterations",
        type=int,
        default=DEFAULT_MAX_ITERATIONS,
        help=f"Max tool-call iterations (default: {DEFAULT_MAX_ITERATIONS})",
    )
    p_ask.add_argument("-v", "--verbose", action="store_true", help="Show full (untruncated) tool results")
    p_ask.set_defaults(func=cmd_ask)

    return parser


def cmd_ask(args: argparse.Namespace) -> int:
    registry = build_registry(args.cli)
    try:
        result = run_agent(
            args.question,
            registry,
            model=args.model,
            max_iterations=args.max_iterations,
        )
    except Exception as exc:  # noqa: BLE001 - surface API/auth errors cleanly
        print(f"error: agent run failed: {exc}", file=sys.stderr)
        print(
            "hint: set ANTHROPIC_API_KEY or run `ant auth login`. "
            "The diagnostic CLI must be on PATH (or pass --cli).",
            file=sys.stderr,
        )
        return 1

    print(render(result.transcript, verbose=args.verbose))
    print(
        f"\n({result.iterations} iteration(s), stopped: {result.stopped_reason})",
        file=sys.stderr,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
