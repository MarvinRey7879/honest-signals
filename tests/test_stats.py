"""Tests for the Wilson interval, the baseline, the lift and its classification."""

from __future__ import annotations

import json
import math
from pathlib import Path
from statistics import NormalDist

import pytest

from honest_signals.stats import (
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
    z_for_confidence,
)

# The measured pattern-free daily rates for US stocks, horizon 10, as of
# 2026-07-18. Every "is this pattern any good" question in this file is asked
# against these numbers, never against 0.5.
STOCK_1D = Baseline(tf="1d", horizon=10, n=46038, up=0.578413, down=0.419979, flat=0.001607)
CRYPTO_1D = Baseline(tf="1d", horizon=10, n=2839, up=0.493484, down=0.506164, flat=0.000352)


class TestWilsonInterval:
    def test_matches_published_value(self):
        # Wilson 95% for 0.5 on n=100 is the textbook [0.4038, 0.5962].
        iv = wilson_interval(0.5, 100)
        assert iv.low == pytest.approx(0.4038, abs=1e-4)
        assert iv.high == pytest.approx(0.5962, abs=1e-4)

    def test_centre_shifts_toward_half_for_small_n(self):
        iv = wilson_interval(1.0, 5)
        assert iv.high == 1.0
        assert iv.low < 1.0
        assert (iv.low + iv.high) / 2 < 1.0

    def test_stays_inside_unit_range_at_extremes(self):
        for hit_rate, n in [(0.0, 3), (1.0, 3), (0.01, 10), (0.99, 10)]:
            iv = wilson_interval(hit_rate, n)
            assert 0.0 <= iv.low <= iv.high <= 1.0

    def test_interval_narrows_as_n_grows(self):
        widths = [wilson_interval(0.45, n).half_width for n in (50, 500, 5000, 50000)]
        assert widths == sorted(widths, reverse=True)

    def test_zero_samples_gives_no_information(self):
        iv = wilson_interval(0.7, 0)
        assert (iv.low, iv.high) == (0.0, 1.0)
        assert iv.n == 0

    def test_close_to_normal_approximation_for_large_n(self):
        # patternfetch reports ci95 as a normal-approx half-width on the hit rate;
        # at n=12799 the two methods agree to well under a percentage point.
        iv = wilson_interval(0.413, 12799)
        assert iv.half_width == pytest.approx(0.009, abs=0.001)

    def test_half_width_matches_bounds(self):
        iv = wilson_interval(0.4, 200)
        assert iv.half_width == pytest.approx((iv.high - iv.low) / 2)

    def test_excludes(self):
        iv = wilson_interval(0.413, 12799)
        assert iv.excludes(0.5)
        assert not iv.excludes(0.413)

    def test_a_tight_hit_rate_interval_says_nothing_about_edge(self):
        # The trap this package exists to close. bearish_engulfing hits 41.3% on
        # 12,799 samples, and the Wilson interval on that rate confidently
        # excludes 0.5 -- which looks like a reliable inverse signal and is not.
        iv = wilson_interval(0.413, 12799)
        assert iv.excludes(0.5)
        # Against the rate an arbitrary stock falls at, it is nothing at all.
        lift = compute_lift("bearish", 0.413, 12799, STOCK_1D, clustered_ci95=0.02602)
        assert lift is not None and not lift.informative

    def test_str_is_readable(self):
        assert "n=100" in str(wilson_interval(0.5, 100))

    @pytest.mark.parametrize("bad", [-0.1, 1.1, math.nan])
    def test_rejects_out_of_range_hit_rate(self, bad):
        with pytest.raises(ValueError):
            wilson_interval(bad, 10)

    def test_rejects_negative_n(self):
        with pytest.raises(ValueError):
            wilson_interval(0.5, -1)

    def test_higher_confidence_widens(self):
        wide = wilson_interval(0.5, 100, 0.99).half_width
        narrow = wilson_interval(0.5, 100, 0.95).half_width
        assert wide > narrow


