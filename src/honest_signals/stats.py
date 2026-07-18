"""Statistics for judging a pattern against the market's own baseline.

Everything here is stdlib-only. The module answers one question honestly: given
that a pattern went its expected direction ``k`` times out of ``n`` historical
occurrences, does that tell us anything the market's own drift did not already?

**The reference point is the baseline, not 50%.** This is the whole point of the
module, and getting it wrong is the single most common way a pattern tool
misleads people. US equities drift upward, so over a 10-bar forward window an
arbitrary US stock closed *lower* only 42.00% of the time. A bearish pattern that
resolves downward 41.3% of the time is therefore not an inverse signal -- it is
the market average, dressed up as a finding. Measured against 50% it looks like a
reliable failure worth fading; measured against its own baseline it is nothing.

So the number that matters is the **lift**::

    lift = hit_rate - baseline

and the question is whether an interval around that difference excludes zero.

Two intervals show up here, and they are not interchangeable:

* :func:`wilson_interval` -- around the hit rate *itself*. Still the right tool for
  that job: it stays inside [0, 1] and behaves at small ``n`` where the textbook
  normal approximation does not. It says nothing about lift.
* :func:`diff_ci95` / :func:`clustered_diff_ci95` -- around the *difference*. Wider
  than either single interval, because the baseline is estimated too.

The clustered variant exists because pooled market data is not independent. A
bearish engulfing on AAPL and one on MSFT on the same day are one market move
observed twice, not two draws. The Wald interval counts them as two and comes out
too narrow. Measured over the 2026-07-18 tables, the cluster-robust half-width runs
about 2.1x the Wald one at the median on daily stocks (range 1.4-2.7x) and about
1.1x on daily crypto, where occurrences are spread over far fewer symbols. Across
all 105 cells, judging on the Wald interval would have produced 14 "findings" where
the cluster-robust interval produces 3 -- so the choice of interval is not a
rounding detail, it is most of the answer. Where a cluster-robust half-width is
available it decides the verdict; the Wald one is kept only for continuity.

This mirrors ``packages/shared/src/evidence.ts`` in the patternfetch API, so the
field names, the fallback order and the ``informative`` decision agree with what
the server computes.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, NamedTuple

__all__ = [
    "Interval",
    "Baseline",
    "ClusterSample",
    "Lift",
    "Reading",
    "Verdict",
    "wilson_interval",
    "diff_ci95",
    "clustered_diff_ci95",
    "day_cluster",
    "compute_lift",
    "classify",
    "z_for_confidence",
]

# Two-sided critical values. 95% is the default everywhere in this package
# because that is what patternfetch reports, which keeps comparisons honest.
_Z_TABLE = {0.80: 1.2815515655, 0.90: 1.6448536270, 0.95: 1.9599639845, 0.99: 2.5758293035}


def z_for_confidence(confidence: float = 0.95) -> float:
    """Return the two-sided z critical value for a confidence level.

    Falls back to an inverse-normal approximation for levels not in the table.

    Note:
        ``evidence.ts`` hardcodes the rounded ``1.96``; we use the exact
        ``1.95996...``. The two differ by 0.002% and never change a verdict.
    """
    if confidence in _Z_TABLE:
        return _Z_TABLE[confidence]
    if not 0.0 < confidence < 1.0:
        raise ValueError(f"confidence must be in (0, 1), got {confidence}")
    return _inverse_normal_cdf(1.0 - (1.0 - confidence) / 2.0)


def _inverse_normal_cdf(p: float) -> float:
    """Acklam's rational approximation to the standard normal quantile.

    The coefficient tables and the Horner evaluations below are laid out by hand
    to stay legible against the published constants, so the formatter is off for
    this function.
    """
    # fmt: off
    a = [-3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02,
         1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00]
    b = [-5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02,
         6.680131188771972e01, -1.328068155288572e01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00,
         -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00,
         3.754408661907416e00]
    p_low, p_high = 0.02425, 1 - 0.02425
    if p < p_low:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if p > p_high:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
                ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
           (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
    # fmt: on


class Interval(NamedTuple):
    """A confidence interval around an observed proportion."""

    point: float
    low: float
    high: float
    n: int
    confidence: float

    @property
    def half_width(self) -> float:
        """Half the interval width -- comparable to patternfetch's ``ci95``."""
        return (self.high - self.low) / 2.0

    def excludes(self, value: float) -> bool:
        """True when ``value`` lies outside the interval."""
        return value < self.low or value > self.high

    def __str__(self) -> str:
        return f"{self.point:.1%} [{self.low:.1%}, {self.high:.1%}] n={self.n}"


