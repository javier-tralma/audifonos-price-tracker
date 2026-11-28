from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from audifonos_tracker.config import MonitorConfig, load_config
from audifonos_tracker.models import Offer


def test_load_repo_config_yaml() -> None:
    cfg = load_config(Path("config.yaml"))

    assert 0 <= cfg.price_range.min_clp <= cfg.price_range.max_clp
    assert len(cfg.include_keywords) > 0
    assert "funda" in cfg.exclude_keywords
    assert cfg.exclude_refurbished is True
    assert cfg.only_real_opportunities is True
    assert cfg.notifications.min_price_drop_pct > 0.0
    assert cfg.notifications.max_per_run >= 1
    assert cfg.providers.knasta.search_per_keyword is True


def test_load_speakers_config_yaml() -> None:
    cfg = load_config(Path("config.parlantes.yaml"))

    assert 0 <= cfg.price_range.min_clp <= cfg.price_range.max_clp
    assert cfg.include_keywords == []
    assert cfg.providers.solotodo.category_id == 25
    assert cfg.providers.solotodo.extra_params == {"mmc_categories": "504823"}
    assert cfg.providers.knasta.base_query == "parlante bluetooth portatil"
    assert "soundbar" in cfg.exclude_keywords
    assert "partybox" in cfg.exclude_keywords
    assert cfg.state.path == "state/seen_parlantes.json"
    assert cfg.notifications.icon == "🔊"
    assert cfg.deduplicate_by_model is True


def test_load_config_allows_empty_include_keywords(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        """
price_range:
  min_clp: 15000
  max_clp: 90000
include_keywords: []
exclude_keywords: []
""".strip(),
        encoding="utf-8",
    )

    cfg = load_config(cfg_file)
    assert cfg.include_keywords == []
    assert cfg.exclude_refurbished is True
    assert cfg.only_real_opportunities is True


def test_config_rejects_inverted_price_range() -> None:
    with pytest.raises(ValidationError):
        MonitorConfig(price_range={"min_clp": 100000, "max_clp": 50000})


def test_load_config_raises_on_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "does-not-exist.yaml")


def test_offer_dedup_key_and_discount_calculations() -> None:
    offer = Offer(
        provider="knasta",
        product_id="80746921",
        store_id="falabella",
        store_name="Falabella",
        title="Audífonos Open-ear Clip 2 Pro Pink Rosa",
        brand="Honor",
        price_clp=57990,
        normal_price_clp=59990,
        card_price_clp=57990,
        habitual_price_clp=66990,
        url="https://www.falabella.com/falabella-cl/product/80746920/80746921",
        is_available=True,
        is_refurbished=False,
        is_best_price=True,
        opportunity_state="OPPORTUNITY",
        observed_at=datetime(2026, 11, 27, 15, 0, tzinfo=UTC),
    )

    assert offer.dedup_key == "knasta:falabella:80746921"
    assert offer.discount_vs_habitual_pct == pytest.approx(13.4348, rel=1e-3)
    assert offer.discount_vs_normal_pct == pytest.approx(3.3338, rel=1e-3)


def test_offer_discount_is_none_when_reference_price_missing_or_lower() -> None:
    offer = Offer(
        provider="solotodo",
        product_id="90153",
        store_id="18",
        store_name="Ripley",
        title="Razer BlackShark V2 X",
        price_clp=29900,
        normal_price_clp=29900,
        habitual_price_clp=None,
        url="https://simple.ripley.cl/item",
        observed_at=datetime(2026, 11, 27, 15, 0, tzinfo=UTC),
    )

    assert offer.discount_vs_habitual_pct is None
    assert offer.discount_vs_normal_pct == 0.0
