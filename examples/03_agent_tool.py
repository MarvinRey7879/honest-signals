"""Expose honest-signals as a function an LLM agent can call.

The returned dict is deliberately small and self-describing: a model reading it
gets the hit rate, the baseline that hit rate has to be read against, the lift
and a plain-language verdict -- so it cannot present the market's own drift as a
trade idea without contradicting its own input.

No framework required -- this is a plain function plus a JSON schema, which is
what OpenAI tool-calling, Anthropic tool use, LangChain and CrewAI all wrap.

    python examples/03_agent_tool.py
"""

from __future__ import annotations

import json
from typing import Any

from honest_signals import check_watchlist
from honest_signals.stats import Verdict

_EXPLANATION = {
    Verdict.BEATS_BASELINE: (
        "beat the pattern-free baseline for the same universe, timeframe and horizon, "
        "by more than the interval on the difference"
    ),
    Verdict.TRAILS_BASELINE: (
        "did WORSE than no pattern at all; the stated direction underperformed the "
        "market's own drift"
    ),
    Verdict.NO_EDGE: (
        "indistinguishable from the pattern-free baseline: the hit rate is what an "
        "arbitrary window in this market does anyway, so the pattern adds nothing"
    ),
    Verdict.NO_BASELINE: (
        "UNMEASURED: a hit rate exists but no baseline was available for this cell, so "
        "no edge can be claimed or ruled out. Do not compare the hit rate to 50%"
    ),
    Verdict.NO_DATA: "no backtested record available for this pattern",
}

TOOL_SCHEMA: dict[str, Any] = {
    "name": "check_chart_patterns",
    "description": (
        "Return the chart patterns currently detected on the given tickers, each with "
        "its backtested hit rate, the pattern-free baseline for the same universe and "
        "horizon, the lift (hit rate minus baseline) with a confidence interval on "
        "that difference, and a verdict. Judge a signal by lift and verdict, never by "
        "the hit rate alone and never against 50%: markets drift, so in US equities an "
        "arbitrary 10-day window closes lower only ~42% of the time, which makes any "
        "bearish pattern near 42% exactly average. Historical frequencies are not "
        "predictions."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "tickers": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Symbols, e.g. ['AAPL', 'BTCUSDT'].",
            },
            "timeframe": {
                "type": "string",
                "enum": ["1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w"],
                "default": "1d",
            },
            "within_bars": {
                "type": "integer",
                "default": 5,
                "description": (
                    "Only patterns completed within this many bars of the latest candle."
                ),
            },
        },
        "required": ["tickers"],
    },
}


def check_chart_patterns(
    tickers: list[str], timeframe: str = "1d", within_bars: int = 5
) -> dict[str, Any]:
    """Tool implementation. Returns a compact, model-readable dict."""
    report = check_watchlist(tickers, timeframe=timeframe, within_bars=within_bars)

    signals = []
    for signal in report.ranked():
        lift = signal.lift
        signals.append(
            {
                "ticker": signal.ticker,
                "pattern": signal.pattern,
                "direction": signal.direction,
                "bars_ago": signal.bars_ago,
                "hit_rate": round(signal.hit_rate, 4) if signal.hit_rate is not None else None,
                "baseline": round(lift.baseline, 4) if lift else None,
                "lift_pp": round(lift.lift_pp, 2) if lift else None,
                "lift_ci95_pp": round(lift.ci95_pp, 2) if lift else None,
                "lift_interval_pp": (
                    [round(lift.interval[0] * 100, 2), round(lift.interval[1] * 100, 2)]
                    if lift
                    else None
                ),
                "interval_is_cluster_robust": lift.is_clustered if lift else None,
                "sample_size": signal.sample_size or None,
                "verdict": signal.verdict.value,
                "means": _EXPLANATION[signal.verdict],
            }
        )

    counts = report.counts
    unmeasured = counts["no_baseline"] + counts["no_data"]
    return {
        "timeframe": timeframe,
        "signals": signals,
        "summary": (
            f"{len(signals)} patterns detected. {counts['beats_baseline']} beat their "
            f"baseline, {counts['trails_baseline']} trailed it, "
            f"{counts['no_edge']} were indistinguishable from it, "
            f"{unmeasured} could not be measured."
        ),
        "caveat": (
            "Hit rates are historical frequencies with no stop, fees or slippage, and "
            "the reference point is the pattern-free baseline, not 50%. Scanning many "
            "patterns produces nominal findings by chance -- roughly one in twenty "
            "cells at the 95% level -- so a single separated cell is not a result. "
            "They describe the past and do not predict the next occurrence. "
            "Not investment advice."
        ),
        "errors": report.errors or None,
    }


if __name__ == "__main__":
    print("Tool schema:")
    print(json.dumps(TOOL_SCHEMA, indent=2))
    print("\nSample call: check_chart_patterns(['AAPL', 'SPY'])\n")
    print(json.dumps(check_chart_patterns(["AAPL", "SPY"]), indent=2))
