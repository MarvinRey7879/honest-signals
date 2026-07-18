"""honest-signals: check chart patterns against their own backtested baseline.

A detected pattern is not a claim about the future. It is a shape that has
occurred many times before, and someone has counted how often it went the way it
was supposed to. That count on its own is close to meaningless, because most of
it belongs to the market rather than to the pattern: US equities drift up, so an
arbitrary 10-day window closed lower only 42.00% of the time. A bearish pattern
that "only" resolves down 41.3% of the time is therefore not a failure worth
fading -- it is the market average.

This package puts the hit rate next to the pattern-free baseline for the same
universe, timeframe and horizon, and reports the difference (the *lift*) with an
interval on that difference. Where no baseline is available it says so, and it
never substitutes a 50% reference.

Quick start (no API key needed):

    >>> from honest_signals import check_watchlist
    >>> report = check_watchlist(["AAPL", "MSFT"])       # doctest: +SKIP
    >>> for s in report.ranked():                        # doctest: +SKIP
    ...     print(s.ticker, s.pattern, s.lift_pp, s.verdict)

Data source: patternfetch.com (https://patternfetch.com/methodology).
This is a data tool, not investment advice. See the README's Limitations section.
"""

from __future__ import annotations

__version__ = "0.2.0"

from .analyze import PatternStats, check_watchlist, pattern_leaderboard
from .client import DEFAULT_BASE_URL, PatternfetchClient, PatternfetchError, RateLimited
from .models import Outcomes, Report, Signal, build_report, signals_from_brief
from .render import (
    print_leaderboard,
    print_report,
    render_leaderboard,
    render_report,
    summary_line,
)
from .stats import (
    Baseline,
    ClusterSample,
    Interval,
    Lift,
    Reading,
    Verdict,
    classify,
    clustered_diff_ci95,
    compute_lift,
    day_cluster,
    diff_ci95,
    wilson_interval,
)

__all__ = [
    "__version__",
    # high level
    "check_watchlist",
    "pattern_leaderboard",
    "PatternStats",
    # models
    "Signal",
    "Report",
    "Outcomes",
    "signals_from_brief",
    "build_report",
    # stats: the hit rate itself
    "wilson_interval",
    "Interval",
    # stats: the edge over baseline
    "Baseline",
    "Lift",
    "Reading",
    "compute_lift",
    "diff_ci95",
    "clustered_diff_ci95",
    "ClusterSample",
    "day_cluster",
    "classify",
    "Verdict",
    # client
    "PatternfetchClient",
    "PatternfetchError",
    "RateLimited",
    "DEFAULT_BASE_URL",
    # rendering
    "render_report",
    "render_leaderboard",
    "print_report",
    "print_leaderboard",
    "summary_line",
]