class TestZForConfidence:
    def test_known_values(self):
        assert z_for_confidence(0.95) == pytest.approx(1.96, abs=0.001)
        assert z_for_confidence(0.99) == pytest.approx(2.576, abs=0.001)

    def test_interpolates_unlisted_level(self):
        z = z_for_confidence(0.975)
        assert 1.96 < z < 2.576

    @pytest.mark.parametrize("bad", [0.0, 1.0, -0.5, 2.0])
    def test_rejects_invalid(self, bad):
        with pytest.raises(ValueError):
            z_for_confidence(bad)


class TestBaseline:
    def test_stocks_drift_up_so_the_two_sides_are_not_symmetric(self):
        # The reason 50% is the wrong reference: over 10 days a US stock closed
        # higher 57.84% of the time and lower only 42.00%.
        assert STOCK_1D.up == pytest.approx(0.578413)
        assert STOCK_1D.down == pytest.approx(0.419979)
        assert STOCK_1D.up + STOCK_1D.down + STOCK_1D.flat == pytest.approx(1.0, abs=1e-5)
        assert STOCK_1D.up + STOCK_1D.down < 1.0  # flat closes are a miss both ways

    def test_crypto_barely_drifts(self):
        assert abs(CRYPTO_1D.up - 0.5) < 0.01

    def test_rate_for_picks_the_matching_side(self):
        assert STOCK_1D.rate_for("bullish") == pytest.approx(0.578413)
        assert STOCK_1D.rate_for("bearish") == pytest.approx(0.419979)

    def test_no_directional_claim_has_no_baseline(self):
        assert STOCK_1D.rate_for("neutral") is None
        assert STOCK_1D.rate_for("unknown") is None

    def test_from_api(self):
        b = Baseline.from_api(
            {"tf": "1h", "horizon": 10, "n": 40716, "up": 0.526795, "down": 0.47232}
        )
        assert b.tf == "1h" and b.n == 40716
        assert b.up == pytest.approx(0.526795)
        assert b.flat == 0.0

    def test_from_api_tolerates_missing_fields(self):
        b = Baseline.from_api({})
        assert b.n == 0 and b.up == 0.0


class TestDiffCi95:
    def test_wider_than_either_single_interval(self):
        # The baseline is estimated too, so the difference is less certain than
        # the hit rate alone.
        single = wilson_interval(0.413, 12799).half_width
        diff = diff_ci95(0.413, 12799, 0.419979, 46038)
        assert diff > single

    def test_matches_the_closed_form(self):
        expected = 1.9599639845 * math.sqrt(0.6 * 0.4 / 100 + 0.5 * 0.5 / 200)
        assert diff_ci95(0.6, 100, 0.5, 200) == pytest.approx(expected)

    def test_agrees_with_the_api_value(self):
        # evidence.ts computed 0.009636 for the bearish_engulfing daily bucket.
        # We can only feed it the hit rate as published (rounded to 0.413), so the
        # agreement is to the precision of that rounding, not to the last digit.
        assert diff_ci95(0.413, 12799, 0.419979, 46038) == pytest.approx(0.009636, abs=5e-5)

    def test_empty_sample_gives_zero(self):
        assert diff_ci95(0.5, 0, 0.5, 100) == 0.0
        assert diff_ci95(0.5, 100, 0.5, 0) == 0.0

    def test_narrows_as_samples_grow(self):
        widths = [diff_ci95(0.5, n, 0.5, n) for n in (100, 1000, 10000)]
        assert widths == sorted(widths, reverse=True)