def wilson_interval(hit_rate: float, n: int, confidence: float = 0.95) -> Interval:
    """Wilson score interval for a binomial proportion.

    Use this for the *hit rate itself*. It is not the interval to judge an edge
    with -- see :func:`diff_ci95` and :func:`clustered_diff_ci95` for that.

    Args:
        hit_rate: Observed proportion of successes, in [0, 1].
        n: Number of independent trials.
        confidence: Two-sided confidence level, default 0.95.

    Returns:
        An :class:`Interval`. For ``n == 0`` the interval spans [0, 1], which is
        the honest answer: no observations means no information.

    Raises:
        ValueError: If ``hit_rate`` is outside [0, 1] or ``n`` is negative.
    """
    if not 0.0 <= hit_rate <= 1.0:
        raise ValueError(f"hit_rate must be in [0, 1], got {hit_rate}")
    if n < 0:
        raise ValueError(f"n must be non-negative, got {n}")
    if n == 0:
        return Interval(point=hit_rate, low=0.0, high=1.0, n=0, confidence=confidence)

    z = z_for_confidence(confidence)
    z2 = z * z
    denom = 1.0 + z2 / n
    centre = (hit_rate + z2 / (2 * n)) / denom
    spread = (z / denom) * math.sqrt(hit_rate * (1 - hit_rate) / n + z2 / (4 * n * n))
    return Interval(
        point=hit_rate,
        low=max(0.0, centre - spread),
        high=min(1.0, centre + spread),
        n=n,
        confidence=confidence,
    )


# --- baseline ---------------------------------------------------------------


@dataclass(frozen=True)
class Baseline:
    """Pattern-free directional rates for one (timeframe, horizon) cell.

    How often an arbitrary non-overlapping forward window of ``horizon`` bars
    ended up, down, or exactly unchanged -- with no pattern involved at all. This
    is the number a pattern has to beat to have said anything.

    ``flat`` is tracked explicitly because an unchanged close counts as a *miss*
    for a bullish and a bearish pattern alike, so ``up + down + flat == 1`` while
    ``up + down < 1``.

    Example:
        The US daily stock corpus at horizon 10 (as of 2026-07-18) has
        ``up=0.5784, down=0.4200``. Any bearish pattern starts from 42.00%, not
        from 50%.
    """

    tf: str
    horizon: int
    n: int
    up: float
    down: float
    flat: float = 0.0

    def rate_for(self, direction: str) -> float | None:
        """The pattern-free rate a pattern of this direction has to beat.

        ``None`` for neutral or unknown directions, which make no directional
        claim and therefore have nothing to be lifted above.
        """
        if direction == "bullish":
            return self.up
        if direction == "bearish":
            return self.down
        return None

    @classmethod
    def from_api(cls, raw: Mapping[str, Any]) -> Baseline:
        """Build from an API ``baselines[tf]`` block."""
        return cls(
            tf=str(raw.get("tf", "?")),
            horizon=int(raw.get("horizon", 0)),
            n=int(raw.get("n", 0)),
            up=float(raw.get("up", 0.0)),
            down=float(raw.get("down", 0.0)),
            flat=float(raw.get("flat", 0.0)),
        )


# --- interval on the difference ---------------------------------------------


def diff_ci95(p1: float, n1: int, p0: float, n0: int, confidence: float = 0.95) -> float:
    """Half-width on the difference of two proportions (two-sample Wald).

    Wider than either single interval, because the baseline is itself estimated.
    Returns 0.0 when either sample is empty.

    This assumes ``n`` **independent** draws on each side, which pooled market
    data violates. Prefer :func:`clustered_diff_ci95` where the raw samples are
    available; this one is reported for continuity and is known to be too narrow.
    """
    if n1 <= 0 or n0 <= 0:
        return 0.0
    z = z_for_confidence(confidence)
    return z * math.sqrt(p1 * (1 - p1) / n1 + p0 * (1 - p0) / n0)


class ClusterSample(NamedTuple):
    """One measured outcome tagged with the group whose members share a shock."""

    cluster: str
    hit: bool


