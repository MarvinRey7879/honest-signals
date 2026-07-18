"""Rendering tests. render_* must be pure; print_* must not crash."""

from __future__ import annotations

from honest_signals.analyze import pattern_leaderboard
from honest_signals.models import Report, build_report
from honest_signals.render import (
    print_leaderboard,
    print_report,
    render_leaderboard,
    render_report,
    summary_line,
)


class TestRenderReport:
    def test_is_pure_and_prints_nothing(self, spy_brief, capsys):
        text = render_report(build_report([spy_brief], within_bars=None))
        assert capsys.readouterr().out == ""
        assert text

    def test_contains_headers_and_data(self, spy_brief):
        text = render_report(build_report([spy_brief], within_bars=None))
        for header in ("Ticker", "Pattern", "Hit rate", "Baseline", "Lift", "Verdict"):
            assert header in text
        assert "SPY" in text
        assert "head_and_shoulders" in text

    def test_shows_the_baseline_next_to_the_hit_rate(self, spy_brief):
        text = render_report(build_report([spy_brief], within_bars=None))
        line = next(ln for ln in text.splitlines() if "head_and_shoulders" in ln)
        # 42.0% hit rate, 42.0% baseline, +0.0pp lift -- readable without a legend.
        assert "42.0%" in line
        assert "+0.0pp" in line
        assert "NO EDGE" in line

    def test_no_verdict_mentions_a_coin_flip(self, spy_brief, aapl_brief):
        text = render_report(build_report([spy_brief, aapl_brief], within_bars=None))
        lowered = text.lower()
        assert "coin flip" not in lowered
        assert "inverse" not in lowered

    def test_wald_only_intervals_are_starred_and_footnoted(self, synthetic_brief):
        text = render_report(build_report([synthetic_brief], within_bars=None))
        line = next(ln for ln in text.splitlines() if "double_top" in ln)
        assert "pp*" in line
        assert "Wald" in text and "clustered" in text

    def test_clustered_intervals_are_not_starred(self, spy_brief):
        text = render_report(build_report([spy_brief], within_bars=None))
        line = next(ln for ln in text.splitlines() if "head_and_shoulders" in ln)
        assert "pp*" not in line

    def test_missing_baseline_is_explained_not_silently_dropped(self, aapl_brief):
        text = render_report(build_report([aapl_brief], within_bars=None))
        assert "NO BASELINE" in text
        assert "could not be measured" in text
        assert "50% reference" in text

    def test_shows_the_timeframe_and_window(self, spy_brief):
        text = render_report(build_report([spy_brief], timeframe="4h", within_bars=3))
        assert "timeframe 4h" in text
        assert "within 3 bars" in text

    def test_limit_truncates_rows(self, spy_brief):
        report = build_report([spy_brief], within_bars=None)
        short = render_report(report, limit=2)
        full = render_report(report)
        assert len(short.splitlines()) < len(full.splitlines())

    def test_disclaimer_toggle(self, spy_brief):
        report = build_report([spy_brief], within_bars=None)
        assert "not investment" in render_report(report, show_disclaimer=True).lower()
        assert "not investment" not in render_report(report, show_disclaimer=False).lower()

    def test_errors_are_listed(self, spy_brief):
        report = build_report([spy_brief], errors={"NOPE": "HTTP 404"})
        text = render_report(report)
        assert "Errors:" in text and "NOPE" in text and "HTTP 404" in text

    def test_empty_report(self):
        text = render_report(Report())
        assert "No patterns detected" in text

    def test_columns_stay_aligned(self, spy_brief):
        text = render_report(build_report([spy_brief], within_bars=None), show_disclaimer=False)
        table = [ln for ln in text.splitlines() if "  " in ln and ln.strip()]
        widths = {len(ln.rstrip()) for ln in table[1:3]}
        assert len(widths) <= 2


class TestSummaryLine:
    def test_counts_add_up(self, spy_brief, btc_brief):
        report = build_report([spy_brief, btc_brief], within_bars=None)
        line = summary_line(report)
        assert f"{len(report.signals)} signals firing" in line
        assert "beat their baseline" in line
        assert "trail it" in line

    def test_separates_flat_from_unmeasured(self, aapl_brief):
        line = summary_line(build_report([aapl_brief], within_bars=None))
        assert "0 show no edge over it" in line
        assert "could not be measured" in line

    def test_the_real_stock_sweep_reports_zero_winners(self, spy_brief):
        line = summary_line(build_report([spy_brief], within_bars=None))
        assert "0 beat their baseline" in line
        assert "0 trail it" in line

    def test_empty(self):
        assert "No patterns" in summary_line(Report())


class TestRenderLeaderboard:
    def test_is_pure(self, spy_brief, capsys):
        rows = pattern_leaderboard(build_report([spy_brief], within_bars=None))
        text = render_leaderboard(rows)
        assert capsys.readouterr().out == ""
        assert "Pattern track record" in text

    def test_lists_every_pattern_with_its_baseline(self, spy_brief):
        report = build_report([spy_brief], within_bars=None)
        text = render_leaderboard(pattern_leaderboard(report))
        for pattern in {s.pattern for s in report.signals}:
            assert pattern in text
        assert "Baseline" in text and "Lift" in text

    def test_footnote_appears_when_a_baseline_is_missing(self, aapl_brief):
        rows = pattern_leaderboard(build_report([aapl_brief], within_bars=None))
        assert "NO BASELINE" in render_leaderboard(rows)

    def test_empty(self):
        assert "No patterns detected" in render_leaderboard([])


class TestPrintFunctions:
    def test_print_report_writes_output(self, spy_brief, capsys):
        print_report(build_report([spy_brief], within_bars=None))
        assert capsys.readouterr().out.strip()

    def test_print_report_shows_footnotes(self, aapl_brief, capsys):
        print_report(build_report([aapl_brief], within_bars=None))
        assert "NO BASELINE" in capsys.readouterr().out

    def test_print_report_handles_errors_and_empty(self, capsys):
        print_report(Report(errors={"X": "boom"}))
        assert "boom" in capsys.readouterr().out

    def test_print_leaderboard_writes_output(self, spy_brief, capsys):
        rows = pattern_leaderboard(build_report([spy_brief], within_bars=None))
        print_leaderboard(rows)
        assert capsys.readouterr().out.strip()

    def test_print_leaderboard_empty(self, capsys):
        print_leaderboard([])
        assert "No patterns detected" in capsys.readouterr().out
