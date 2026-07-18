"""Tests for parsing briefs into signals and aggregating them."""

from __future__ import annotations

import dataclasses
import json

import pytest

from honest_signals.models import (
    Outcomes,
    Report,
    Signal,
    build_report,
    infer_direction,
    signals_from_brief,
)
from honest_signals.stats import Reading, Verdict


class TestSignalsFromBrief:
    def test_parses_every_pattern_from_a_real_response(self, aapl_brief):
        signals = signals_from_brief(aapl_brief)
        assert len(signals) == len(aapl_brief["analysis"]["patterns"])
        assert {s.ticker for s in signals} == {"AAPL"}
        assert {s.timeframe for s in signals} == {"1d"}

    def test_extracts_evidence(self, aapl_brief):
        signals = signals_from_brief(aapl_brief)
        engulfing = next(s for s in signals if s.pattern == "bearish_engulfing")
        assert engulfing.hit_rate == pytest.approx(0.413)
        assert engulfing.sample_size == 12799
        assert engulfing.horizon == 10
        assert engulfing.reported_ci95 == pytest.approx(0.009)
        assert engulfing.scope == "US stocks & ETFs"
        assert engulfing.definition and "no lookahead" in engulfing.definition

    def test_extracts_the_lift_block(self, spy_brief):
        signals = signals_from_brief(spy_brief)
        hs = next(s for s in signals if s.pattern == "head_and_shoulders")
        assert hs.lift is not None
        assert hs.baseline == pytest.approx(0.419979)
        assert hs.lift.baseline_n == 46038
        assert hs.lift.ci95_clustered == pytest.approx(0.031202)
        assert hs.lift.reading is Reading.INDISTINGUISHABLE

    def test_patterns_without_evidence_have_no_data(self, aapl_brief):
        signals = signals_from_brief(aapl_brief)
        dojis = [s for s in signals if s.pattern == "doji"]
        assert dojis, "fixture should contain doji detections"
        assert all(s.hit_rate is None for s in dojis)
        assert all(s.interval is None for s in dojis)
        assert all(s.lift is None for s in dojis)
        assert all(s.verdict is Verdict.NO_DATA for s in dojis)

    def test_bars_ago_counts_back_from_the_latest_candle(self, synthetic_brief):
        by_name = {s.pattern: s for s in signals_from_brief(synthetic_brief)}
        assert by_name["hammer"].bars_ago == 99  # at=0,  span=1, n=100
        assert by_name["doji"].bars_ago == 0  # at=98, span=2
        assert by_name["double_bottom"].bars_ago == 1
        assert by_name["bearish_engulfing"].bars_ago == 3

    def test_within_bars_filters_stale_patterns(self, synthetic_brief):
        recent = signals_from_brief(synthetic_brief, within_bars=5)
        assert "hammer" not in {s.pattern for s in recent}
        assert len(recent) == 5

    def test_within_zero_keeps_only_the_latest_bar(self, synthetic_brief):
        latest = signals_from_brief(synthetic_brief, within_bars=0)
        assert [s.pattern for s in latest] == ["doji"]

    def test_min_confidence_filters(self, synthetic_brief):
        strong = signals_from_brief(synthetic_brief, min_confidence=0.95)
        assert {s.pattern for s in strong} == {
            "bullish_engulfing",
            "bearish_engulfing",
            "double_top",
        }

    def test_ticker_override(self, aapl_brief):
        signals = signals_from_brief(aapl_brief, ticker="OVERRIDE")
        assert all(s.ticker == "OVERRIDE" for s in signals)

    def test_handles_empty_and_malformed_briefs(self):
        assert signals_from_brief({}) == []
        assert signals_from_brief({"analysis": {"patterns": None}}) == []
        assert signals_from_brief({"header": {}, "analysis": {}}) == []

    def test_missing_header_n_does_not_crash(self):
        brief = {
            "analysis": {"patterns": [{"name": "hammer", "at": 3, "span": 1, "confidence": 1.0}]}
        }
        (signal,) = signals_from_brief(brief)
        assert signal.bars_ago == 0


