from __future__ import annotations

from datetime import UTC, datetime

from audifonos_tracker.config import MonitorConfig, OpportunitiesConfig
from audifonos_tracker.filters import filter_and_rank_offers
from audifonos_tracker.models import Offer

NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)


def _offer(**overrides) -> Offer:
    base = {
        "provider": "knasta",
        "product_id": "1",
        "store_id": "falabella",
        "store_name": "Falabella",
        "title": "Audífonos Sony WH-CH720N Negro",
        "brand": "Sony",
        "price_clp": 79990,
        "normal_price_clp": 99990,
        "habitual_price_clp": 99990,
        "url": "https://www.falabella.com/item/1",
        "is_available": True,
        "is_refurbished": False,
        "is_best_price": True,
        "opportunity_state": "OPPORTUNITY",
        "observed_at": NOW,
    }
    base.update(overrides)
    return Offer(**base)


def test_filter_enforces_price_range_availability_and_refurbished() -> None:
    cfg = MonitorConfig(
        price_range={"min_clp": 20000, "max_clp": 150000},
        include_keywords=[],
        exclude_keywords=["funda", "almohadilla"],
        exclude_refurbished=True,
        only_real_opportunities=False,
    )
    offers = [
        _offer(product_id="ok", price_clp=50000),
        _offer(product_id="too_cheap", price_clp=19990),
        _offer(product_id="too_expensive", price_clp=150010),
        _offer(product_id="oos", is_available=False),
        _offer(product_id="refurb_flag", is_refurbished=True),
        _offer(product_id="refurb_title", title="Sony WH-1000XM4 Open Box"),
    ]

    result = filter_and_rank_offers(offers, cfg)
    assert [o.product_id for o in result] == ["ok"]


def test_filter_handles_include_and_exclude_keywords_case_and_accents() -> None:
    cfg = MonitorConfig(
        include_keywords=["sony", "soundcore"],
        exclude_keywords=["funda", "almohadilla", "cable"],
        only_real_opportunities=False,
    )
    offers = [
        _offer(product_id="match_brand", title="Audífonos Bluetooth Q30", brand="Soundcore"),
        _offer(product_id="match_title", title="Audífonos SONY WF-C700N", brand=None),
        _offer(product_id="excluded_acc", title="Almohádillas repuesto Sony XM4", brand="Sony"),
        _offer(product_id="other_brand", title="Audífonos JBL Tune 520BT", brand="JBL"),
    ]

    result = filter_and_rank_offers(offers, cfg)
    assert {o.product_id for o in result} == {"match_brand", "match_title"}


def test_filter_only_real_opportunities_for_knasta_and_solotodo() -> None:
    cfg = MonitorConfig(
        include_keywords=[],
        only_real_opportunities=True,
        opportunities=OpportunitiesConfig(min_discount_pct=10.0, solotodo_min_discount_pct=0.0),
    )
    offers = [
        _offer(
            product_id="kn_best",
            provider="knasta",
            is_best_price=True,
            opportunity_state="REGULAR",
            habitual_price_clp=None,
        ),
        _offer(
            product_id="kn_opp_state",
            provider="knasta",
            is_best_price=False,
            opportunity_state="OPPORTUNITY",
            habitual_price_clp=None,
        ),
        _offer(
            product_id="kn_real_discount",
            provider="knasta",
            is_best_price=False,
            opportunity_state="REGULAR",
            price_clp=80000,
            habitual_price_clp=100000,  # 20% discount >= 10%
        ),
        _offer(
            product_id="kn_weak_discount",
            provider="knasta",
            is_best_price=False,
            opportunity_state="REGULAR",
            price_clp=95000,
            habitual_price_clp=100000,  # 5% < 10%
        ),
        _offer(
            product_id="st_default_pass",
            provider="solotodo",
            is_best_price=False,
            opportunity_state=None,
            price_clp=89990,
            normal_price_clp=89990,
            habitual_price_clp=None,
        ),
    ]

    result = filter_and_rank_offers(offers, cfg)
    assert {o.product_id for o in result} == {
        "kn_best",
        "kn_opp_state",
        "kn_real_discount",
        "st_default_pass",
    }


def test_filter_solotodo_min_discount_threshold_when_configured() -> None:
    cfg = MonitorConfig(
        include_keywords=[],
        only_real_opportunities=True,
        opportunities=OpportunitiesConfig(min_discount_pct=10.0, solotodo_min_discount_pct=5.0),
    )
    offers = [
        _offer(
            product_id="st_discounted",
            provider="solotodo",
            is_best_price=False,
            opportunity_state=None,
            price_clp=90000,
            normal_price_clp=100000,  # 10% >= 5%
            habitual_price_clp=None,
        ),
        _offer(
            product_id="st_flat",
            provider="solotodo",
            is_best_price=False,
            opportunity_state=None,
            price_clp=98000,
            normal_price_clp=100000,  # 2% < 5%
            habitual_price_clp=None,
        ),
    ]

    result = filter_and_rank_offers(offers, cfg)
    assert [o.product_id for o in result] == ["st_discounted"]


def test_filter_ranks_opportunities_and_higher_discounts_first() -> None:
    cfg = MonitorConfig(include_keywords=[], only_real_opportunities=False)
    offers = [
        _offer(
            product_id="regular",
            is_best_price=False,
            opportunity_state="REGULAR",
            price_clp=60000,
            habitual_price_clp=60000,
        ),
        _offer(
            product_id="big_opp",
            is_best_price=True,
            opportunity_state="OPPORTUNITY",
            price_clp=70000,
            habitual_price_clp=100000,  # 30%
        ),
        _offer(
            product_id="small_opp",
            is_best_price=True,
            opportunity_state="OPPORTUNITY",
            price_clp=50000,
            habitual_price_clp=55000,  # ~9%
        ),
    ]

    result = filter_and_rank_offers(offers, cfg)
    assert [o.product_id for o in result] == ["big_opp", "small_opp", "regular"]


def test_filter_matches_hyphenated_brands_and_preserves_wired_headphones() -> None:
    cfg = MonitorConfig(
        include_keywords=["audio-technica"],
        exclude_keywords=["cable auxiliar", "solo estuche"],
        only_real_opportunities=False,
    )
    offers = [
        _offer(
            product_id="wired_ok",
            title="Audífonos Audio Technica ATH-M50x con Cable Desmontable",
            brand="Audio Technica",
            price_clp=129990,
        ),
        _offer(
            product_id="acc_excluded",
            title="Cable Auxiliar Repuesto Audio-Technica ATH-M50x",
            brand="Audio-Technica",
            price_clp=24990,
        ),
    ]

    result = filter_and_rank_offers(offers, cfg)
    assert [o.product_id for o in result] == ["wired_ok"]
