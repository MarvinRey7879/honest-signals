"""Client tests. All HTTP is mocked with httpx.MockTransport -- no network."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from honest_signals.client import PatternfetchClient, PatternfetchError, RateLimited


def make_client(handler, **kwargs: Any) -> PatternfetchClient:
    return PatternfetchClient(transport=httpx.MockTransport(handler), **kwargs)


def recorder(response_json: dict[str, Any], status: int = 200):
    """Return (handler, calls) where calls records every outgoing request."""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json=response_json)

    return handler, calls


class TestRouting:
    def test_without_key_uses_the_keyless_demo_endpoint(self, aapl_brief):
        handler, calls = recorder(aapl_brief)
        client = make_client(handler, api_key=None)
        client.brief("AAPL", "1d")
        assert calls[0].url.path == "/v1/demo"
        assert "authorization" not in calls[0].headers
        assert not client.has_key

    def test_with_key_uses_the_paid_endpoint_and_sends_bearer(self, aapl_brief):
        handler, calls = recorder(aapl_brief)
        client = make_client(handler, api_key="pf_test123")
        client.brief("AAPL", "1d")
        assert calls[0].url.path == "/v1/brief"
        assert calls[0].headers["authorization"] == "Bearer pf_test123"
        assert client.has_key

    def test_reads_key_from_environment(self, aapl_brief, monkeypatch):
        monkeypatch.setenv("PATTERNFETCH_API_KEY", "pf_from_env")
        handler, calls = recorder(aapl_brief)
        make_client(handler).brief("AAPL")
        assert calls[0].headers["authorization"] == "Bearer pf_from_env"

    def test_explicit_key_beats_environment(self, aapl_brief, monkeypatch):
        monkeypatch.setenv("PATTERNFETCH_API_KEY", "pf_from_env")
        handler, calls = recorder(aapl_brief)
        make_client(handler, api_key="pf_explicit").brief("AAPL")
        assert calls[0].headers["authorization"] == "Bearer pf_explicit"

    def test_no_key_anywhere_stays_keyless(self, aapl_brief, monkeypatch):
        monkeypatch.delenv("PATTERNFETCH_API_KEY", raising=False)
        handler, calls = recorder(aapl_brief)
        make_client(handler).brief("AAPL")
        assert calls[0].url.path == "/v1/demo"

    def test_sends_a_versioned_user_agent(self, aapl_brief):
        handler, calls = recorder(aapl_brief)
        make_client(handler).brief("AAPL")
        assert calls[0].headers["user-agent"].startswith("honest-signals/")

    def test_limit_only_sent_on_the_keyed_endpoint(self, aapl_brief):
        handler, calls = recorder(aapl_brief)
        make_client(handler, api_key="pf_x").brief("AAPL", "1d", limit=50)
        make_client(handler, api_key=None).brief("AAPL", "1d", limit=50)
        assert b'"limit"' in calls[0].content
        assert b'"limit"' not in calls[1].content


class TestPayload:
    def test_brief_payload(self, aapl_brief):
        handler, calls = recorder(aapl_brief)
        make_client(handler).brief("BTCUSDT", "4h")
        import json

        assert json.loads(calls[0].content) == {"ticker": "BTCUSDT", "timeframe": "4h"}

    def test_returns_the_decoded_body(self, aapl_brief):
        handler, _ = recorder(aapl_brief)
        assert make_client(handler).brief("AAPL")["header"]["sym"] == "AAPL"


class TestErrors:
    def test_429_raises_rate_limited_with_guidance(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, json={"error": "RATE_LIMIT"}, headers={"retry-after": "30"})

        with pytest.raises(RateLimited) as exc:
            make_client(handler).brief("AAPL")
        assert exc.value.retry_after == 30.0
        assert "PATTERNFETCH_API_KEY" in str(exc.value)

    def test_401_surfaces_the_api_message(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                401, json={"error": "UNAUTHORIZED", "message": "missing bearer api key"}
            )

        with pytest.raises(PatternfetchError) as exc:
            make_client(handler).brief("AAPL")
        assert exc.value.status_code == 401
        assert "missing bearer api key" in str(exc.value)

    def test_non_json_error_body_is_still_reported(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="upstream exploded")

        with pytest.raises(PatternfetchError, match="upstream exploded"):
            make_client(handler).brief("AAPL")

    def test_non_json_success_body_raises(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="<html>not json</html>")

        with pytest.raises(PatternfetchError, match="non-JSON"):
            make_client(handler).brief("AAPL")

    def test_transport_failure_is_wrapped(self):
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("dns failure")

        with pytest.raises(PatternfetchError, match="dns failure"):
            make_client(handler).brief("AAPL")

    def test_rate_limited_is_a_patternfetch_error(self):
        assert issubclass(RateLimited, PatternfetchError)


class TestBriefs:
    def test_collects_failures_instead_of_raising(self, aapl_brief):
        def handler(request: httpx.Request) -> httpx.Response:
            import json

            ticker = json.loads(request.content)["ticker"]
            if ticker == "BADTICKER":
                return httpx.Response(404, json={"message": "unknown symbol"})
            return httpx.Response(200, json=aapl_brief)

        briefs, errors = make_client(handler).briefs(["AAPL", "BADTICKER", "MSFT"], "1d")
        assert len(briefs) == 2
        assert list(errors) == ["BADTICKER"]
        assert "unknown symbol" in errors["BADTICKER"]

    def test_empty_watchlist(self, aapl_brief):
        handler, calls = recorder(aapl_brief)
        briefs, errors = make_client(handler).briefs([], "1d")
        assert briefs == [] and errors == {} and calls == []


class TestScan:
    def test_requires_a_key_and_makes_no_request(self, aapl_brief):
        handler, calls = recorder(aapl_brief)
        with pytest.raises(PatternfetchError, match="requires an API key"):
            make_client(handler, api_key=None).scan()
        assert calls == []

    def test_builds_the_filter_payload(self):
        handler, calls = recorder({"results": [], "count": 0})
        make_client(handler, api_key="pf_x").scan(
            pattern="hammer",
            asset_class="stock",
            regime="up",
            timeframe="1d",
            min_base_rate=0.55,
            limit=10,
        )
        import json

        assert json.loads(calls[0].content) == {
            "limit": 10,
            "pattern": "hammer",
            "assetClass": "stock",
            "regime": "up",
            "tf": "1d",
            "minBaseRate": 0.55,
        }
        assert calls[0].url.path == "/v1/scan"

    def test_omits_unset_filters(self):
        handler, calls = recorder({"results": []})
        make_client(handler, api_key="pf_x").scan()
        import json

        assert json.loads(calls[0].content) == {"limit": 50}


class TestLifecycle:
    def test_context_manager_closes(self, aapl_brief):
        handler, _ = recorder(aapl_brief)
        with make_client(handler) as client:
            client.brief("AAPL")
        assert client._client.is_closed

    def test_base_url_override(self, aapl_brief):
        handler, calls = recorder(aapl_brief)
        make_client(handler, base_url="https://example.test/").brief("AAPL")
        assert calls[0].url.host == "example.test"