class TestResponsesWithoutLift:
    """The deployed API can lag the code that computes baselines.

    A response with evidence but no ``lift`` block must say so, not quietly
    reintroduce a 50% comparison.
    """

    def test_old_response_leaves_the_question_open(self, aapl_brief):
        signals = signals_from_brief(aapl_brief)
        rated = [s for s in signals if s.hit_rate is not None]
        assert rated, "fixture should carry backtested patterns"
        assert all(s.lift is None for s in rated)
        assert all(s.verdict is Verdict.NO_BASELINE for s in rated)

    def test_no_signal_is_ever_judged_against_one_half(self, aapl_brief):
        # bearish_engulfing at 41.3% would read as a confident inverse signal
        # against 50%. Without a baseline the package declines to say anything.
        signals = signals_from_brief(aapl_brief)
        engulfing = next(s for s in signals if s.pattern == "bearish_engulfing")
        assert engulfing.interval is not None and engulfing.interval.high < 0.5
        assert not engulfing.verdict.is_actionable
        assert not engulfing.verdict.is_measured

    def test_a_supplied_baseline_fills_the_gap(self, aapl_brief, stock_baselines):
        signals = signals_from_brief(aapl_brief, baselines=stock_baselines)
        engulfing = next(s for s in signals if s.pattern == "bearish_engulfing")
        assert engulfing.lift is not None
        assert engulfing.baseline == pytest.approx(0.419979)
        assert engulfing.lift_pp == pytest.approx(-0.70, abs=0.01)
        assert engulfing.verdict is Verdict.NO_EDGE

    def test_a_supplied_baseline_carries_no_clustering(self, aapl_brief, stock_baselines):
        # A caller-supplied baseline gives only the independent-sample Wald
        # interval, which is too narrow for pooled market data -- and can
        # therefore overcall an edge the server's clustered interval rejects.
        signals = signals_from_brief(aapl_brief, baselines=stock_baselines)
        hammer = next(s for s in signals if s.pattern == "hammer")
        assert hammer.lift is not None
        assert not hammer.lift.is_clustered
        assert hammer.verdict is Verdict.TRAILS_BASELINE
        # The same numbers with the measured cluster-robust half-width do not
        # separate from the baseline at all.
        assert abs(hammer.lift.lift) < 0.0233

    def test_a_baseline_for_another_timeframe_is_not_used(self, aapl_brief, crypto_baselines):
        four_hour = {"4h": crypto_baselines["1d"]}
        signals = signals_from_brief(aapl_brief, baselines=four_hour)
        assert all(s.lift is None for s in signals)

    def test_the_api_block_wins_over_a_supplied_baseline(self, spy_brief, crypto_baselines):
        # The server measured its baseline on the same corpus as the hit rate.
        signals = signals_from_brief(spy_brief, baselines=crypto_baselines)
        hs = next(s for s in signals if s.pattern == "head_and_shoulders")
        assert hs.baseline == pytest.approx(0.419979)  # stock baseline, not crypto

    def test_empty_sample_cannot_be_measured(self, empty_baseline_brief, stock_baselines):
        (signal,) = signals_from_brief(empty_baseline_brief, baselines=stock_baselines)
        assert signal.sample_size == 0
        assert signal.lift is None
        assert signal.verdict is Verdict.NO_BASELINE


