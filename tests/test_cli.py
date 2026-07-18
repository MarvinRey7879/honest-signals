"""CLI tests. The HTTP layer is patched so nothing touches the network."""

from __future__ import annotations

import json

import httpx
import pytest

from honest_signals import cli
from honest_signals.client import PatternfetchClient, PatternfetchError

VERDICTS = {"beats_baseline", "trails_baseline", "no_edge", "no_baseline", "no_data"}


@pytest.fixture
def offline(monkeypatch, aapl_brief, spy_brief, btc_brief):
    """Make every PatternfetchClient serve recorded fixtures.

    AAPL is a pre-lift recording, SPY and BTCUSDT carry baselines -- so the CLI
    is exercised against both API generations.
    """
    briefs = {"AAPL": aapl_brief, "SPY": spy_brief, "BTCUSDT": btc_brief}
    real_init = PatternfetchClient.__init__

    def handler(request: httpx.Request) -> httpx.Response:
        ticker = json.loads(request.content)["ticker"]
        if ticker not in briefs:
            return httpx.Response(404, json={"message": f"unknown symbol {ticker}"})
        return httpx.Response(200, json=briefs[ticker])

    def patched_init(self, *args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(PatternfetchClient, "__init__", patched_init)
    monkeypatch.delenv("PATTERNFETCH_API_KEY", raising=False)
    return briefs


class TestArgParsing:
    def test_requires_a_subcommand(self):
        with pytest.raises(SystemExit):
            cli.build_parser().parse_args([])

    def test_requires_tickers(self):
        with pytest.raises(SystemExit):
            cli.build_parser().parse_args(["check"])

    def test_rejects_an_unknown_timeframe(self):
        with pytest.raises(SystemExit):
            cli.build_parser().parse_args(["check", "AAPL", "-t", "3d"])

    def test_defaults(self):
        args = cli.build_parser().parse_args(["check", "AAPL"])
        assert args.timeframe == "1d"
        assert args.within == 5
        assert args.min_confidence == 0.0
        assert args.json is False

    def test_help_describes_the_baseline_comparison(self):
        text = cli.build_parser().format_help()
        assert "baseline" in text
        assert "50%" in text

    def test_version_flag(self, capsys):
        with pytest.raises(SystemExit) as exc:
            cli.main(["--version"])
        assert exc.value.code == 0
        assert "honest-signals" in capsys.readouterr().out


class TestCheckCommand:
    def test_json_output_is_valid_and_structured(self, offline, capsys):
        assert cli.main(["check", "SPY", "BTCUSDT", "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert set(payload) >= {
            "timeframe",
            "counts",
            "signals",
            "no_edge_share",
            "unmeasured_share",
        }
        assert payload["timeframe"] == "1d"
        assert {s["ticker"] for s in payload["signals"]} <= {"SPY", "BTCUSDT"}

    def test_every_signal_carries_a_verdict(self, offline, capsys):
        cli.main(["check", "SPY", "AAPL", "--json", "--within", "-1"])
        payload = json.loads(capsys.readouterr().out)
        assert all(s["verdict"] in VERDICTS for s in payload["signals"])

    def test_signals_carry_baseline_and_lift(self, offline, capsys):
        cli.main(["check", "SPY", "--json", "--within", "-1"])
        payload = json.loads(capsys.readouterr().out)
        rated = [s for s in payload["signals"] if s["hit_rate"] is not None]
        assert rated
        assert all(s["baseline"] is not None and s["lift_pp"] is not None for s in rated)

    def test_a_pre_lift_response_reports_no_baseline(self, offline, capsys):
        cli.main(["check", "AAPL", "--json", "--within", "-1"])
        payload = json.loads(capsys.readouterr().out)
        rated = [s for s in payload["signals"] if s["hit_rate"] is not None]
        assert rated
        assert all(s["verdict"] == "no_baseline" for s in rated)
        assert payload["unmeasured_share"] == 1.0

    def test_within_minus_one_disables_the_filter(self, offline, capsys):
        cli.main(["check", "AAPL", "--json", "--within", "-1"])
        unlimited = json.loads(capsys.readouterr().out)
        cli.main(["check", "AAPL", "--json", "--within", "2"])
        limited = json.loads(capsys.readouterr().out)
        assert unlimited["within_bars"] is None
        assert limited["within_bars"] == 2
        assert len(limited["signals"]) < len(unlimited["signals"])

    def test_actionable_flag_keeps_only_separated_signals(self, offline, capsys):
        cli.main(["check", "BTCUSDT", "--json", "--within", "-1", "--actionable"])
        payload = json.loads(capsys.readouterr().out)
        assert payload["signals"], "the crypto fixture has two separated buckets"
        assert all(
            s["verdict"] in {"beats_baseline", "trails_baseline"} for s in payload["signals"]
        )

    def test_actionable_flag_empties_a_flat_watchlist(self, offline, capsys):
        # The whole point: on the real daily stock sweep there is nothing to show.
        cli.main(["check", "SPY", "--json", "--within", "-1", "--actionable"])
        payload = json.loads(capsys.readouterr().out)
        assert payload["signals"] == []

    def test_min_confidence_flag(self, offline, capsys):
        cli.main(["check", "SPY", "--json", "--within", "-1", "-c", "0.9"])
        payload = json.loads(capsys.readouterr().out)
        assert all(s["confidence"] >= 0.9 for s in payload["signals"])

    def test_table_output_mentions_the_verdicts(self, offline, capsys):
        assert cli.main(["check", "SPY", "--within", "-1"]) == 0
        out = capsys.readouterr().out
        assert "signals firing" in out or "Verdict" in out

    def test_unknown_ticker_is_reported_not_fatal(self, offline, capsys):
        assert cli.main(["check", "SPY", "NOSUCH", "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert "NOSUCH" in payload["errors"]
        assert payload["signals"]

    def test_disclaimer_present_by_default_and_suppressible(self, offline, capsys):
        cli.main(["check", "SPY", "--within", "-1"])
        with_disclaimer = capsys.readouterr().out
        cli.main(["check", "SPY", "--within", "-1", "--no-disclaimer"])
        without = capsys.readouterr().out
        assert "not investment" in with_disclaimer.lower()
        assert "not investment" not in without.lower()

    def test_limit_caps_rows(self, offline, capsys):
        cli.main(["check", "SPY", "--within", "-1", "-n", "3"])
        assert capsys.readouterr().out


class TestPatternsCommand:
    def test_json_leaderboard(self, offline, capsys):
        assert cli.main(["patterns", "SPY", "BTCUSDT", "--json", "--within", "-1"]) == 0
        rows = json.loads(capsys.readouterr().out)
        assert isinstance(rows, list) and rows
        assert set(rows[0]) >= {
            "pattern",
            "hit_rate",
            "baseline",
            "lift_pp",
            "sample_size",
            "verdict",
            "occurrences",
        }

    def test_sorted_by_lift(self, offline, capsys):
        cli.main(["patterns", "SPY", "--json", "--within", "-1"])
        rows = json.loads(capsys.readouterr().out)
        lifts = [r["lift"] for r in rows if r["lift"] is not None]
        assert lifts == sorted(lifts)

    def test_table_form_runs(self, offline, capsys):
        assert cli.main(["patterns", "SPY", "--within", "-1"]) == 0
        assert capsys.readouterr().out


class TestErrorHandling:
    def test_api_error_returns_exit_code_2(self, monkeypatch, capsys):
        def boom(*args, **kwargs):
            raise PatternfetchError("service unavailable", status_code=503)

        monkeypatch.setattr(cli, "check_watchlist", boom)
        assert cli.main(["check", "AAPL"]) == 2
        assert "service unavailable" in capsys.readouterr().err