class TestClusteredDiffCi95:
    def test_reduces_to_wald_when_every_sample_is_its_own_cluster(self):
        pattern = [ClusterSample(f"p{i}", i < 6) for i in range(10)]
        baseline = [ClusterSample(f"b{i}", i < 5) for i in range(10)]
        assert clustered_diff_ci95(pattern, baseline) == pytest.approx(diff_ci95(0.6, 10, 0.5, 10))

    def test_correlated_samples_widen_the_interval(self):
        # Same 20 outcomes. Clustered by day they are two shocks, not twenty
        # draws, and the interval reflects that.
        outcomes = [True] * 10 + [False] * 10
        baseline = [ClusterSample(f"b{i}", i < 5) for i in range(10)]
        independent = [ClusterSample(f"p{i}", hit) for i, hit in enumerate(outcomes)]
        correlated = [ClusterSample("2026-01-05" if hit else "2026-01-06", hit) for hit in outcomes]
        assert clustered_diff_ci95(correlated, baseline) > clustered_diff_ci95(
            independent, baseline
        )

    def test_inflation_is_the_same_order_as_on_the_live_corpus(self):
        # evidence.ts documents roughly 2-3x on the live daily stock corpus.
        # Here the arithmetic is exact: collapsing 20 pattern samples into 2
        # clusters raises that side's variance tenfold, and with the baseline
        # side held independent the half-width doubles.
        outcomes = [True] * 10 + [False] * 10
        baseline = [ClusterSample(f"b{i}", i < 5) for i in range(10)]
        independent = [ClusterSample(f"p{i}", hit) for i, hit in enumerate(outcomes)]
        correlated = [ClusterSample("2026-01-05" if hit else "2026-01-06", hit) for hit in outcomes]
        ratio = clustered_diff_ci95(correlated, baseline) / clustered_diff_ci95(
            independent, baseline
        )
        assert ratio == pytest.approx(2.0)

    def test_empty_side_gives_zero(self):
        assert clustered_diff_ci95([], [ClusterSample("a", True)]) == 0.0
        assert clustered_diff_ci95([ClusterSample("a", True)], []) == 0.0

    def test_accepts_any_iterable(self):
        pattern = (ClusterSample(f"p{i}", i < 3) for i in range(5))
        baseline = (ClusterSample(f"b{i}", i < 2) for i in range(5))
        assert clustered_diff_ci95(pattern, baseline) > 0


class TestDayCluster:
    def test_groups_by_utc_calendar_day(self):
        # Two ticks nine hours apart on the same UTC day are one shock.
        assert day_cluster(1767225600000) == day_cluster(1767225600000 + 9 * 3600_000)

    def test_different_days_differ(self):
        assert day_cluster(1767225600000) != day_cluster(1767225600000 + 86_400_000)

    def test_format_is_iso_date(self):
        assert day_cluster(1767225600000) == "2026-01-01"


