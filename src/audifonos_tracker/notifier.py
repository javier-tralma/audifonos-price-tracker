from __future__ import annotations

import html
import logging
import math
import os
import re
import time
from collections.abc import Callable
from typing import Protocol

import httpx

from audifonos_tracker.models import AlertCandidate, validate_http_url

logger = logging.getLogger(__name__)

TELEGRAM_API_BASE = "https://api.telegram.org"
_TELEGRAM_BOT_TOKEN_RE = re.compile(r"/bot[^/\s]+")
MAX_RETRY_AFTER_SECONDS = 60.0


def redact_telegram_token(text: str) -> str:
    """Mask Telegram bot tokens embedded in Bot API URLs."""
    return _TELEGRAM_BOT_TOKEN_RE.sub("/bot<REDACTED>", text)


class NotificationError(RuntimeError):
    """Raised when sending or configuring a notification fails."""


class Notifier(Protocol):
    def send_alert(self, candidate: AlertCandidate) -> None: ...


def format_clp(amount: int) -> str:
    """Format an integer CLP price with Chilean dot thousands separator."""
    return f"${amount:,}".replace(",", ".")


def format_alert_message(candidate: AlertCandidate, *, icon: str = "🎧") -> str:
    """Render a clean Telegram HTML alert message."""
    offer = candidate.offer
    title = html.escape(offer.title)
    store = html.escape(offer.store_name)
    provider_label = "SoloTodo" if offer.provider == "solotodo" else "Knasta"
    safe_url = validate_http_url(offer.url)
    url = html.escape(safe_url, quote=True)
    safe_icon = html.escape(icon)

    badges: list[str] = []
    if offer.is_best_price:
        badges.append("🏆 Mejor precio")
    elif offer.opportunity_state and offer.opportunity_state.upper() == "OPPORTUNITY":
        badges.append("🔥 Oportunidad")
    badge_suffix = f" · {' · '.join(badges)}" if badges else ""

    price_details: list[str] = []
    if offer.card_price_clp is not None:
        price_details.append(f"Tarjeta: {format_clp(offer.card_price_clp)}")
    if offer.normal_price_clp is not None and offer.normal_price_clp != offer.price_clp:
        price_details.append(f"Normal: {format_clp(offer.normal_price_clp)}")
    price_extra = f" ({' · '.join(price_details)})" if price_details else ""

    lines = [
        f"{safe_icon} <b>{title}</b>",
        f"🏪 {store} ({provider_label}){badge_suffix}",
        f"💰 Oferta: <b>{format_clp(offer.price_clp)}</b>{price_extra}",
    ]

    if offer.habitual_price_clp is not None and offer.habitual_price_clp > offer.price_clp:
        pct = round(offer.discount_vs_habitual_pct or 0.0)
        lines.append(f"📊 Precio habitual: {format_clp(offer.habitual_price_clp)} (-{pct}%)")

    if candidate.reason == "price_drop" and candidate.previous_price_clp is not None:
        drop = round(candidate.drop_pct or 0.0)
        lines.append(
            f"📉 Bajó -{drop}% desde último aviso ({format_clp(candidate.previous_price_clp)})"
        )

    lines.append(f'🔗 <a href="{url}">Ver oferta en {store}</a>')
    return "\n".join(lines)


