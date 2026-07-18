"""Tests for the high-level watchlist API and the pattern leaderboard."""

from __future__ import annotations

import json

import httpx
import pytest

from honest_signals import check_watchlist, pattern_leaderboard
from honest_signals.client import PatternfetchClient
from honest_signals.models import build_report
from honest_signals.stats import Verdict


def client_for(briefs_by_ticker, default=None):
    """MockTransport client that serves a brief per ticker."""

    def handler(request: httpx.Request) -> httpx.Response:
        ticker = json.loads(request.content)["ticker"]
        brief = briefs_by_ticker.get(ticker, default)
        if brief is None:
            return httpx.Response(404, json={"message": f"unknown symbol {ticker}"})
        return httpx.Response(200, json=brief)

    return PatternfetchClient(transport=httpx.MockTransport(handler), api_key=None)


class TestCheckWatchlist:
    def test_fetches_each_ticker_and_labels_signals(self, spy_brief, btc_brief):
        client = client_for({"SPY": spy_brief, "BTCUSDT": btc_brief})
        report = check_watchlist(["SPY", "BTCUSDT"], client=client, within_bars=None)
        assert {s.ticker for s in report.signals} == {"SPY", "BTCUSDT"}
        assert report.errors == {}

    def test_defaults_to_recent_patterns_only(self, aapl_brief):
        client = client_for({"AAPL": aapl_brief})
        report = check_watchlist(["AAPL"], client=client)
        assert report.within_bars == 5
        assert all(s.bars_ago <= 5 for s in report.signals)
        assert len(report.signals) < len(aapl_brief["analysis"]["patterns"])

    def test_within_none_keeps_everything(self, aapl_brief):
        client = client_for({"AAPL": aapl_brief})
        report = check_watchlist(["AAPL"], client=client, within_bars=None)
        assert len(report.signals) == len(aapl_brief["analysis"]["patterns"])

    def test_bad_ticker_lands_in_errors_not_an_exception(self, aapl_brief):
        client = client_for({"AAPL": aapl_brief})
        report = check_watchlist(["AAPL", "NOPE"], client=client, within_bars=None)
        assert list(report.errors) == ["NOPE"]
        assert report.signals, "the good ticker should still produce signals"

    def test_timeframe_is_forwarded(self, aapl_brief):
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(json.loads(request.content)["timeframe"])
            return httpx.Response(200, json=aapl_brief)

        client = PatternfetchClient(transport=httpx.MockTransport(handler))
        check_watchlist(["AAPL"], timeframe="4h", client=client)
        assert seen == ["4h"]

    def test_min_confidence_is_applied(self, synthetic_brief):
        client = client_for({"TEST": synthetic_brief})
        report = check_watchlist(["TEST"], client=client, within_bars=None, min_confidence=0.99)
        assert {s.pattern for s in report.signals} == {"bullish_engulfing", "bearish_engulfing"}

    def test_the_measured_stock_sweep_finds_nothing(self, spy_brief):
        client = client_for({"SPY": spy_brief})
        report = check_watchlist(["SPY"], client=client, within_bars=None)
        assert report.by_verdict(Verdict.BEATS_BASELINE) == []
        assert report.by_verdict(Verdict.TRAILS_BASELINE) == []
        assert report.no_edge_share == 1.0

    def test_a_pre_lift_response_is_flagged_not_guessed_at(self, aapl_brief):
        client = client_for({"AAPL": aapl_brief})
        report = check_watchlist(["AAPL"], client=client, within_bars=None)
        assert report.unmeasured_share == 1.0
        assert not any(s.verdict.is_actionable for s in report.signals)

    def test_baselines_are_forwarded(self, aapl_brief, stock_baselines):
        client = client_for({"AAPL": aapl_brief})
        report = check_watchlist(
            ["AAPL"], client=client, within_bars=None, baselines=stock_baselines
        )
        rated = [s for s in report.signals if s.hit_rate is not None]
        assert rated and all(s.lift is not None for s in rated)


