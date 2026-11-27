from __future__ import annotations

import unicodedata
from typing import Protocol

from audifonos_tracker.config import MonitorConfig
from audifonos_tracker.models import Offer

REFURBISHED_TOKENS = (
    "reacondicionado",
    "refurbished",
    "seminuevo",
    "semi nuevo",
    "open box",
    "openbox",
    "usado",
    "segunda seleccion",
    "exhibicion",
)


class ProviderError(RuntimeError):
    """Recoverable provider-level failure isolated from other providers."""


class ProviderBlockedError(ProviderError):
    """Raised when a provider responds with a WAF/Cloudflare block (e.g. HTTP 403)."""


class OfferProvider(Protocol):
    """Common interface for all deal providers."""

    name: str

    def fetch_offers(self, config: MonitorConfig) -> list[Offer]: ...


def normalize_text(value: str) -> str:
    """Lowercase, fold accents, and normalize hyphens for reliable keyword matching."""
    decomposed = unicodedata.normalize("NFKD", value)
    without_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(without_marks.lower().replace("-", " ").split())


def is_refurbished_title(title: str) -> bool:
    """Heuristic check for refurbished/used items when a provider omits condition metadata."""
    normalized = normalize_text(title)
    return any(token in normalized for token in REFURBISHED_TOKENS)
