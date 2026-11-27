from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import httpx

from audifonos_tracker.config import HttpConfig
from audifonos_tracker.providers.base import ProviderBlockedError, ProviderError

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
CLOUDFLARE_MARKERS = ("error 1010", "cf-ray", "cloudflare", "just a moment", "attention required")


class ResilientHttpClient:
    """Thin httpx wrapper with browser User-Agent, retries, backoff, and per-host pacing."""

    def __init__(
        self,
        config: HttpConfig,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self._config = config
        self._sleep = sleep_fn
        self._last_request_by_host: dict[str, float] = {}
        timeout = httpx.Timeout(
            connect=config.connect_timeout_seconds,
            read=config.read_timeout_seconds,
            write=config.connect_timeout_seconds,
            pool=config.connect_timeout_seconds,
        )
        self._client = httpx.Client(
            headers={
                "User-Agent": user_agent,
                "Accept-Language": "es-CL,es;q=0.9,en;q=0.8",
            },
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> ResilientHttpClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _pace_host(self, url: str) -> None:
        delay = self._config.request_delay_seconds
        if delay <= 0:
            return
        host = urlparse(url).netloc
        now = time.monotonic()
        last = self._last_request_by_host.get(host)
        if last is not None:
            elapsed = now - last
            if elapsed < delay:
                self._sleep(delay - elapsed)
        self._last_request_by_host[host] = time.monotonic()

    @staticmethod
    def _is_blocked(response: httpx.Response) -> bool:
        if response.status_code != 403:
            return False
        server = response.headers.get("server", "").lower()
        cf_mitigated = response.headers.get("cf-mitigated", "").lower()
        body_snippet = response.text[:512].lower()
        return (
            "cloudflare" in server
            or bool(cf_mitigated)
            or any(marker in body_snippet for marker in CLOUDFLARE_MARKERS)
        )

    def _retry_delay(self, attempt: int, response: httpx.Response | None = None) -> float:
        if response is not None:
            retry_after = response.headers.get("retry-after")
            if retry_after is not None:
                try:
                    return max(0.0, float(retry_after))
                except ValueError:
                    pass
        return self._config.backoff_base_seconds * (2**attempt)

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Any = None,
        headers: dict[str, str] | None = None,
        json: Any = None,
        allow_404: bool = False,
    ) -> httpx.Response:
        max_attempts = self._config.max_retries + 1
        last_error: Exception | None = None

        for attempt in range(max_attempts):
            self._pace_host(url)
            try:
                response = self._client.request(
                    method,
                    url,
                    params=params,
                    headers=headers,
                    json=json,
                )
            except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError) as exc:
                last_error = exc
                if attempt + 1 < max_attempts:
                    delay = self._retry_delay(attempt)
                    logger.warning(
                        "Transient HTTP error on %s %s (%s); retrying in %.2fs",
                        method,
                        url,
                        exc,
                        delay,
                    )
                    self._sleep(delay)
                    continue
                raise ProviderError(f"HTTP request failed for {url}: {exc}") from exc
            except httpx.HTTPError as exc:
                raise ProviderError(f"HTTP client error for {url}: {exc}") from exc

            if self._is_blocked(response):
                raise ProviderBlockedError(
                    f"Blocked by WAF/Cloudflare (HTTP 403) on {url}: {response.text[:160].strip()}"
                )

            if response.status_code == 403:
                raise ProviderBlockedError(f"Access forbidden (HTTP 403) on {url}")

            if response.status_code == 404 and allow_404:
                return response

            if response.status_code in RETRYABLE_STATUS_CODES:
                if attempt + 1 < max_attempts:
                    delay = self._retry_delay(attempt, response)
                    logger.warning(
                        "HTTP %d on %s %s; retrying in %.2fs",
                        response.status_code,
                        method,
                        url,
                        delay,
                    )
                    self._sleep(delay)
                    continue
                raise ProviderError(
                    f"HTTP {response.status_code} on {url} after {max_attempts} attempts"
                )

            if response.status_code >= 400:
                snippet = response.text[:160].strip()
                raise ProviderError(
                    f"Unexpected HTTP {response.status_code} on {url}: {snippet}"
                )

            return response

        raise ProviderError(f"HTTP request failed for {url}: {last_error}")

    def get(
        self,
        url: str,
        *,
        params: Any = None,
        headers: dict[str, str] | None = None,
        allow_404: bool = False,
    ) -> httpx.Response:
        return self.request("GET", url, params=params, headers=headers, allow_404=allow_404)

    def post(
        self,
        url: str,
        *,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        return self.request("POST", url, json=json, headers=headers)