def format_plain_alert(candidate: AlertCandidate) -> str:
    """Render a plain-text representation suitable for --dry-run stdout output."""
    offer = candidate.offer
    provider_label = "SoloTodo" if offer.provider == "solotodo" else "Knasta"
    tag = "NEW" if candidate.reason == "new" else f"DROP -{round(candidate.drop_pct or 0.0)}%"
    lines = [
        f"[{tag}] {offer.title}",
        f"  Tienda: {offer.store_name} ({provider_label})",
        f"  Precio oferta: {format_clp(offer.price_clp)}"
        + (
            f" | Tarjeta: {format_clp(offer.card_price_clp)}"
            if offer.card_price_clp is not None
            else ""
        )
        + (
            f" | Normal: {format_clp(offer.normal_price_clp)}"
            if offer.normal_price_clp is not None and offer.normal_price_clp != offer.price_clp
            else ""
        ),
    ]
    if offer.habitual_price_clp is not None and offer.habitual_price_clp > offer.price_clp:
        pct = round(offer.discount_vs_habitual_pct or 0.0)
        lines.append(f"  Precio habitual: {format_clp(offer.habitual_price_clp)} (-{pct}%)")
    if candidate.reason == "price_drop" and candidate.previous_price_clp is not None:
        lines.append(f"  Último aviso: {format_clp(candidate.previous_price_clp)}")
    lines.append(f"  Link: {offer.url}")
    return "\n".join(lines)


class TelegramNotifier:
    """Sends formatted deal alerts via the Telegram Bot API."""

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        *,
        icon: str = "🎧",
        timeout_seconds: float = 15.0,
        max_retries: int = 3,
        min_interval_seconds: float = 0.5,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._bot_token = bot_token
        self._chat_id = chat_id
        self._icon = icon
        self._max_retries = max_retries
        self._min_interval = min_interval_seconds
        self._sleep = sleep_fn
        self._last_sent_at: float | None = None
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            transport=transport,
        )

    @classmethod
    def from_env(cls, *, icon: str = "🎧") -> TelegramNotifier:
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        missing = []
        if not token:
            missing.append("TELEGRAM_BOT_TOKEN")
        if not chat_id:
            missing.append("TELEGRAM_CHAT_ID")
        if missing:
            raise NotificationError(
                f"Missing required Telegram environment variables: {', '.join(missing)}"
            )
        return cls(bot_token=token, chat_id=chat_id, icon=icon)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> TelegramNotifier:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _pace(self) -> None:
        if self._min_interval <= 0:
            return
        if self._last_sent_at is not None:
            elapsed = time.monotonic() - self._last_sent_at
            if elapsed < self._min_interval:
                self._sleep(self._min_interval - elapsed)
        self._last_sent_at = time.monotonic()

    def send_alert(self, candidate: AlertCandidate) -> None:
        url = f"{TELEGRAM_API_BASE}/bot{self._bot_token}/sendMessage"
        payload = {
            "chat_id": self._chat_id,
            "text": format_alert_message(candidate, icon=self._icon),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }

        for attempt in range(self._max_retries + 1):
            self._pace()
            try:
                response = self._client.post(url, json=payload)
            except httpx.HTTPError as exc:
                if attempt < self._max_retries:
                    self._sleep(1.5 * (2**attempt))
                    continue
                sanitized_err = redact_telegram_token(str(exc))
                raise NotificationError(f"Telegram network error: {sanitized_err}") from None

            if response.status_code == 429 and attempt < self._max_retries:
                retry_after = 2.0
                try:
                    body = response.json()
                    if isinstance(body, dict):
                        params = body.get("parameters")
                        if isinstance(params, dict) and params.get("retry_after") is not None:
                            parsed_retry = float(params["retry_after"])
                            if math.isfinite(parsed_retry):
                                retry_after = min(MAX_RETRY_AFTER_SECONDS, max(0.0, parsed_retry))
                except (ValueError, TypeError):
                    pass
                logger.warning("Telegram rate-limited (429); sleeping %.1fs", retry_after)
                self._sleep(retry_after)
                continue

            if response.status_code >= 500 and attempt < self._max_retries:
                self._sleep(1.5 * (2**attempt))
                continue

            if response.status_code >= 400:
                raise NotificationError(
                    f"Telegram API returned HTTP {response.status_code}: {response.text[:200]}"
                )

            try:
                body = response.json()
            except ValueError as exc:
                raise NotificationError("Telegram API returned non-JSON response") from exc
            if not isinstance(body, dict) or not body.get("ok"):
                raise NotificationError(f"Telegram API error: {body}")
            return

        raise NotificationError("Telegram sendMessage exhausted retries")
