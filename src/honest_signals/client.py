"""Thin HTTP client for the patternfetch API.

Works with no credentials at all: without an API key every request goes to the
keyless ``/v1/demo`` endpoint, which returns the same brief shape as ``/v1/brief``
including the backtested evidence this package cares about. Supply a key and the
client switches to the paid endpoints, which lift the rate limit and unlock the
screener.

API reference: https://patternfetch.com/llms-full.txt
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Any

import httpx

__all__ = ["PatternfetchClient", "PatternfetchError", "RateLimited", "DEFAULT_BASE_URL"]

DEFAULT_BASE_URL = "https://patternfetch.com"
DEFAULT_TIMEOUT = 30.0
USER_AGENT = "honest-signals/0.2.0 (+https://github.com/MarvinRey7879/honest-signals)"


class PatternfetchError(RuntimeError):
    """An API request failed."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class RateLimited(PatternfetchError):
    """The keyless demo tier rejected the request for rate reasons (HTTP 429)."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message, status_code=429)
        self.retry_after = retry_after


class PatternfetchClient:
    """Client for the endpoints this package uses.

    Args:
        api_key: A ``pf_...`` key. Falls back to ``PATTERNFETCH_API_KEY``. When
            absent the client stays on the keyless demo endpoint.
        base_url: Override for testing or self-hosting.
        timeout: Per-request timeout in seconds.
        extra_headers: Additional headers to send on every request, for users
            behind a corporate proxy or API gateway.
        transport: Optional httpx transport, used by the test suite.

    Example:
        >>> with PatternfetchClient() as pf:  # doctest: +SKIP
        ...     brief = pf.brief("AAPL", "1d")
        ...     brief["header"]["sym"]
        'AAPL'
    """

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT,
        extra_headers: dict[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("PATTERNFETCH_API_KEY")
        self.base_url = base_url.rstrip("/")
        headers = {"content-type": "application/json", "user-agent": USER_AGENT}
        if self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        if extra_headers:
            headers.update(extra_headers)
        self._client = httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=timeout,
            transport=transport,
        )

    @property
    def has_key(self) -> bool:
        """True when an API key is configured."""
        return bool(self.api_key)

    def __enter__(self) -> PatternfetchClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            resp = self._client.post(path, json=payload)
        except httpx.RequestError as exc:
            raise PatternfetchError(f"request to {path} failed: {exc}") from exc

        if resp.status_code == 429:
            retry_after = resp.headers.get("retry-after")
            raise RateLimited(
                "patternfetch rate limit reached. The keyless demo tier is throttled; "
                "set PATTERNFETCH_API_KEY for a higher limit "
                "(free key: POST https://patternfetch.com/v1/keys).",
                retry_after=float(retry_after) if retry_after else None,
            )
        if resp.status_code >= 400:
            detail = resp.text[:300]
            try:
                body = resp.json()
                detail = body.get("message") or body.get("error") or detail
            except ValueError:
                pass
            raise PatternfetchError(
                f"patternfetch returned HTTP {resp.status_code} for {path}: {detail}",
                status_code=resp.status_code,
            )
        try:
            data: dict[str, Any] = resp.json()
        except ValueError as exc:
            raise PatternfetchError(f"{path} returned a non-JSON body") from exc
        return data

    def brief(self, ticker: str, timeframe: str = "1d", limit: int | None = None) -> dict[str, Any]:
        """Fetch a market-state brief for one symbol.

        Routes to ``/v1/brief`` when a key is configured and to the keyless
        ``/v1/demo`` otherwise. Both return the same shape.

        Args:
            ticker: e.g. ``"AAPL"``, ``"SPY"``, ``"BTCUSDT"``.
            timeframe: One of 1m, 5m, 15m, 30m, 1h, 4h, 1d, 1w.
            limit: Optional candle count; ignored on the demo endpoint.

        Raises:
            RateLimited: The demo tier throttled the request.
            PatternfetchError: Any other API or transport failure.
        """
        payload: dict[str, Any] = {"ticker": ticker, "timeframe": timeframe}
        if self.has_key:
            if limit is not None:
                payload["limit"] = limit
            return self._post("/v1/brief", payload)
        return self._post("/v1/demo", payload)

    def briefs(
        self, tickers: Sequence[str], timeframe: str = "1d"
    ) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """Fetch briefs for several symbols, collecting failures instead of raising.

        Returns:
            ``(briefs, errors)`` where ``errors`` maps ticker to message. A
            symbol that fails does not stop the rest of the watchlist.
        """
        results: list[dict[str, Any]] = []
        errors: dict[str, str] = {}
        for ticker in tickers:
            try:
                results.append(self.brief(ticker, timeframe))
            except PatternfetchError as exc:
                errors[ticker] = str(exc)
        return results, errors

    def scan(
        self,
        pattern: str | None = None,
        asset_class: str | None = None,
        regime: str | None = None,
        timeframe: str | None = None,
        min_base_rate: float | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Run the cross-market screener (``/v1/scan``). Requires an API key.

        Raises:
            PatternfetchError: When no key is configured, before any request.
        """
        if not self.has_key:
            raise PatternfetchError(
                "/v1/scan requires an API key. Set PATTERNFETCH_API_KEY "
                '(free key: POST https://patternfetch.com/v1/keys with {"email": ...}).'
            )
        payload: dict[str, Any] = {"limit": limit}
        if pattern:
            payload["pattern"] = pattern
        if asset_class:
            payload["assetClass"] = asset_class
        if regime:
            payload["regime"] = regime
        if timeframe:
            payload["tf"] = timeframe
        if min_base_rate is not None:
            payload["minBaseRate"] = min_base_rate
        return self._post("/v1/scan", payload)
