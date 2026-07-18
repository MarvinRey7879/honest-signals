"""Shared fixtures. Every test runs offline against recorded API responses."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from honest_signals.stats import Baseline

FIXTURES = Path(__file__).parent / "fixtures"

#: Pattern-free daily rates measured over the US stock corpus, horizon 10, as of
#: 2026-07-18. Copied from the patternfetch evidence table rather than invented:
#: an arbitrary 10-day window closed higher 57.84% of the time and lower 42.00%.
#: This is why 50% is the wrong reference point for anything in this package.
STOCK_1D = Baseline(tf="1d", horizon=10, n=46038, up=0.578413, down=0.419979, flat=0.001607)

#: The same for major crypto pairs, where there is barely any drift to correct for.
CRYPTO_1D = Baseline(tf="1d", horizon=10, n=2839, up=0.493484, down=0.506164, flat=0.000352)


def load_fixture(name: str) -> dict[str, Any]:
    with (FIXTURES / name).open(encoding="utf-8") as fh:
        data: dict[str, Any] = json.load(fh)
    return data


@pytest.fixture
def aapl_brief() -> dict[str, Any]:
    """A real /v1/demo response for AAPL 1d, recorded before lift shipped.

    Carries ``evidence`` blocks with no ``lift`` -- the shape a client still has
    to cope with while the deployed API lags the code.
    """
    return load_fixture("demo_aapl.json")


@pytest.fixture
def msft_brief() -> dict[str, Any]:
    """A real /v1/demo response for MSFT 1d, also pre-lift."""
    return load_fixture("demo_msft.json")


@pytest.fixture
def spy_brief() -> dict[str, Any]:
    """SPY 1d with lift blocks taken verbatim from the 2026-07-18 stock table.

    Every bucket in it reads indistinguishable-from-baseline, including the
    head_and_shoulders bucket that hits 42.0% against a 42.0% baseline.
    """
    return load_fixture("demo_spy_lift.json")


@pytest.fixture
def btc_brief() -> dict[str, Any]:
    """BTCUSDT 1d with lift blocks from the 2026-07-18 crypto table.

    Contains the only two daily buckets in the whole sweep whose lift interval
    excludes zero -- one above baseline, one below.
    """
    return load_fixture("demo_btc_lift.json")


@pytest.fixture
def stock_baselines() -> dict[str, Baseline]:
    return {"1d": STOCK_1D}


@pytest.fixture
def crypto_baselines() -> dict[str, Baseline]:
    return {"1d": CRYPTO_1D}


@pytest.fixture
def synthetic_brief() -> dict[str, Any]:
    """A hand-built brief covering the cases the real ones do not.

    One pattern per verdict, plus a stale one for recency filtering and one
    whose lift interval is Wald-only. Baselines are the real 2026-07-18 daily
    stock figures; the hit rates are chosen to land on a known verdict.
    """
    return {
        "header": {"sym": "TEST", "tf": "1d", "src": "yahoo", "n": 100},
        "codec": {"rows": "1,2,0.5,1.5,100", "sax": "abc", "precision": 2},
        "analysis": {
            "patterns": [
                # bars_ago = 100 - 0 - 1 = 99 -> ancient, and evidence with no
                # lift block at all: the pre-baseline API shape.
                {
                    "name": "hammer",
                    "confidence": 0.9,
                    "at": 0,
                    "span": 1,
                    "evidence": {
                        "scope": "US stocks & ETFs",
                        "tf": "1d",
                        "horizon": 10,
                        "n": 5000,
                        "hitRate": 0.52,
                        "ci95": 0.014,
                        "dist": {
                            "n": 5000,
                            "horizon": 10,
                            "winRate": 0.52,
                            "median": 0.004,
                            "mean": 0.005,
                            "min": -0.3,
                            "max": 0.4,
                        },
                    },
                },
                # bars_ago = 0 -> latest bar, no evidence at all -> NO_DATA
                {"name": "doji", "confidence": 0.4, "at": 98, "span": 2},
                # bars_ago = 1 -> 60% on n=30. Above baseline nominally, but the
                # interval on the difference swamps it -> NO_EDGE.
                {
                    "name": "double_bottom",
                    "confidence": 0.8,
                    "at": 97,
                    "span": 2,
                    "evidence": {
                        "scope": "US stocks & ETFs",
                        "tf": "1d",
                        "horizon": 10,
                        "n": 30,
                        "hitRate": 0.60,
                        "ci95": 0.175,
                        "dist": {
                            "n": 30,
                            "horizon": 10,
                            "winRate": 0.60,
                            "median": 0.01,
                            "mean": 0.012,
                            "min": -0.2,
                            "max": 0.3,
                        },
                        "lift": {
                            "baseline": 0.578413,
                            "baselineN": 46038,
                            "lift": 0.021587,
                            "ci95": 0.175363,
                            "ci95Clustered": 0.19,
                            "informative": False,
                            "reading": "indistinguishable-from-baseline",
                        },
                    },
                },
                # bars_ago = 2 -> clears its baseline by 7.2pp on 12,000 -> BEATS
                {
                    "name": "bullish_engulfing",
                    "confidence": 1.0,
                    "at": 96,
                    "span": 2,
                    "evidence": {
                        "scope": "US stocks & ETFs",
                        "tf": "1d",
                        "horizon": 10,
                        "n": 12000,
                        "hitRate": 0.65,
                        "ci95": 0.009,
                        "dist": {
                            "n": 12000,
                            "horizon": 10,
                            "winRate": 0.65,
                            "median": 0.007,
                            "mean": 0.008,
                            "min": -0.4,
                            "max": 0.5,
                        },
                        "lift": {
                            "baseline": 0.578413,
                            "baselineN": 46038,
                            "lift": 0.071587,
                            "ci95": 0.009653,
                            "ci95Clustered": 0.025,
                            "informative": True,
                            "reading": "above-baseline",
                        },
                    },
                },
                # bars_ago = 3 -> 7.0pp BELOW its baseline -> TRAILS
                {
                    "name": "bearish_engulfing",
                    "confidence": 1.0,
                    "at": 95,
                    "span": 2,
                    "evidence": {
                        "scope": "US stocks & ETFs",
                        "tf": "1d",
                        "horizon": 10,
                        "n": 12799,
                        "hitRate": 0.35,
                        "ci95": 0.008,
                        "dist": {
                            "n": 12799,
                            "horizon": 10,
                            "winRate": 0.649,
                            "median": 0.008,
                            "mean": 0.009,
                            "min": -0.442,
                            "max": 0.578,
                        },
                        "lift": {
                            "baseline": 0.419979,
                            "baselineN": 46038,
                            "lift": -0.069979,
                            "ci95": 0.009413,
                            "ci95Clustered": 0.026,
                            "informative": True,
                            "reading": "below-baseline",
                        },
                    },
                },
                # bars_ago = 4 -> lift block with no ci95Clustered: the verdict
                # rests on the Wald interval and is therefore optimistic.
                {
                    "name": "double_top",
                    "confidence": 0.95,
                    "at": 93,
                    "span": 3,
                    "evidence": {
                        "scope": "US stocks & ETFs",
                        "tf": "1d",
                        "horizon": 10,
                        "n": 9000,
                        "hitRate": 0.55,
                        "ci95": 0.010,
                        "dist": {
                            "n": 9000,
                            "horizon": 10,
                            "winRate": 0.45,
                            "median": -0.005,
                            "mean": -0.006,
                            "min": -0.44,
                            "max": 0.44,
                        },
                        "lift": {
                            "baseline": 0.419979,
                            "baselineN": 46038,
                            "lift": 0.130021,
                            "ci95": 0.011223,
                            "informative": True,
                            "reading": "above-baseline",
                        },
                    },
                },
            ],
            "levels": {"support": [], "resistance": []},
            "regime": {"trend": "up", "strength": 0.8, "volPct": 2.0},
            "indicators": {
                "rsi": {"v": 55.0, "state": "neutral"},
                "ema": {"v": 100.0, "state": "above_20_50"},
            },
            "nl": "TEST: uptrend.",
        },
        "disclaimer": "Informational only. Not investment advice.",
        "methodologyUrl": "https://patternfetch.com/methodology",
    }


@pytest.fixture
def empty_baseline_brief() -> dict[str, Any]:
    """Evidence whose sample is empty on one side.

    A baseline exists, but there is nothing to compare against it, so no lift can
    be computed. The correct answer is "unmeasured", not "no edge".
    """
    return {
        "header": {"sym": "THIN", "tf": "1d", "src": "yahoo", "n": 10},
        "analysis": {
            "patterns": [
                {
                    "name": "hammer",
                    "confidence": 0.9,
                    "at": 8,
                    "span": 1,
                    "evidence": {
                        "scope": "US stocks & ETFs",
                        "tf": "1d",
                        "horizon": 10,
                        "n": 0,
                        "hitRate": 0.0,
                        "ci95": 0.0,
                    },
                }
            ]
        },
        "disclaimer": "Informational only. Not investment advice.",
    }
