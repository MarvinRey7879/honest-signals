"""Typed data model for signals and the report built from them."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .stats import Baseline, Interval, Lift, Verdict, classify, compute_lift, wilson_interval

__all__ = ["Direction", "Outcomes", "Signal", "Report", "DIRECTIONS"]

Direction = str  # "bullish" | "bearish" | "neutral" | "unknown"

#: Stated direction of each pattern patternfetch detects. Used for display, for
#: turning raw returns into returns "in the pattern's favour", and for picking
#: which side of the baseline (P(up) or P(down)) the pattern has to beat.
#: Patterns we do not know about fall back to inference from the return
#: distribution.
DIRECTIONS: dict[str, Direction] = {
    "bullish_engulfing": "bullish",
    "hammer": "bullish",
    "double_bottom": "bullish",
    "bearish_engulfing": "bearish",
    "double_top": "bearish",
    "head_and_shoulders": "bearish",
    "doji": "neutral",
}


@dataclass(frozen=True)
class Outcomes:
    """Distribution of forward returns following historical occurrences.

    Returns are close-to-close over ``horizon`` bars starting at detection, with
    no stop, fees or slippage. ``mean`` and ``median`` are raw price moves; use
    :meth:`in_favour` to sign them relative to the pattern's stated direction.
    """

    n: int
    horizon: int
    win_rate: float
    median: float
    mean: float
    min: float
    max: float

    def in_favour(self, direction: Direction) -> float | None:
        """Mean return signed so that positive means the pattern was right.

        Returns ``None`` for neutral or unknown directions, where "in favour"
        has no meaning.
        """
        if direction == "bullish":
            return self.mean
        if direction == "bearish":
            return -self.mean
        return None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> Outcomes:
        return cls(
            n=int(raw.get("n", 0)),
            horizon=int(raw.get("horizon", 0)),
            win_rate=float(raw.get("winRate", 0.0)),
            median=float(raw.get("median", 0.0)),
            mean=float(raw.get("mean", 0.0)),
            min=float(raw.get("min", 0.0)),
            max=float(raw.get("max", 0.0)),
        )


@dataclass(frozen=True)
class Signal:
    """One detected pattern, paired with its own historical track record."""

    ticker: str
    timeframe: str
    pattern: str
    confidence: float
    bars_ago: int
    """How many bars back the pattern completed. 0 means the latest bar."""

    direction: Direction = "unknown"
    hit_rate: float | None = None
    """Fraction of historical occurrences that went the stated direction.

    On its own this says little: most of it is the market's drift, not the
    pattern. See :attr:`lift`.
    """

    sample_size: int = 0
    horizon: int | None = None
    scope: str | None = None
    reported_ci95: float | None = None
    """The half-width patternfetch reports on the hit rate (normal approximation)."""

    lift: Lift | None = None
    """Edge over the pattern-free baseline, when one could be measured.

    ``None`` means the question is open -- the response carried no baseline for
    this cell. It does **not** mean "no edge", and it must never be silently
    turned into a comparison with 50%.
    """

    outcomes: Outcomes | None = None
    definition: str | None = None
    at: int = 0
    span: int = 1

    @property
    def interval(self) -> Interval | None:
        """Wilson interval around :attr:`hit_rate`, or ``None`` without evidence.

        This is the interval on the hit rate itself, not on the edge. Judging a
        pattern means looking at :attr:`lift`.
        """
        if self.hit_rate is None or self.sample_size <= 0:
            return None
        return wilson_interval(self.hit_rate, self.sample_size)

    @property
    def verdict(self) -> Verdict:
        """Whether this pattern's record separates from its own baseline."""
        return classify(self.lift, has_evidence=self.hit_rate is not None)

    @property
    def baseline(self) -> float | None:
        """The pattern-free rate this pattern had to beat, if known."""
        return self.lift.baseline if self.lift else None

    @property
    def lift_pp(self) -> float | None:
        """Hit rate minus baseline, in percentage points. ``None`` if unmeasured."""
        return self.lift.lift_pp if self.lift else None

    @property
    def mean_move_in_favour(self) -> float | None:
        """Average forward return signed toward the pattern's stated direction."""
        if self.outcomes is None:
            return None
        return self.outcomes.in_favour(self.direction)

    def to_dict(self) -> dict[str, Any]:
        """Plain-dict form, suitable for ``json.dumps``."""
        iv = self.interval
        lf = self.lift
        return {
            "ticker": self.ticker,
            "timeframe": self.timeframe,
            "pattern": self.pattern,
            "direction": self.direction,
            "confidence": self.confidence,
            "bars_ago": self.bars_ago,
            "verdict": self.verdict.value,
            "hit_rate": self.hit_rate,
            "baseline": lf.baseline if lf else None,
            "baseline_n": lf.baseline_n if lf else None,
            "lift": lf.lift if lf else None,
            "lift_pp": self.lift_pp,
            "lift_ci95": lf.decisive_ci95 if lf else None,
            "lift_ci95_wald": lf.ci95 if lf else None,
            "lift_ci95_clustered": lf.ci95_clustered if lf else None,
            "lift_ci95_is_clustered": lf.is_clustered if lf else None,
            "lift_low": lf.interval[0] if lf else None,
            "lift_high": lf.interval[1] if lf else None,
            "reading": lf.reading.value if lf else None,
            "sample_size": self.sample_size,
            "horizon": self.horizon,
            "hit_rate_ci95_low": iv.low if iv else None,
            "hit_rate_ci95_high": iv.high if iv else None,
            "hit_rate_ci95_half_width": iv.half_width if iv else None,
            "reported_ci95": self.reported_ci95,
            "mean_move_in_favour": self.mean_move_in_favour,
            "scope": self.scope,
        }


