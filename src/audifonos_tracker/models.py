from __future__ import annotations

from datetime import datetime
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator

ProviderName = Literal["solotodo", "knasta"]
AlertReason = Literal["new", "price_drop"]


def validate_http_url(url: str) -> str:
    """Ensure a URL uses http/https with a valid host and contains no control/whitespace chars."""
    cleaned = url.strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError(f"Invalid URL (empty or contains whitespace/control chars): {url!r}")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"URL must use http/https with a non-empty host: {url!r}")
    return cleaned


class Offer(BaseModel):
    """Normalized headphone offer across all providers."""

    provider: ProviderName
    product_id: str
    store_id: str
    store_name: str
    title: str
    brand: str | None = None
    price_clp: int = Field(gt=0)
    normal_price_clp: int | None = None
    card_price_clp: int | None = None
    habitual_price_clp: int | None = None
    url: str
    is_available: bool = True
    is_refurbished: bool = False
    is_best_price: bool = False
    opportunity_state: str | None = None
    observed_at: datetime

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        return validate_http_url(value)

    @property
    def dedup_key(self) -> str:
        return f"{self.provider}:{self.store_id}:{self.product_id}"

    @property
    def discount_vs_habitual_pct(self) -> float | None:
        if self.habitual_price_clp is None or self.habitual_price_clp <= 0:
            return None
        diff = self.habitual_price_clp - self.price_clp
        if diff <= 0:
            return 0.0
        return (diff / self.habitual_price_clp) * 100.0

    @property
    def discount_vs_normal_pct(self) -> float | None:
        if self.normal_price_clp is None or self.normal_price_clp <= 0:
            return None
        diff = self.normal_price_clp - self.price_clp
        if diff <= 0:
            return 0.0
        return (diff / self.normal_price_clp) * 100.0


class AlertCandidate(BaseModel):
    """Filtered offer eligible to be notified."""

    offer: Offer
    reason: AlertReason
    previous_price_clp: int | None = None
    drop_pct: float | None = None


class ProviderResult(BaseModel):
    """Outcome of running a single provider in isolation."""

    provider: str
    offers: list[Offer] = Field(default_factory=list)
    error: str | None = None
    blocked: bool = False
    duration_seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None