class TestSignalProperties:
    def test_verdicts_across_the_synthetic_set(self, synthetic_brief):
        by_name = {s.pattern: s for s in signals_from_brief(synthetic_brief)}
        assert by_name["bullish_engulfing"].verdict is Verdict.BEATS_BASELINE
        assert by_name["bearish_engulfing"].verdict is Verdict.TRAILS_BASELINE
        assert by_name["double_bottom"].verdict is Verdict.NO_EDGE
        assert by_name["hammer"].verdict is Verdict.NO_BASELINE
        assert by_name["doji"].verdict is Verdict.NO_DATA

    def test_lift_is_signed_percentage_points(self, synthetic_brief):
        by_name = {s.pattern: s for s in signals_from_brief(synthetic_brief)}
        assert by_name["bullish_engulfing"].lift_pp == pytest.approx(7.16, abs=0.01)
        assert by_name["bearish_engulfing"].lift_pp == pytest.approx(-7.00, abs=0.01)
        assert by_name["doji"].lift_pp is None
        assert by_name["hammer"].lift_pp is None

    def test_the_real_sweep_lands_on_zero_lift(self, spy_brief):
        by_name = {s.pattern: s for s in signals_from_brief(spy_brief)}
        # 42.0% hit rate, 42.0% baseline: the pattern contributed nothing at all.
        assert by_name["head_and_shoulders"].hit_rate == pytest.approx(0.42)
        assert by_name["head_and_shoulders"].baseline == pytest.approx(0.42, abs=0.001)
        assert by_name["head_and_shoulders"].lift_pp == pytest.approx(0.0, abs=0.01)
        assert by_name["head_and_shoulders"].verdict is Verdict.NO_EDGE

    def test_every_measured_stock_pattern_shows_no_edge(self, spy_brief):
        signals = [s for s in signals_from_brief(spy_brief) if s.lift is not None]
        assert len(signals) == 6
        assert all(s.verdict is Verdict.NO_EDGE for s in signals)

    def test_the_two_nominal_crypto_findings_are_picked_up(self, btc_brief):
        by_name = {s.pattern: s for s in signals_from_brief(btc_brief)}
        assert by_name["double_top"].verdict is Verdict.BEATS_BASELINE
        assert by_name["double_bottom"].verdict is Verdict.TRAILS_BASELINE
        assert by_name["bearish_engulfing"].verdict is Verdict.NO_EDGE

    def test_wilson_interval_still_covers_the_hit_rate(self, spy_brief):
        engulfing = next(
            s for s in signals_from_brief(spy_brief) if s.pattern == "bearish_engulfing"
        )
        iv = engulfing.interval
        assert iv is not None
        assert iv.low < engulfing.hit_rate < iv.high

    def test_mean_move_is_signed_toward_the_stated_direction(self, synthetic_brief):
        by_name = {s.pattern: s for s in signals_from_brief(synthetic_brief)}
        assert by_name["bullish_engulfing"].mean_move_in_favour == pytest.approx(0.008)
        assert by_name["bearish_engulfing"].mean_move_in_favour == pytest.approx(-0.009)
        assert by_name["doji"].mean_move_in_favour is None

    def test_to_dict_is_json_serialisable(self, spy_brief):
        blob = json.dumps([s.to_dict() for s in signals_from_brief(spy_brief)])
        assert "bearish_engulfing" in blob

    def test_to_dict_carries_the_lift_fields(self, spy_brief):
        signal = next(s for s in signals_from_brief(spy_brief) if s.pattern == "head_and_shoulders")
        d = signal.to_dict()
        assert d["baseline"] == pytest.approx(0.419979)
        assert d["lift_pp"] == pytest.approx(0.0, abs=0.01)
        assert d["lift_ci95"] == pytest.approx(0.031202)
        assert d["lift_ci95_is_clustered"] is True
        assert d["reading"] == "indistinguishable-from-baseline"
        assert d["verdict"] == "no_edge"

    def test_to_dict_leaves_lift_fields_null_without_a_baseline(self, aapl_brief):
        signal = next(s for s in signals_from_brief(aapl_brief) if s.pattern == "bearish_engulfing")
        d = signal.to_dict()
        assert d["baseline"] is None
        assert d["lift"] is None
        assert d["verdict"] == "no_baseline"
        # The hit rate and its own interval are still reported -- they are real.
        assert d["hit_rate"] == pytest.approx(0.413)
        assert d["hit_rate_ci95_high"] is not None

    def test_signal_is_frozen(self):
        signal = Signal(ticker="X", timeframe="1d", pattern="hammer", confidence=1.0, bars_ago=0)
        with pytest.raises(dataclasses.FrozenInstanceError):
            signal.ticker = "Y"  # type: ignore[misc]


class TestOutcomes:
    def test_in_favour_flips_for_bearish(self):
        o = Outcomes(n=10, horizon=10, win_rate=0.6, median=0.01, mean=0.02, min=-0.1, max=0.3)
        assert o.in_favour("bullish") == pytest.approx(0.02)
        assert o.in_favour("bearish") == pytest.approx(-0.02)
        assert o.in_favour("neutral") is None
        assert o.in_favour("unknown") is None

    def test_from_api_tolerates_missing_fields(self):
        o = Outcomes.from_api({})
        assert o.n == 0 and o.mean == 0.0


