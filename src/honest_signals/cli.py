"""Command line interface for honest-signals."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from . import __version__
from .analyze import check_watchlist, pattern_leaderboard
from .client import PatternfetchClient, PatternfetchError
from .render import print_leaderboard, print_report

TIMEFRAMES = ["1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w"]

_EPILOG = """\
examples:
  honest-signals check AAPL MSFT NVDA
  honest-signals check SPY QQQ --timeframe 1h --within 3
  honest-signals check BTCUSDT ETHUSDT --json > signals.json
  honest-signals patterns AAPL MSFT NVDA TSLA SPY

Runs without credentials against patternfetch's keyless demo endpoint.
Set PATTERNFETCH_API_KEY for a higher rate limit.
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="honest-signals",
        description=(
            "Check detected chart patterns against the market's own baseline, not "
            "against 50%. Reports each pattern's lift -- hit rate minus the "
            "pattern-free rate for the same universe, timeframe and horizon -- with "
            "an interval on that difference. Data from patternfetch.com."
        ),
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"honest-signals {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("tickers", nargs="+", help="symbols, e.g. AAPL SPY BTCUSDT")
        p.add_argument(
            "-t",
            "--timeframe",
            default="1d",
            choices=TIMEFRAMES,
            help="candle timeframe (default: 1d)",
        )
        p.add_argument(
            "-w",
            "--within",
            type=int,
            default=5,
            metavar="BARS",
            help="only patterns completed within N bars of the latest candle "
            "(default: 5; use 0 for the latest bar only, -1 for no limit)",
        )
        p.add_argument(
            "-c",
            "--min-confidence",
            type=float,
            default=0.0,
            metavar="X",
            help="drop detections below this geometric confidence score (0-1)",
        )
        p.add_argument("--api-key", default=None, help="patternfetch key (or PATTERNFETCH_API_KEY)")
        p.add_argument("--base-url", default=None, help=argparse.SUPPRESS)
        p.add_argument("--json", action="store_true", help="emit JSON instead of a table")

    check = sub.add_parser("check", help="triage the patterns currently firing on a watchlist")
    add_common(check)
    check.add_argument("-n", "--limit", type=int, default=None, help="show at most N rows")
    check.add_argument(
        "--actionable",
        action="store_true",
        help="show only signals whose lift interval separates from zero",
    )
    check.add_argument(
        "--no-disclaimer", action="store_true", help="omit the data-source disclaimer"
    )

    patterns = sub.add_parser("patterns", help="per-pattern track record across the watchlist")
    add_common(patterns)

    return parser


def _run(args: argparse.Namespace) -> int:
    within: int | None = None if args.within is not None and args.within < 0 else args.within

    client_kwargs = {"api_key": args.api_key}
    if args.base_url:
        client_kwargs["base_url"] = args.base_url

    client = PatternfetchClient(**client_kwargs)
    try:
        report = check_watchlist(
            args.tickers,
            timeframe=args.timeframe,
            within_bars=within,
            min_confidence=args.min_confidence,
            client=client,
        )
    finally:
        client.close()

    if args.command == "patterns":
        rows = pattern_leaderboard(report)
        if args.json:
            print(json.dumps([r.to_dict() for r in rows], indent=2))
        else:
            print_leaderboard(rows)
        return 0

    if args.actionable:
        report.signals = [s for s in report.signals if s.verdict.is_actionable]

    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
        return 0

    print_report(report, limit=args.limit, show_disclaimer=not args.no_disclaimer)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point. Returns a process exit code."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return _run(args)
    except PatternfetchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:  # pragma: no cover
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
