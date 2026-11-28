from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, model_validator


class PriceRangeConfig(BaseModel):
    min_clp: int = Field(default=20000, ge=0)
    max_clp: int = Field(default=150000, gt=0)

    @model_validator(mode="after")
    def validate_bounds(self) -> PriceRangeConfig:
        if self.min_clp > self.max_clp:
            raise ValueError("price_range.min_clp must be <= price_range.max_clp")
        return self


class OpportunitiesConfig(BaseModel):
    min_discount_pct: float = Field(default=10.0, ge=0.0, le=100.0)
    solotodo_min_discount_pct: float = Field(default=0.0, ge=0.0, le=100.0)


class NotificationsConfig(BaseModel):
    min_price_drop_pct: float = Field(default=5.0, ge=0.0, le=100.0)
    max_per_run: int = Field(default=15, ge=1)
    icon: str = "🎧"


class StateConfig(BaseModel):
    path: str = "state/seen.json"
    prune_after_days: int = Field(default=60, ge=1)


class HttpConfig(BaseModel):
    connect_timeout_seconds: float = Field(default=10.0, gt=0.0)
    read_timeout_seconds: float = Field(default=20.0, gt=0.0)
    max_retries: int = Field(default=3, ge=0)
    backoff_base_seconds: float = Field(default=1.5, ge=0.0)
    request_delay_seconds: float = Field(default=0.8, ge=0.0)


class SoloTodoProviderConfig(BaseModel):
    enabled: bool = True
    category_id: int = 50
    country_id: int = 1
    page_size: int = Field(default=20, ge=1, le=100)
    max_pages: int = Field(default=5, ge=1)
    entities_batch_size: int = Field(default=20, ge=1, le=50)
    extra_params: dict[str, str] = Field(default_factory=dict)


class KnastaProviderConfig(BaseModel):
    enabled: bool = True
    base_query: str = "audifonos"
    search_per_keyword: bool = True
    max_pages: int = Field(default=3, ge=1)


class ProvidersConfig(BaseModel):
    solotodo: SoloTodoProviderConfig = Field(default_factory=SoloTodoProviderConfig)
    knasta: KnastaProviderConfig = Field(default_factory=KnastaProviderConfig)


class MonitorConfig(BaseModel):
    price_range: PriceRangeConfig = Field(default_factory=PriceRangeConfig)
    include_keywords: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    exclude_refurbished: bool = True
    only_real_opportunities: bool = True
    deduplicate_by_model: bool = True
    opportunities: OpportunitiesConfig = Field(default_factory=OpportunitiesConfig)
    notifications: NotificationsConfig = Field(default_factory=NotificationsConfig)
    state: StateConfig = Field(default_factory=StateConfig)
    http: HttpConfig = Field(default_factory=HttpConfig)
    providers: ProvidersConfig = Field(default_factory=ProvidersConfig)


def load_config(path: str | Path) -> MonitorConfig:
    """Load and validate declarative monitor configuration from YAML."""
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    raw: Any = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"Expected YAML mapping in {config_path}, got {type(raw).__name__}")

    return MonitorConfig.model_validate(raw)
