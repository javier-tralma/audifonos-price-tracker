from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from audifonos_tracker.models import AlertCandidate, Offer
from audifonos_tracker.notifier import (
    NotificationError,
    TelegramNotifier,
    format_alert_message,
    format_clp,
)

NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)


def _sample_candidate(reason: str = "new") -> AlertCandidate:
    offer = Offer(
        provider="knasta",
        product_id="80746921",
        store_id="falabella",
        store_name="Falabella & Co",
        title="Sony <WH-1000XM4> Negro",
        brand="Sony",
        price_clp=139990,
        normal_price_clp=149990,
        card_price_clp=139990,
        habitual_price_clp=199990,
        url="https://www.falabella.com/product?id=1&ref=knasta",
        is_best_price=True,
        opportunity_state="OPPORTUNITY",
        observed_at=NOW,
    )
    if reason == "price_drop":
        return AlertCandidate(
            offer=offer,
            reason="price_drop",
            previous_price_clp=154990,
            drop_pct=9.678,
        )
    return AlertCandidate(offer=offer, reason="new")


def test_format_clp_uses_chilean_thousands_dot() -> None:
    assert format_clp(57990) == "$57.990"
    assert format_clp(1299990) == "$1.299.990"


def test_format_alert_message_escapes_html_and_includes_key_fields() -> None:
    msg = format_alert_message(_sample_candidate("price_drop"))

    assert "Sony &lt;WH-1000XM4&gt; Negro" in msg
    assert "Falabella &amp; Co" in msg
    assert "$139.990" in msg
    assert "$199.990" in msg
    assert "-30%" in msg
    assert "$154.990" in msg
    assert 'href="https://www.falabella.com/product?id=1&amp;ref=knasta"' in msg

    speaker_msg = format_alert_message(_sample_candidate("new"), icon="🔊")
    assert speaker_msg.startswith("🔊 <b>")


def test_telegram_notifier_requires_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)

    with pytest.raises(NotificationError, match="TELEGRAM_BOT_TOKEN"):
        TelegramNotifier.from_env()


def test_telegram_notifier_sends_html_and_handles_429_retry_after() -> None:
    attempts = 0
    sleeps: list[float] = []
    sent_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        assert request.url.path == "/botTEST_TOKEN/sendMessage"
        payload = json.loads(request.content.decode("utf-8"))
        sent_payloads.append(payload)
        if attempts == 1:
            return httpx.Response(
                429,
                json={"ok": False, "parameters": {"retry_after": 1}},
            )
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 42}})

    notifier = TelegramNotifier(
        bot_token="TEST_TOKEN",
        chat_id="987654",
        transport=httpx.MockTransport(handler),
        sleep_fn=sleeps.append,
        min_interval_seconds=0.0,
    )

    notifier.send_alert(_sample_candidate("new"))
    notifier.close()

    assert attempts == 2
    assert sleeps == [1.0]
    assert sent_payloads[-1]["chat_id"] == "987654"
    assert sent_payloads[-1]["parse_mode"] == "HTML"


def test_telegram_token_is_redacted_in_logs_and_network_errors() -> None:
    import logging

    from audifonos_tracker.cli import TelegramTokenRedactionFilter, configure_logging

    configure_logging("DEBUG")
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING

    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="POST %s",
        args=("https://api.telegram.org/bot999:SECRET_TOKEN/sendMessage",),
        exc_info=None,
    )
    assert TelegramTokenRedactionFilter().filter(record) is True
    assert "SECRET_TOKEN" not in record.getMessage()
    assert "/bot<REDACTED>/sendMessage" in record.getMessage()

    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"failed connecting to {request.url}", request=request)

    with TelegramNotifier(
        bot_token="999:SECRET_TOKEN",
        chat_id="123",
        max_retries=0,
        min_interval_seconds=0.0,
        transport=httpx.MockTransport(failing_handler),
        sleep_fn=lambda _: None,
    ) as notifier, pytest.raises(NotificationError) as exc_info:
        notifier.send_alert(_sample_candidate("new"))

    assert "SECRET_TOKEN" not in str(exc_info.value)
    assert exc_info.value.__cause__ is None


def test_telegram_notifier_handles_malformed_json_without_attribute_error() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, json=["not-a-dict"])
        return httpx.Response(200, json=["also-not-a-dict"])

    with TelegramNotifier(
        bot_token="TEST_TOKEN",
        chat_id="987654",
        max_retries=1,
        min_interval_seconds=0.0,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as notifier, pytest.raises(NotificationError, match="Telegram API error"):
        notifier.send_alert(_sample_candidate("new"))

    assert attempts == 2


@pytest.mark.parametrize(
    "bad_url",
    [
        "tg://resolve?domain=scammer",
        "javascript:alert(1)",
        "data:text/html,<h1>x</h1>",
        "https://example.com/path\nnewline",
        "https://",
    ],
)
def test_offer_rejects_unsafe_or_malformed_url_schemes(bad_url: str) -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Offer(
            provider="solotodo",
            product_id="1",
            store_id="18",
            store_name="Ripley",
            title="Sony",
            price_clp=50000,
            url=bad_url,
            observed_at=NOW,
        )