class TestComputeLift:
    def test_the_headline_case_is_not_an_inverse_signal(self):
        # bearish_engulfing hits 41.3%. Measured against 50% that is a reliable
        # failure. Measured against the 42.00% rate at which stocks fall anyway,
        # it is 0.7pp of nothing.
        lift = compute_lift("bearish", 0.413, 12799, STOCK_1D, clustered_ci95=0.02602)
        assert lift is not None
        assert lift.lift == pytest.approx(-0.006979, abs=1e-6)
        assert not lift.informative
        assert lift.reading is Reading.INDISTINGUISHABLE

    def test_the_cleanest_illustration_is_exactly_zero(self):
        # head_and_shoulders 1d, top confidence band: 42.0% hit rate against a
        # 42.0% baseline. The pattern contributes +0.0pp.
        lift = compute_lift("bearish", 0.42, 2795, STOCK_1D, clustered_ci95=0.031202)
        assert lift is not None
        assert lift.lift_pp == pytest.approx(0.0, abs=0.005)
        assert lift.reading is Reading.INDISTINGUISHABLE

    def test_a_bullish_pattern_is_judged_against_the_up_rate(self):
        # bullish_engulfing hits 57.9%, which beats 50% comfortably and beats
        # 57.84% by 0.06pp.
        lift = compute_lift("bullish", 0.579, 11539, STOCK_1D, clustered_ci95=0.0241)
        assert lift is not None
        assert lift.baseline == pytest.approx(0.578413)
        assert lift.lift_pp == pytest.approx(0.06, abs=0.01)
        assert not lift.informative

    def test_a_real_edge_is_still_detected(self):
        lift = compute_lift("bullish", 0.65, 12000, STOCK_1D, clustered_ci95=0.025)
        assert lift is not None
        assert lift.informative
        assert lift.reading is Reading.ABOVE_BASELINE

    def test_underperforming_the_baseline_is_detected(self):
        lift = compute_lift("bearish", 0.35, 12799, STOCK_1D, clustered_ci95=0.026)
        assert lift is not None
        assert lift.informative
        assert lift.reading is Reading.BELOW_BASELINE

    def test_missing_baseline_yields_nothing_rather_than_a_guess(self):
        assert compute_lift("bearish", 0.413, 12799, None) is None

    def test_empty_pattern_sample_yields_nothing(self):
        assert compute_lift("bearish", 0.5, 0, STOCK_1D) is None

    def test_empty_baseline_sample_yields_nothing(self):
        thin = Baseline(tf="1d", horizon=10, n=0, up=0.5, down=0.5)
        assert compute_lift("bearish", 0.5, 100, thin) is None

    def test_neutral_patterns_have_nothing_to_beat(self):
        assert compute_lift("neutral", 0.5, 1000, STOCK_1D) is None
        assert compute_lift("unknown", 0.5, 1000, STOCK_1D) is None

    def test_small_sample_cannot_establish_an_edge(self):
        # 60% for a bullish pattern is 2.2pp over baseline -- on 30 samples the
        # interval on the difference is an order of magnitude wider than that.
        lift = compute_lift("bullish", 0.60, 30, STOCK_1D)
        assert lift is not None
        assert lift.lift_pp == pytest.approx(2.16, abs=0.01)
        assert lift.ci95 > 0.15
        assert not lift.informative

    def test_clustered_half_width_decides_when_present(self):
        # Wald alone would call this informative; the honest interval does not.
        wald_only = compute_lift("bullish", 0.60, 12000, STOCK_1D)
        clustered = compute_lift("bullish", 0.60, 12000, STOCK_1D, clustered_ci95=0.05)
        assert wald_only is not None and clustered is not None
        assert wald_only.informative
        assert not clustered.informative
        assert clustered.decisive_ci95 == 0.05

    def test_falls_back_to_wald_when_no_clustering_is_available(self):
        lift = compute_lift("bullish", 0.65, 12000, STOCK_1D)
        assert lift is not None
        assert lift.ci95_clustered is None
        assert lift.decisive_ci95 == lift.ci95
        assert not lift.is_clustered

    def test_never_uses_a_half_reference(self):
        # A bearish pattern at exactly 50% is 8pp ABOVE the rate stocks fall at.
        lift = compute_lift("bearish", 0.50, 12000, STOCK_1D, clustered_ci95=0.02)
        assert lift is not None
        assert lift.lift > 0
        assert lift.reading is Reading.ABOVE_BASELINE


class TestLift:
    def test_interval_is_centred_on_the_lift(self):
        lift = Lift(baseline=0.42, baseline_n=46038, lift=0.05, ci95=0.01, ci95_clustered=0.03)
        assert lift.interval == pytest.approx((0.02, 0.08))

    def test_decisive_prefers_the_clustered_half_width(self):
        lift = Lift(baseline=0.42, baseline_n=100, lift=0.05, ci95=0.01, ci95_clustered=0.03)
        assert lift.decisive_ci95 == 0.03
        assert lift.is_clustered

    def test_percentage_point_helpers(self):
        lift = Lift(baseline=0.42, baseline_n=100, lift=-0.0123, ci95=0.02)
        assert lift.lift_pp == pytest.approx(-1.23)
        assert lift.ci95_pp == pytest.approx(2.0)

    def test_str_flags_a_wald_only_interval(self):
        assert "too narrow" in str(Lift(baseline=0.42, baseline_n=100, lift=0.05, ci95=0.01))
        clustered = Lift(baseline=0.42, baseline_n=100, lift=0.05, ci95=0.01, ci95_clustered=0.03)
        assert "too narrow" not in str(clustered)

    def test_from_api_reads_the_real_field_names(self):
        lift = Lift.from_api(
            {
                "baseline": 0.419979,
                "baselineN": 46038,
                "lift": 2.1e-05,
                "ci95": 0.018845,
                "ci95Clustered": 0.031202,
                "informative": False,
                "reading": "indistinguishable-from-baseline",
            }
        )
        assert lift.baseline == pytest.approx(0.419979)
        assert lift.baseline_n == 46038
        assert lift.ci95_clustered == pytest.approx(0.031202)
        assert lift.reading is Reading.INDISTINGUISHABLE
        assert not lift.informative

    def test_from_api_without_clustering(self):
        lift = Lift.from_api(
            {
                "baseline": 0.5,
                "baselineN": 100,
                "lift": 0.1,
                "ci95": 0.05,
                "informative": True,
                "reading": "above-baseline",
            }
        )
        assert lift.ci95_clustered is None
        assert not lift.is_clustered
        assert lift.reading is Reading.ABOVE_BASELINE

    def test_from_api_tolerates_an_unrecognised_reading(self):
        lift = Lift.from_api({"baseline": 0.5, "baselineN": 10, "lift": 0.0, "reading": "???"})
        assert lift.reading is Reading.INDISTINGUISHABLE

    def test_from_api_tolerates_missing_fields(self):
        lift = Lift.from_api({})
        assert lift.baseline == 0.0 and lift.baseline_n == 0

    def test_readings_match_the_api_strings(self):
        assert Reading.ABOVE_BASELINE.value == "above-baseline"
        assert Reading.BELOW_BASELINE.value == "below-baseline"
        assert Reading.INDISTINGUISHABLE.value == "indistinguishable-from-baseline"