@dataclass
class Report:
    """Aggregate view over a watchlist."""

    signals: list[Signal] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    """Ticker -> error message, for symbols that could not be fetched."""

    timeframe: str = "1d"
    within_bars: int | None = None
    disclaimer: str = ""

    def by_verdict(self, verdict: Verdict) -> list[Signal]:
        return [s for s in self.signals if s.verdict is verdict]

    @property
    def counts(self) -> dict[str, int]:
        """Signal count per verdict, always including every verdict key."""
        out = {v.value: 0 for v in Verdict}
        for s in self.signals:
            out[s.verdict.value] += 1
        return out

    @property
    def no_edge_share(self) -> float:
        """Fraction of signals that do not demonstrate an edge over baseline.

        Counts the measured-and-nothing (``NO_EDGE``) together with the
        unmeasurable (``NO_BASELINE``, ``NO_DATA``): a pattern whose edge was
        never established is not evidence of one. Use :attr:`unmeasured_share`
        to see how much of that is simply missing data.
        """
        if not self.signals:
            return 0.0
        weak = sum(1 for s in self.signals if not s.verdict.is_actionable)
        return weak / len(self.signals)

    @property
    def unmeasured_share(self) -> float:
        """Fraction of signals whose edge could not be measured at all.

        A high value means the API response carried no baselines, not that the
        patterns were tested and found wanting.
        """
        if not self.signals:
            return 0.0
        unmeasured = sum(1 for s in self.signals if not s.verdict.is_measured)
        return unmeasured / len(self.signals)

    def ranked(self) -> list[Signal]:
        """Signals ordered by how far their lift separates from zero.

        Signals that beat or trail their baseline come first, then measured
        signals with no edge, then the ones nothing could be said about. Ties
        break on recency.
        """

        def key(s: Signal) -> tuple[int, float, int]:
            verdict = s.verdict
            if verdict.is_actionable:
                rank = 0
            elif verdict.is_measured:
                rank = 1
            else:
                rank = 2
            lf = s.lift
            if lf is None:
                return (rank, 0.0, s.bars_ago)
            low, high = lf.interval
            separation = max(low, -high)
            return (rank, -separation, s.bars_ago)

        return sorted(self.signals, key=key)

    def to_dict(self) -> dict[str, Any]:
        return {
            "timeframe": self.timeframe,
            "within_bars": self.within_bars,
            "counts": self.counts,
            "no_edge_share": self.no_edge_share,
            "unmeasured_share": self.unmeasured_share,
            "signals": [s.to_dict() for s in self.ranked()],
            "errors": self.errors,
            "disclaimer": self.disclaimer,
        }


def infer_direction(pattern: str, win_rate: float | None, hit_rate: float | None) -> Direction:
    """Best-effort direction for a pattern name.

    Known names come from :data:`DIRECTIONS`. For unknown names we compare the
    reported hit rate against the raw win rate: patternfetch defines hit rate as
    "went its expected direction", so for a bullish pattern the two agree and for
    a bearish one they are complements.
    """
    known = DIRECTIONS.get(pattern)
    if known is not None:
        return known
    if win_rate is None or hit_rate is None:
        return "unknown"
    if abs(hit_rate - win_rate) <= abs(hit_rate - (1.0 - win_rate)):
        return "bullish"
    return "bearish"


