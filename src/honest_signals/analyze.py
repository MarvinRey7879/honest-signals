"""High-level entry points: watchlist in, honest report out."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .client import PatternfetchClient
from .models import Report, Signal, build_report
from .stats import Baseline, Interval, Lift, Verdict, classify, wilson_interval

__all__ = ["check_watchlist", "pattern_leaderboard", "PatternStats"]


def check_watchlist(
    tickers: Sequence[str],
    timeframe: str = "1d",
    within_bars: int | None = 5,
    min_confidence: float = 0.0,
    client: PatternfetchClient | None = None,
    api_key: str | None = None,
    baselines: Mapping[str, Baseline] | None = None,
) -> Report:
    """Fetch every ticker and judge each detected pattern against its baseline.

    Args:
        tickers: Symbols to check.
        timeframe: Candle timeframe, default daily.
        within_bars: Only report patterns that completed within this many bars
            of the latest candle. Defaults to 5, because a pattern that fired
            80 bars ago is history, not a signal. Pass ``None`` for all of them.
        min_confidence: Drop detections below this geometric confidence score.
        client: Reuse an existing client. One is created and closed otherwise.
        api_key: Convenience passthrough when not supplying ``client``.
        baselines: Timeframe -> measured pattern-free rates, used only for
            responses that carry no ``evidence.lift`` block. Without either, the
            verdict is :attr:`~honest_signals.stats.Verdict.NO_BASELINE` -- the
            package will not guess.

    Returns:
        A :class:`~honest_signals.models.Report`. Symbols that failed appear in
        :attr:`Report.errors` rather than raising.

    Example:
        >>> report = check_watchlist(["AAPL", "MSFT"])  # doctest: +SKIP
        >>> report.counts["no_edge"]  # doctest: +SKIP
        7
    """
    owns_client = client is None
    pf = client or PatternfetchClient(api_key=api_key)
    try:
        briefs, errors = pf.briefs(tickers, timeframe)
    finally:
        if owns_client:
            pf.close()

    return build_report(
        briefs,
        timeframe=timeframe,
        within_bars=within_bars,
        min_confidence=min_confidence,
        errors=errors,
        baselines=baselines,
    )


@dataclass(frozen=True)
class PatternStats:
    """Aggregate track record for one pattern name across a report.

    patternfetch reports the same backtested record for every occurrence of a
    given pattern within a scope and confidence band, so this collapses
    duplicates rather than averaging noise: the record is taken from the
    largest-sample occurrence, and ``occurrences`` counts how often it currently
    fires on the watchlist.
    """

    pattern: str
    direction: str
    hit_rate: float | None
    sample_size: int
    horizon: int | None
    occurrences: int
    scope: str | None
    lift: Lift | None = None

    @property
    def interval(self) -> Interval | None:
        """Wilson interval on the hit rate itself, not on the edge."""
        if self.hit_rate is None or self.sample_size <= 0:
            return None
        return wilson_interval(self.hit_rate, self.sample_size)

    @property
    def verdict(self) -> Verdict:
        return classify(self.lift, has_evidence=self.hit_rate is not None)

    @property
    def baseline(self) -> float | None:
        return self.lift.baseline if self.lift else None

    @property
    def lift_pp(self) -> float | None:
        return self.lift.lift_pp if self.lift else None

    def to_dict(self) -> dict[str, object]:
        iv = self.interval
        lf = self.lift
        return {
            "pattern": self.pattern,
            "direction": self.direction,
            "hit_rate": self.hit_rate,
            "baseline": lf.baseline if lf else None,
            "lift": lf.lift if lf else None,
            "lift_pp": self.lift_pp,
            "lift_ci95": lf.decisive_ci95 if lf else None,
            "lift_low": lf.interval[0] if lf else None,
            "lift_high": lf.interval[1] if lf else None,
            "reading": lf.reading.value if lf else None,
            "sample_size": self.sample_size,
            "horizon": self.horizon,
            "occurrences": self.occurrences,
            "verdict": self.verdict.value,
            "hit_rate_ci95_low": iv.low if iv else None,
            "hit_rate_ci95_high": iv.high if iv else None,
            "scope": self.scope,
        }

    def __repr__(self) -> str:
        rate = f"{self.hit_rate:.1%}" if self.hit_rate is not None else "n/a"
        lift = f"{self.lift_pp:+.1f}pp" if self.lift_pp is not None else "no baseline"
        return (
            f"<PatternStats {self.pattern} {rate} ({lift}) "
            f"n={self.sample_size} {self.verdict.value}>"
        )


def pattern_leaderboard(report: Report) -> list[PatternStats]:
    """Collapse a report into one row per pattern, weakest lift first.

    Sorting ascending on lift puts the patterns that most underperform their own
    baseline at the top. Rows whose lift could not be measured sort last: they
    are an open question, not a bad result, and mixing them in with measured
    zeros would overstate what is known.
    """
    buckets: dict[str, list[Signal]] = defaultdict(list)
    for signal in report.signals:
        buckets[signal.pattern].append(signal)

    rows: list[PatternStats] = []
    for pattern, signals in buckets.items():
        best = max(signals, key=lambda s: s.sample_size)
        rows.append(
            PatternStats(
                pattern=pattern,
                direction=best.direction,
                hit_rate=best.hit_rate,
                sample_size=best.sample_size,
                horizon=best.horizon,
                occurrences=len(signals),
                scope=best.scope,
                lift=best.lift,
            )
        )

    return sorted(
        rows,
        key=lambda r: (r.lift is None, r.lift.lift if r.lift is not None else 0.0),
    )
