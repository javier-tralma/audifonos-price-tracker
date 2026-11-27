from __future__ import annotations

import httpx
import pytest

from audifonos_tracker.config import HttpConfig
from audifonos_tracker.http_client import DEFAULT_USER_AGENT, ResilientHttpClient
from audifonos_tracker.providers.base import ProviderBlockedError, ProviderError


def test_http_client_sends_standard_user_agent() -> None:
    seen_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update(dict(request.headers))
        return httpx.Response(200, json={"ok": True})

    client = ResilientHttpClient(
        HttpConfig(max_retries=1, backoff_base_seconds=0.0, request_delay_seconds=0.0),
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )

    resp = client.get("https://api.solotodo.com/currencies/")
    assert resp.status_code == 200
    assert seen_headers["user-agent"] == DEFAULT_USER_AGENT
    assert "python" not in seen_headers["user-agent"].lower()
    client.close()


def test_http_client_retries_transient_503_then_succeeds() -> None:
    attempts = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(200, json={"recovered": True})

    client = ResilientHttpClient(
        HttpConfig(max_retries=3, backoff_base_seconds=0.5, request_delay_seconds=0.0),
        transport=httpx.MockTransport(handler),
        sleep_fn=sleeps.append,
    )

    resp = client.get("https://knasta.cl/results")
    assert resp.json() == {"recovered": True}
    assert attempts == 3
    assert len(sleeps) == 2
    assert sleeps[0] >= 0.5
    client.close()


def test_http_client_respects_retry_after_on_429() -> None:
    attempts = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "2"}, text="Too Many Requests")
        return httpx.Response(200, json={"ok": True})

    client = ResilientHttpClient(
        HttpConfig(max_retries=2, backoff_base_seconds=0.1, request_delay_seconds=0.0),
        transport=httpx.MockTransport(handler),
        sleep_fn=sleeps.append,
    )

    resp = client.get("https://api.solotodo.com/stores/")
    assert resp.status_code == 200
    assert sleeps == [2.0]
    client.close()


def test_http_client_fails_fast_on_cloudflare_403_error_1010() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            403,
            headers={"server": "cloudflare", "cf-ray": "abc123"},
            text="Error 1010: The site owner has blocked access based on your browser's signature",
        )

    client = ResilientHttpClient(
        HttpConfig(max_retries=3, backoff_base_seconds=0.1, request_delay_seconds=0.0),
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )

    with pytest.raises(ProviderBlockedError, match="403"):
        client.get("https://api.solotodo.com/categories/50/browse/")

    assert attempts == 1
    client.close()


def test_http_client_retries_timeout_then_raises_provider_error() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("timed out")

    client = ResilientHttpClient(
        HttpConfig(max_retries=2, backoff_base_seconds=0.0, request_delay_seconds=0.0),
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )

    with pytest.raises(ProviderError, match="timed out"):
        client.get("https://api.solotodo.com/categories/50/browse/")

    assert attempts == 3
    client.close()


def test_http_client_does_not_follow_redirects() -> None:
    seen_hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(request.url.host)
        return httpx.Response(
            302,
            headers={"Location": "http://169.254.169.254/latest/meta-data/"},
        )

    with ResilientHttpClient(
        HttpConfig(max_retries=0, request_delay_seconds=0.0),
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client:
        resp = client.get("https://api.solotodo.com/currencies/")

    assert resp.status_code == 302
    assert seen_hosts == ["api.solotodo.com"]