class TestClassify:
    def test_above_baseline(self):
        lift = compute_lift("bullish", 0.65, 12000, STOCK_1D, clustered_ci95=0.025)
        assert classify(lift) is Verdict.BEATS_BASELINE

    def test_below_baseline(self):
        lift = compute_lift("bearish", 0.35, 12799, STOCK_1D, clustered_ci95=0.026)
        assert classify(lift) is Verdict.TRAILS_BASELINE

    def test_indistinguishable(self):
        lift = compute_lift("bearish", 0.413, 12799, STOCK_1D, clustered_ci95=0.02602)
        assert classify(lift) is Verdict.NO_EDGE

    def test_no_lift_but_evidence_is_an_open_question(self):
        assert classify(None, has_evidence=True) is Verdict.NO_BASELINE

    def test_no_evidence_at_all(self):
        assert classify(None, has_evidence=False) is Verdict.NO_DATA

    def test_no_baseline_is_not_no_edge(self):
        # The distinction the whole redesign turns on: "we could not measure" is
        # not "we measured and it was nothing".
        assert classify(None, has_evidence=True) is not Verdict.NO_EDGE
        assert not Verdict.NO_BASELINE.is_measured
        assert Verdict.NO_EDGE.is_measured

    def test_follows_the_api_reading(self):
        # A server that says "informative, above baseline" is taken at its word,
        # so a consumer never contradicts the source about the same numbers.
        lift = Lift(
            baseline=0.42,
            baseline_n=100,
            lift=0.09,
            ci95=0.02,
            informative=True,
            reading=Reading.ABOVE_BASELINE,
        )
        assert classify(lift) is Verdict.BEATS_BASELINE

    def test_uninformative_wins_over_a_stale_reading(self):
        lift = Lift(
            baseline=0.42,
            baseline_n=100,
            lift=0.09,
            ci95=0.2,
            informative=False,
            reading=Reading.ABOVE_BASELINE,
        )
        assert classify(lift) is Verdict.NO_EDGE

    def test_actionability(self):
        assert Verdict.BEATS_BASELINE.is_actionable
        assert Verdict.TRAILS_BASELINE.is_actionable
        assert not Verdict.NO_EDGE.is_actionable
        assert not Verdict.NO_BASELINE.is_actionable
        assert not Verdict.NO_DATA.is_actionable

    def test_measuredness(self):
        assert Verdict.NO_EDGE.is_measured
        assert not Verdict.NO_DATA.is_measured

    def test_verdict_is_a_str_enum(self):
        assert Verdict.NO_EDGE.value == "no_edge"
        assert Verdict.NO_EDGE == "no_edge"

    def test_no_coin_flip_verdict_survives(self):
        # Guards the redesign: nothing in this package classifies against 50%.
        names = {v.name for v in Verdict}
        assert names == {
            "BEATS_BASELINE",
            "TRAILS_BASELINE",
            "NO_EDGE",
            "NO_BASELINE",
            "NO_DATA",
        }


def test_interval_is_a_plain_tuple():
    iv = Interval(point=0.5, low=0.4, high=0.6, n=10, confidence=0.95)
    assert tuple(iv)[:3] == (0.5, 0.4, 0.6)