def day_cluster(timestamp_ms: int) -> str:
    """UTC calendar day for a millisecond timestamp -- the cluster unit.

    Every ticker's occurrence on a given day resolves into the same market move,
    so those samples are one shock, not many.
    """
    return datetime.fromtimestamp(timestamp_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")


def clustered_diff_ci95(
    pattern: Iterable[ClusterSample],
    baseline: Iterable[ClusterSample],
    confidence: float = 0.95,
) -> float:
    """Cluster-robust half-width on the lift (sandwich / influence-function).

    Each observation contributes an influence value to the lift -- ``+(x - p1)/n1``
    for a pattern sample, ``-(y - p0)/n0`` for a baseline sample. Summing within a
    cluster and then summing the *squared* cluster totals gives a variance that
    lets samples inside a cluster be arbitrarily correlated. With every sample in
    its own cluster this reduces to the Wald result.

    Still a floor, not a ceiling: day clusters absorb the cross-sectional market
    factor, but two samples on different days whose forward windows overlap are
    not separated by this. Returns 0.0 when either side is empty.

    Args:
        pattern: Outcomes following the pattern, each tagged with its cluster.
        baseline: Pattern-free outcomes, same tagging.
        confidence: Two-sided confidence level, default 0.95.
    """
    pat = list(pattern)
    base = list(baseline)
    n1, n0 = len(pat), len(base)
    if n1 <= 0 or n0 <= 0:
        return 0.0

    p1 = sum(1 for s in pat if s.hit) / n1
    p0 = sum(1 for s in base if s.hit) / n0

    by_cluster: dict[str, float] = {}
    for s in pat:
        by_cluster[s.cluster] = by_cluster.get(s.cluster, 0.0) + ((1.0 if s.hit else 0.0) - p1) / n1
    for s in base:
        by_cluster[s.cluster] = by_cluster.get(s.cluster, 0.0) - ((1.0 if s.hit else 0.0) - p0) / n0

    variance = sum(total * total for total in by_cluster.values())
    return z_for_confidence(confidence) * math.sqrt(variance)


# --- lift -------------------------------------------------------------------


class Reading(str, Enum):
    """How a lift reads once its own interval is taken into account.

    Deliberately *not* a comparison with 50%. Values mirror the API's
    ``LiftReading`` strings exactly.
    """

    ABOVE_BASELINE = "above-baseline"
    """The lift interval sits entirely above zero."""

    BELOW_BASELINE = "below-baseline"
    """The lift interval sits entirely below zero."""

    INDISTINGUISHABLE = "indistinguishable-from-baseline"
    """The lift interval contains zero: the pattern adds nothing over the market's
    own drift, whatever the headline hit rate happens to look like."""


@dataclass(frozen=True)
class Lift:
    """A pattern's measured edge over its pattern-free baseline.

    ``lift`` is the only figure here that belongs to the pattern. ``hit_rate``
    belongs mostly to the market.
    """

    baseline: float
    """Direction-matched unconditional rate: P(up) for bullish, P(down) for bearish."""

    baseline_n: int
    """Independent windows behind the baseline."""

    lift: float
    """``hit_rate - baseline``, as a fraction. Positive means the pattern added something."""

    ci95: float
    """Half-width on the difference, independent-sample Wald. Known to be too narrow."""

    ci95_clustered: float | None = None
    """Cluster-robust half-width -- the honest interval, ~2.1x the Wald one on daily stocks.

    ``None`` when the harness had no timestamps to cluster on.
    """

    informative: bool = False
    """Does the interval exclude zero? Decided on :attr:`decisive_ci95`."""

    reading: Reading = Reading.INDISTINGUISHABLE

    @property
    def decisive_ci95(self) -> float:
        """The widest half-width actually available -- the one the verdict rests on.

        Calling a pattern informative on the strength of an interval we know is
        too narrow would just be the old defect wearing a new field name.
        """
        return self.ci95 if self.ci95_clustered is None else self.ci95_clustered

    @property
    def is_clustered(self) -> bool:
        """True when the verdict rests on the cluster-robust interval.

        When this is False the verdict rests on the Wald interval, which is too
        narrow for pooled market data -- so a claimed edge is optimistic.
        """
        return self.ci95_clustered is not None

    @property
    def interval(self) -> tuple[float, float]:
        """``(low, high)`` bounds on the lift, using :attr:`decisive_ci95`."""
        half = self.decisive_ci95
        return (self.lift - half, self.lift + half)

    @property
    def lift_pp(self) -> float:
        """The lift in percentage points."""
        return self.lift * 100.0

    @property
    def ci95_pp(self) -> float:
        """The decisive half-width in percentage points."""
        return self.decisive_ci95 * 100.0

    def __str__(self) -> str:
        sign = "+" if self.lift >= 0 else ""
        tag = "" if self.is_clustered else " (Wald, too narrow)"
        return (
            f"{sign}{self.lift_pp:.1f}pp vs {self.baseline:.1%} baseline "
            f"+/-{self.ci95_pp:.1f}pp{tag}"
        )

    @classmethod
    def from_api(cls, raw: Mapping[str, Any]) -> Lift:
        """Build from an API ``evidence.lift`` block.

        Trusts the server's ``informative`` and ``reading`` rather than
        recomputing them, so a consumer never disagrees with the source about
        what the same numbers mean.
        """
        clustered = raw.get("ci95Clustered")
        try:
            reading = Reading(str(raw.get("reading", "")))
        except ValueError:
            reading = Reading.INDISTINGUISHABLE
        return cls(
            baseline=float(raw.get("baseline", 0.0)),
            baseline_n=int(raw.get("baselineN", 0)),
            lift=float(raw.get("lift", 0.0)),
            ci95=float(raw.get("ci95", 0.0)),
            ci95_clustered=float(clustered) if clustered is not None else None,
            informative=bool(raw.get("informative", False)),
            reading=reading,
        )


def compute_lift(
    direction: str,
    hit_rate: float,
    n: int,
    baseline: Baseline | None,
    clustered_ci95: float | None = None,
    confidence: float = 0.95,
) -> Lift | None:
    """Lift of one bucket over its direction-matched baseline.

    Returns ``None`` when there is nothing honest to say: a neutral or unknown
    direction, a missing baseline (an older API response, say), or an empty
    sample on either side. Callers must handle ``None`` -- **never** substitute a
    50% reference, which is the error this whole module exists to prevent.

    Args:
        direction: ``"bullish"``, ``"bearish"``, or anything else for no claim.
        hit_rate: The pattern's measured hit rate, in [0, 1].
        n: Independent occurrences behind ``hit_rate``.
        baseline: The pattern-free rates for the same cell.
        clustered_ci95: Cluster-robust half-width, when the caller has one.
            Decides ``informative`` where supplied.
        confidence: Two-sided confidence level, default 0.95.
    """
    if baseline is None or n <= 0 or baseline.n <= 0:
        return None
    base = baseline.rate_for(direction)
    if base is None:
        return None

    lift = hit_rate - base
    wald = diff_ci95(hit_rate, n, base, baseline.n, confidence)
    decisive = wald if clustered_ci95 is None else clustered_ci95
    informative = abs(lift) > decisive
    if not informative:
        reading = Reading.INDISTINGUISHABLE
    elif lift > 0:
        reading = Reading.ABOVE_BASELINE
    else:
        reading = Reading.BELOW_BASELINE

    return Lift(
        baseline=base,
        baseline_n=baseline.n,
        lift=lift,
        ci95=wald,
        ci95_clustered=clustered_ci95,
        informative=informative,
        reading=reading,
    )


# --- verdicts ---------------------------------------------------------------


class Verdict(str, Enum):
    """What a pattern's record says once the market's own drift is subtracted.

    The comparison is against the *baseline* using an interval on the difference,
    not against 50% and not on the point estimate. A bearish pattern hitting 41.3%
    across 12,799 occurrences sounds damning until you see that an arbitrary US
    stock fell 42.00% of the time over the same window -- at which point it is
    :attr:`NO_EDGE`.
    """

    BEATS_BASELINE = "beats_baseline"
    """The lift interval sits entirely above zero: the pattern added information."""

    TRAILS_BASELINE = "trails_baseline"
    """The lift interval sits entirely below zero: the pattern did worse than no
    pattern at all, by more than sampling error accounts for."""

    NO_EDGE = "no_edge"
    """The lift interval contains zero. Whatever the hit rate looks like, the
    pattern is indistinguishable from the market's own drift at this sample size."""

    NO_BASELINE = "no_baseline"
    """No lift could be measured -- the response carried no baseline for this cell,
    or a sample was empty. **Not** a licence to fall back on 50%: this verdict says
    the question is unanswered, not that the answer is 'no edge'."""

    NO_DATA = "no_data"
    """No backtested evidence at all for this pattern."""

    @property
    def is_actionable(self) -> bool:
        """True when the lift interval separates from zero in either direction."""
        return self in (Verdict.BEATS_BASELINE, Verdict.TRAILS_BASELINE)

    @property
    def is_measured(self) -> bool:
        """True when a lift was computable, whatever it came out to.

        Distinguishes "we measured, and it is nothing" from "we could not measure".
        """
        return self in (Verdict.BEATS_BASELINE, Verdict.TRAILS_BASELINE, Verdict.NO_EDGE)


_READING_TO_VERDICT = {
    Reading.ABOVE_BASELINE: Verdict.BEATS_BASELINE,
    Reading.BELOW_BASELINE: Verdict.TRAILS_BASELINE,
    Reading.INDISTINGUISHABLE: Verdict.NO_EDGE,
}


def classify(lift: Lift | None, has_evidence: bool = True) -> Verdict:
    """Turn a lift into a verdict.

    Args:
        lift: The measured edge over baseline, or ``None`` when none could be
            computed.
        has_evidence: Whether the pattern carried a backtest at all. Separates
            :attr:`Verdict.NO_BASELINE` (backtest, but no baseline to judge it
            against) from :attr:`Verdict.NO_DATA` (no backtest either).

    Returns:
        The corresponding :class:`Verdict`. Follows the ``reading`` the API
        reported where there is one, so a consumer never contradicts the source.
    """
    if lift is None:
        return Verdict.NO_BASELINE if has_evidence else Verdict.NO_DATA
    if not lift.informative:
        return Verdict.NO_EDGE
    return _READING_TO_VERDICT.get(lift.reading, Verdict.NO_EDGE)
