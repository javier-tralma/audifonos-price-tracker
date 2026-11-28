from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator

ProviderName = Literal["solotodo", "knasta"]
AlertReason = Literal["new", "price_drop"]

_TRAILING_PARENS_RE = re.compile(r"\s*\([^)]*\)\s*$")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_MODEL_COLOR_SUFFIX_RE = re.compile(r"\b([a-z]{2,4}-?[a-z0-9]{3,10})/[a-z0-9]{1,6}\b")
_SONY_MODEL_RE = re.compile(r"\b(wh|wf|mdr|wi)[\s-]?([a-z]{0,3}\d{3,4}[a-z0-9]{0,2})\b")
_LINE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("huawei freeclip", re.compile(r"\bfreeclip\b")),
    (
        "huawei freebuds",
        re.compile(r"\bfreebuds\s+((?:pro|se|lite|studio)\s*\d*[a-z]?|\d+[a-z]?(?:\s*(?:pro|se|lite))?)"),
    ),
    (
        "samsung galaxy buds",
        re.compile(
            r"\b(?:galaxy\s+)?buds\s*(\d+\s*(?:pro|fe|plus|live|core)|pro\s*\d*|fe|core|live|plus|\d+)"
        ),
    ),
    (
        "xiaomi redmi buds",
        re.compile(
            r"\bredmi\s+buds\s*(\d+[a-z]?(?:\s*(?:pro|play|active|lite|plus))?)"
        ),
    ),
    (
        "apple airpods",
        re.compile(
            r"\bairpods(?:\s+(pro|max))?(?:\s+(\d+))?(?:\s+(anc))?"
        ),
    ),
)

_COLOR_TOKENS = frozenset(
    {
        # Spanish colors & finishes
        "negro",
        "negra",
        "negros",
        "negras",
        "blanco",
        "blanca",
        "blancos",
        "blancas",
        "azul",
        "azules",
        "amarillo",
        "amarilla",
        "amarillos",
        "amarillas",
        "rojo",
        "roja",
        "rojos",
        "rojas",
        "verde",
        "verdes",
        "gris",
        "grises",
        "plomo",
        "grafito",
        "rosa",
        "rosado",
        "rosada",
        "rosados",
        "morado",
        "morada",
        "violeta",
        "lila",
        "purpura",
        "dorado",
        "dorada",
        "oro",
        "plateado",
        "plateada",
        "plata",
        "beige",
        "crema",
        "marfil",
        "arena",
        "champagne",
        "celeste",
        "turquesa",
        "cian",
        "naranja",
        "naranjo",
        "cafe",
        "marron",
        "coral",
        "burdeo",
        "borgona",
        "menta",
        "lavanda",
        "titanio",
        "perla",
        "ceramica",
        "cielo",
        "nieve",
        "mate",
        "oscuro",
        "claro",
        # English colors & finishes
        "black",
        "white",
        "blue",
        "yellow",
        "red",
        "green",
        "gray",
        "grey",
        "pink",
        "purple",
        "violet",
        "lavender",
        "gold",
        "silver",
        "bronze",
        "cream",
        "ivory",
        "sand",
        "orange",
        "brown",
        "mint",
        "sage",
        "navy",
        "cyan",
        "teal",
        "olive",
        "crimson",
        "graphite",
        "titanium",
        "pearl",
        "ceramic",
        "glacier",
        "midnight",
        "starlight",
        "obsidian",
        "mist",
        "frost",
        "snow",
        "sky",
        "ocean",
        "forest",
        "slate",
        "peach",
        "moonlight",
        "phantom",
        "mystic",
        "aurora",
        "cosmic",
        "dark",
        "light",
        "matte",
        "deep",
        "cloud",
        "ice",
        "storm",
        "color",
        "colores",
    }
)

_FILLER_TOKENS = frozenset(
    {
        "audifono",
        "audifonos",
        "auricular",
        "auriculares",
        "headphone",
        "headphones",
        "headset",
        "earbud",
        "earbuds",
        "parlante",
        "parlantes",
        "speaker",
        "speakers",
        "altavoz",
        "altavoces",
        "bocina",
        "bocinas",
        "portatil",
        "portatiles",
        "inteligente",
        "bluetooth",
        "bt",
        "inalambrico",
        "inalambricos",
        "inalambrica",
        "wireless",
        "true",
        "tws",
        "cintillo",
        "diadema",
        "in",
        "on",
        "over",
        "ear",
        "con",
        "de",
        "para",
        "y",
        "el",
        "la",
        "los",
        "las",
    }
)


def _fold_ascii(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def canonical_model_key(title: str, brand: str | None = None) -> str:
    """Compute a color- and store-agnostic model key for deduplicating variants."""
    cleaned = title.strip()
    while True:
        stripped = _TRAILING_PARENS_RE.sub("", cleaned).strip()
        if stripped == cleaned:
            break
        cleaned = stripped

    folded = _fold_ascii(cleaned)
    # Strip retail color suffixes attached to model codes (e.g. WF-C710N/B, WHULT900N/H)
    folded = _MODEL_COLOR_SUFFIX_RE.sub(r"\1", folded)

    # Recognize explicit Sony/audio model codes (WH-CH720N, WF-C710N, WHULT900N, MDR-EX750BT)
    sony_match = _SONY_MODEL_RE.search(folded)
    if sony_match:
        prefix, code = sony_match.group(1), sony_match.group(2)
        return f"sony {prefix}{code}"

    # Recognize major mainstream headphone product lines regardless of marketing filler
    for line_prefix, pattern in _LINE_PATTERNS:
        line_match = pattern.search(folded)
        if not line_match:
            continue
        parts = [p.strip() for p in line_match.groups() if p and p.strip()]
        if line_prefix == "apple airpods":
            # Preserve ANC distinction (AirPods 4 vs AirPods 4 ANC)
            has_anc = "anc" in parts or "cancelacion" in folded or "noise cancelling" in folded
            core = " ".join(p for p in parts if p != "anc")
            suffix = f"{core} anc".strip() if has_anc else core
            return f"{line_prefix} {suffix}".strip()
        if parts:
            normalized_parts = " ".join(" ".join(parts).split())
            return f"{line_prefix} {normalized_parts}"
        return line_prefix

    if " - " in folded:
        head, tail = folded.rsplit(" - ", 1)
        tail_tokens = [tok for tok in _NON_ALNUM_RE.split(tail) if tok]
        if tail_tokens and all(tok in _COLOR_TOKENS for tok in tail_tokens):
            folded = head

    raw_tokens = [tok for tok in _NON_ALNUM_RE.split(folded) if tok]
    filtered_tokens = {
        tok for tok in raw_tokens if tok not in _COLOR_TOKENS and tok not in _FILLER_TOKENS
    }

    if brand:
        brand_tokens = [tok for tok in _NON_ALNUM_RE.split(_fold_ascii(brand)) if tok]
        filtered_tokens.update(
            tok for tok in brand_tokens if tok not in _COLOR_TOKENS and tok not in _FILLER_TOKENS
        )

    final_tokens = sorted(filtered_tokens) if filtered_tokens else sorted(set(raw_tokens))
    return " ".join(final_tokens)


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
    def model_key(self) -> str:
        return f"model:{canonical_model_key(self.title, self.brand)}"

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