def test_the_whole_sweep_of_measured_stock_patterns_is_flat():
    """None of the six daily stock patterns clears its own baseline.

    Scoped to US stocks & ETFs on purpose. There the strong claim holds without
    qualification -- 0 of 60 cells separate. It does NOT generalise to the whole
    105-cell sweep: three crypto cells do separate, and one of them lands above
    its baseline. See ``test_the_sweep_headline_is_three_of_105_not_zero``.

    Hit rates and clustered half-widths as measured on 2026-07-18.
    """
    measured = [
        ("bearish_engulfing", "bearish", 0.413, 12799, 0.02602),
        ("bullish_engulfing", "bullish", 0.579, 11539, 0.0241),
        ("double_top", "bearish", 0.431, 7508, 0.0288),
        ("double_bottom", "bullish", 0.571, 6700, 0.0301),
        ("hammer", "bullish", 0.562, 12605, 0.0233),
        ("head_and_shoulders", "bearish", 0.42, 2795, 0.031202),
    ]
    for name, direction, hit, n, clustered in measured:
        lift = compute_lift(direction, hit, n, STOCK_1D, clustered_ci95=clustered)
        assert lift is not None, name
        assert classify(lift) is Verdict.NO_EDGE, f"{name} unexpectedly separated from baseline"


SNAPSHOT_PATH = (
    Path(__file__).resolve().parents[1] / "notebooks" / "evidence_snapshot_2026-07-18.json"
)


@pytest.mark.skipif(not SNAPSHOT_PATH.exists(), reason="evidence snapshot not in the checkout")
def test_the_sweep_headline_is_three_of_105_not_zero():
    """Guards the headline claim against drifting back into an absolute.

    The claim is NOT "none of the 105 buckets beats its pattern-free baseline".
    Three of the 105 clear an uncorrected cluster-robust 95% interval, all three
    on crypto (0 of 60 on US stocks & ETFs, 3 of 45 on major crypto pairs), and
    exactly one of them -- double_top 1d 0.50-0.75, +9.78pp on n=149 -- lands
    ABOVE its baseline. Three is fewer than the ~5.25 chance alone would produce
    at alpha=0.05 over 105 tests, and none survives Bonferroni: that needs
    z > 3.49 and the largest z in the sweep is 2.69.

    If this test ever fails, fix the prose in README.md and the notebook too --
    they state these same numbers.
    """
    snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    cells = [c for c in snapshot["cells"] if c["lift"]]
    assert len(cells) == 105

    separated = [c for c in cells if c["lift"]["informative"]]
    assert len(separated) == 3, "the sweep found three standouts, not zero"
    assert {c["scope"] for c in separated} == {"major crypto pairs"}

    assert sum(1 for c in separated if c["scope"] == "US stocks & ETFs") == 0
    assert sum(1 for c in separated if c["scope"] == "major crypto pairs") == 3
    assert sum(1 for c in cells if c["scope"] == "US stocks & ETFs") == 60
    assert sum(1 for c in cells if c["scope"] == "major crypto pairs") == 45

    # Exactly one of the 105 lands above its baseline, and it is named.
    above = [c for c in separated if c["lift"]["lift"] > 0]
    assert len(above) == 1
    winner = above[0]
    assert (winner["pattern"], winner["tf"], winner["band"]) == ("double_top", "1d", "0.50-0.75")
    assert winner["n"] == 149
    assert winner["lift"]["lift"] * 100 == pytest.approx(9.78, abs=0.01)
    assert winner["lift"]["ci95Clustered"] * 100 == pytest.approx(8.42, abs=0.01)

    # Fewer standouts than chance alone would produce, and none survives correction.
    expected_by_chance = 0.05 * len(cells)
    assert expected_by_chance == pytest.approx(5.25)
    assert len(separated) < expected_by_chance

    zs = [abs(c["lift"]["lift"]) / (c["lift"]["ci95Clustered"] / 1.96) for c in cells]
    z_bonferroni = NormalDist().inv_cdf(1 - (0.05 / len(cells)) / 2)
    assert z_bonferroni == pytest.approx(3.49, abs=0.01)
    assert max(zs) == pytest.approx(2.69, abs=0.01)
    assert sum(1 for z in zs if z > z_bonferroni) == 0