class TestPatternLeaderboard:
    def test_one_row_per_pattern(self, spy_brief):
        report = build_report([spy_brief], within_bars=None)
        rows = pattern_leaderboard(report)
        assert len(rows) == len({s.pattern for s in report.signals})

    def test_sorted_by_lift_with_unmeasured_last(self, spy_brief):
        rows = pattern_leaderboard(build_report([spy_brief], within_bars=None))
        lifts = [r.lift.lift for r in rows if r.lift is not None]
        assert lifts == sorted(lifts)
        assert rows[-1].lift is None  # doji has no backtest
        assert rows[-1].verdict is Verdict.NO_DATA

    def test_counts_current_occurrences(self, aapl_brief):
        report = build_report([aapl_brief], within_bars=None)
        rows = {r.pattern: r for r in pattern_leaderboard(report)}
        expected = sum(1 for s in report.signals if s.pattern == "bearish_engulfing")
        assert rows["bearish_engulfing"].occurrences == expected

    def test_uses_the_largest_sample_for_the_record(self, synthetic_brief):
        rows = {r.pattern: r for r in pattern_leaderboard(build_report([synthetic_brief]))}
        assert rows["bearish_engulfing"].sample_size == 12799
        assert rows["bearish_engulfing"].verdict is Verdict.TRAILS_BASELINE

    def test_row_exposes_baseline_lift_and_dict(self, spy_brief):
        rows = {r.pattern: r for r in pattern_leaderboard(build_report([spy_brief]))}
        row = rows["head_and_shoulders"]
        assert row.baseline == pytest.approx(0.419979)
        assert row.lift_pp == pytest.approx(0.0, abs=0.01)
        assert row.interval is not None
        d = row.to_dict()
        assert d["verdict"] == "no_edge" and d["pattern"] == "head_and_shoulders"
        assert d["reading"] == "indistinguishable-from-baseline"
        assert json.dumps(d)

    def test_repr_is_informative(self, spy_brief):
        rows = {r.pattern: r for r in pattern_leaderboard(build_report([spy_brief]))}
        text = repr(rows["head_and_shoulders"])
        assert "head_and_shoulders" in text
        assert "no_edge" in text

    def test_repr_says_so_when_there_is_no_baseline(self, aapl_brief):
        rows = {r.pattern: r for r in pattern_leaderboard(build_report([aapl_brief]))}
        assert "no baseline" in repr(rows["bearish_engulfing"])

    def test_unrated_pattern_has_no_interval(self, spy_brief):
        rows = {r.pattern: r for r in pattern_leaderboard(build_report([spy_brief]))}
        assert rows["doji"].interval is None
        assert rows["doji"].verdict is Verdict.NO_DATA
        assert rows["doji"].to_dict()["baseline"] is None

    def test_empty_report(self):
        assert pattern_leaderboard(build_report([])) == []


class TestClientLifecycle:
    def test_supplied_client_is_not_closed(self, aapl_brief):
        client = client_for({"AAPL": aapl_brief})
        check_watchlist(["AAPL"], client=client)
        assert not client._client.is_closed
        client.close()

    def test_created_client_is_closed(self, aapl_brief, monkeypatch):
        created = {}

        real_init = PatternfetchClient.__init__

        def spy_init(self, *args, **kwargs):
            real_init(self, *args, **kwargs)
            self._transport_override = httpx.MockTransport(
                lambda r: httpx.Response(200, json=aapl_brief)
            )
            self._client = httpx.Client(transport=self._transport_override, base_url=self.base_url)
            created["client"] = self

        monkeypatch.setattr(PatternfetchClient, "__init__", spy_init)
        check_watchlist(["AAPL"])
        assert created["client"]._client.is_closed


@pytest.mark.parametrize("within", [0, 1, 5, 20, None])
def test_within_bars_is_monotonic(aapl_brief, within):
    client = client_for({"AAPL": aapl_brief})
    report = check_watchlist(["AAPL"], client=client, within_bars=within)
    if within is not None:
        assert all(s.bars_ago <= within for s in report.signals)