def _lift_for(
    raw_evidence: Mapping[str, Any],
    direction: Direction,
    hit_rate: float | None,
    sample_size: int,
    timeframe: str,
    baselines: Mapping[str, Baseline] | None,
) -> Lift | None:
    """Take the API's lift block, or compute one from a caller-supplied baseline.

    Order matters: the server's own numbers win, because it measured the baseline
    on the same corpus the hit rate came from. A caller-supplied baseline is a
    fallback for responses written before baselines existed, and is only as good
    as its provenance. When neither is available the answer is ``None`` -- never a
    comparison against 50%.
    """
    raw_lift = raw_evidence.get("lift")
    if isinstance(raw_lift, Mapping):
        return Lift.from_api(raw_lift)
    if baselines is None or hit_rate is None:
        return None
    tf = str(raw_evidence.get("tf") or timeframe)
    baseline = baselines.get(tf)
    if baseline is None:
        return None
    return compute_lift(direction, hit_rate, sample_size, baseline)


def signals_from_brief(
    brief: dict[str, Any],
    ticker: str | None = None,
    within_bars: int | None = None,
    min_confidence: float = 0.0,
    baselines: Mapping[str, Baseline] | None = None,
) -> list[Signal]:
    """Turn a patternfetch brief into :class:`Signal` objects.

    Args:
        brief: A decoded ``/v1/demo`` or ``/v1/brief`` response.
        ticker: Override the symbol from ``header.sym``.
        within_bars: Keep only patterns that completed within this many bars of
            the most recent candle. ``None`` keeps everything.
        min_confidence: Drop patterns below this geometric confidence score.
        baselines: Timeframe -> measured pattern-free rates, used only when the
            response carries no ``evidence.lift`` block. This package ships no
            baselines of its own; supplying one you did not measure yourself is
            how you end up with a confident wrong answer.

    Returns:
        Signals ordered as the API returned them.
    """
    header = brief.get("header", {}) or {}
    analysis = brief.get("analysis", {}) or {}
    sym = ticker or header.get("sym", "?")
    tf = header.get("tf", "?")
    total = int(header.get("n", 0))

    out: list[Signal] = []
    for raw in analysis.get("patterns", []) or []:
        at = int(raw.get("at", 0))
        span = int(raw.get("span", 1))
        confidence = float(raw.get("confidence", 0.0))
        # The pattern's last candle sits at (at + span - 1); the newest candle is
        # at index (total - 1). Guard against a missing header.n.
        bars_ago = max(0, total - at - span) if total else 0
        if within_bars is not None and bars_ago > within_bars:
            continue
        if confidence < min_confidence:
            continue

        ev = raw.get("evidence") or {}
        dist_raw = ev.get("dist") or {}
        outcomes = Outcomes.from_api(dist_raw) if dist_raw else None
        hit_rate = float(ev["hitRate"]) if "hitRate" in ev else None
        sample_size = int(ev.get("n", 0))
        direction = infer_direction(
            str(raw.get("name", "")),
            outcomes.win_rate if outcomes else None,
            hit_rate,
        )
        out.append(
            Signal(
                ticker=str(sym),
                timeframe=str(tf),
                pattern=str(raw.get("name", "unknown")),
                confidence=confidence,
                bars_ago=bars_ago,
                direction=direction,
                hit_rate=hit_rate,
                sample_size=sample_size,
                horizon=int(ev["horizon"]) if "horizon" in ev else None,
                scope=ev.get("scope"),
                reported_ci95=float(ev["ci95"]) if "ci95" in ev else None,
                lift=_lift_for(ev, direction, hit_rate, sample_size, str(tf), baselines),
                outcomes=outcomes,
                definition=ev.get("definition"),
                at=at,
                span=span,
            )
        )
    return out


def build_report(
    briefs: Sequence[dict[str, Any]],
    timeframe: str = "1d",
    within_bars: int | None = None,
    min_confidence: float = 0.0,
    errors: dict[str, str] | None = None,
    baselines: Mapping[str, Baseline] | None = None,
) -> Report:
    """Combine several briefs into one :class:`Report`."""
    signals: list[Signal] = []
    disclaimer = ""
    for brief in briefs:
        signals.extend(
            signals_from_brief(
                brief,
                within_bars=within_bars,
                min_confidence=min_confidence,
                baselines=baselines,
            )
        )
        disclaimer = brief.get("disclaimer", disclaimer) or disclaimer
    return Report(
        signals=signals,
        errors=dict(errors or {}),
        timeframe=timeframe,
        within_bars=within_bars,
        disclaimer=disclaimer,
    )