class TestInferDirection:
    def test_known_names(self):
        assert infer_direction("hammer", None, None) == "bullish"
        assert infer_direction("double_top", None, None) == "bearish"
        assert infer_direction("doji", None, None) == "neutral"

    def test_unknown_name_inferred_from_win_rate(self):
        assert infer_direction("new_pattern", 0.58, 0.58) == "bullish"
        assert infer_direction("new_pattern", 0.586, 0.413) == "bearish"

    def test_unknown_name_without_data(self):
        assert infer_direction("new_pattern", None, None) == "unknown"


class TestReport:
    def test_counts_cover_every_verdict(self, synthetic_brief):
        report = build_report([synthetic_brief])
        assert set(report.counts) == {
            "beats_baseline",
            "trails_baseline",
            "no_edge",
            "no_baseline",
            "no_data",
        }
        assert report.counts["beats_baseline"] == 2
        assert report.counts["trails_baseline"] == 1
        assert report.counts["no_edge"] == 1
        assert report.counts["no_baseline"] == 1
        assert report.counts["no_data"] == 1

    def test_no_edge_share_counts_the_unmeasured_as_weak(self, synthetic_brief):
        report = build_report([synthetic_brief])
        # 6 signals, 3 of them actionable.
        assert report.no_edge_share == pytest.approx(3 / 6)

    def test_unmeasured_share_is_reported_separately(self, synthetic_brief):
        # Distinguishes "tested and flat" from "never tested". Both fail to
        # establish an edge, but only one of them is a finding.
        report = build_report([synthetic_brief])
        assert report.unmeasured_share == pytest.approx(2 / 6)

    def test_a_pre_lift_response_is_entirely_unmeasured(self, aapl_brief):
        report = build_report([aapl_brief], within_bars=None)
        assert report.unmeasured_share == 1.0
        assert report.counts["no_edge"] == 0

    def test_the_real_stock_sweep_has_nothing_actionable(self, spy_brief):
        report = build_report([spy_brief], within_bars=None)
        assert report.counts["beats_baseline"] == 0
        assert report.counts["trails_baseline"] == 0
        assert report.no_edge_share == 1.0

    def test_empty_report_has_zero_shares(self):
        assert Report().no_edge_share == 0.0
        assert Report().unmeasured_share == 0.0

    def test_ranked_puts_actionable_signals_first(self, synthetic_brief):
        ranked = build_report([synthetic_brief]).ranked()
        assert [s.verdict.is_actionable for s in ranked] == [True, True, True, False, False, False]

    def test_ranked_orders_by_distance_from_the_baseline(self, synthetic_brief):
        ranked = build_report([synthetic_brief]).ranked()
        # double_top's lift interval clears zero by the widest margin.
        assert ranked[0].pattern == "double_top"
        # The unmeasurable ones sort last, behind the measured-and-flat one.
        assert ranked[3].verdict is Verdict.NO_EDGE
        assert not ranked[-1].verdict.is_measured

    def test_by_verdict(self, synthetic_brief):
        report = build_report([synthetic_brief])
        assert [s.pattern for s in report.by_verdict(Verdict.TRAILS_BASELINE)] == [
            "bearish_engulfing"
        ]

    def test_merges_multiple_briefs(self, aapl_brief, msft_brief):
        report = build_report([aapl_brief, msft_brief], within_bars=None)
        assert {s.ticker for s in report.signals} == {"AAPL", "MSFT"}
        assert len(report.signals) == 39 + 30

    def test_baselines_are_forwarded_to_every_brief(self, aapl_brief, msft_brief, stock_baselines):
        report = build_report([aapl_brief, msft_brief], within_bars=None, baselines=stock_baselines)
        rated = [s for s in report.signals if s.hit_rate is not None]
        assert rated and all(s.lift is not None for s in rated)

    def test_carries_disclaimer_and_errors(self, aapl_brief):
        report = build_report([aapl_brief], errors={"BADTICKER": "HTTP 404"})
        assert "not investment" in report.disclaimer.lower()
        assert report.errors == {"BADTICKER": "HTTP 404"}

    def test_to_dict_round_trips_through_json(self, spy_brief, btc_brief):
        report = build_report([spy_brief, btc_brief], within_bars=10)
        restored = json.loads(json.dumps(report.to_dict()))
        assert restored["timeframe"] == "1d"
        assert restored["within_bars"] == 10
        assert len(restored["signals"]) == len(report.signals)
        assert "no_edge_share" in restored and "unmeasured_share" in restored
