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
        deduplicate_by_model=False,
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
    cfg = MonitorConfig(
        include_keywords=[],
        only_real_opportunities=False,
        deduplicate_by_model=False,
    )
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


def test_filter_deduplicates_to_one_cheapest_offer_per_model_across_colors_and_stores() -> None:
    cfg = MonitorConfig(
        price_range={"min_clp": 20000, "max_clp": 100000},
        include_keywords=["sony", "xiaomi", "huawei"],
        only_real_opportunities=False,
        deduplicate_by_model=True,
    )
    offers = [
        _offer(
            product_id="1",
            provider="solotodo",
            store_id="1",
            store_name="Ripley",
            title="Sony WH-CH720N - Blue (WH-CH720N/LZUC)",
            brand="Sony",
            price_clp=54990,
        ),
        _offer(
            product_id="1",
            provider="solotodo",
            store_id="2",
            store_name="Falabella",
            title="Sony WH-CH720N - Blue (WH-CH720N/LZUC)",
            brand="Sony",
            price_clp=52990,
        ),
        _offer(
            product_id="2",
            provider="solotodo",
            store_id="3",
            store_name="Hites",
            title="Sony WH-CH520 - Blue (WH-CH520/LZ UC)",
            brand="Sony",
            price_clp=29990,
        ),
        _offer(
            product_id="3",
            provider="solotodo",
            store_id="4",
            store_name="Ripley",
            title="Sony WH-CH520 - Pink (WH-CH520/PZ UC)",
            brand="Sony",
            price_clp=32990,
        ),
        _offer(
            product_id="4",
            provider="solotodo",
            store_id="5",
            store_name="Ripley Marketplace",
            title="Sony WH-CH530 - White (WH-CH530/W UC)",
            brand="Sony",
            price_clp=38490,
        ),
        _offer(
            product_id="5",
            provider="solotodo",
            store_id="6",
            store_name="SCGlobal",
            title="Sony WF-C510 True Wireless - Blue (WF-C510/LZ UC)",
            brand="Sony",
            price_clp=29990,
        ),
        _offer(
            product_id="6",
            provider="solotodo",
            store_id="7",
            store_name="Falabella",
            title="Sony WF-C510 True Wireless - Yellow (WF-C510/YZ UC)",
            brand="Sony",
            price_clp=32990,
        ),
        _offer(
            product_id="7",
            provider="knasta",
            store_id="paris",
            store_name="Paris",
            title="Audífonos Sony WH-CH720N Negro",
            brand=None,
            price_clp=55990,
        ),
    ]

    result = filter_and_rank_offers(offers, cfg)
    by_price = {(o.title, o.store_name, o.price_clp) for o in result}
    assert len(result) == 4  # WH-CH720N, WH-CH520, WH-CH530, WF-C510
    assert ("Sony WH-CH720N - Blue (WH-CH720N/LZUC)", "Falabella", 52990) in by_price
    assert ("Sony WH-CH520 - Blue (WH-CH520/LZ UC)", "Hites", 29990) in by_price
    assert ("Sony WH-CH530 - White (WH-CH530/W UC)", "Ripley Marketplace", 38490) in by_price
    assert ("Sony WF-C510 True Wireless - Blue (WF-C510/LZ UC)", "SCGlobal", 29990) in by_price


def test_canonical_model_key_collapses_retail_color_codes_and_product_lines() -> None:
    from audifonos_tracker.models import canonical_model_key

    # Sony color suffixes after slash
    assert canonical_model_key("Audífonos In Ear Sony WF-C710N/B Negro") == canonical_model_key(
        "Audífonos In Ear Sony WF-C710N/W Blanco"
    )
    assert canonical_model_key("Audífonos In Ear Sony WF-C710N/L Azul") == canonical_model_key(
        "Sony WF-C710N - Blue (WF-C710N/LZ UC)"
    )

    # Sony hyphenated vs joined model code
    assert canonical_model_key("Audífonos Noise Cancelling WH-ULT900N Blanco") == (
        canonical_model_key("Audífonos Headphones Sony WHULT900N/H Gris")
    )

    # Huawei / Samsung marketing title variants
    assert canonical_model_key("Audífonos Bluetooth FreeClip Negro") == canonical_model_key(
        "Audífonos Inalámbricos Huawei FreeClip con Diseño Open-Ear y Resistencia IP54 Negro"
    )
    assert canonical_model_key("Audífonos Bluetooth Freebuds 7i Pink") == canonical_model_key(
        "Audífono Bluetooth Freebuds 7i TWS Gris S/M Blanco"
    )
    assert canonical_model_key("Audífonos Bluetooth Galaxy Buds 3 FE Negro") == canonical_model_key(
        "Audífonos On Ear Samsung Buds 3 FE"
    )

    # Distinct models remain distinct
    assert canonical_model_key("Sony WH-CH520 - Blue") != canonical_model_key(
        "Sony WH-CH530 - White"
    )
    assert canonical_model_key("Apple AirPods 4") != canonical_model_key(
        "Apple AirPods 4 con Cancelación Activa de Ruido"
    )
    assert canonical_model_key("Huawei FreeBuds SE 2") != canonical_model_key(
        "Huawei FreeBuds SE 3"
    )

    # Speaker variants across SoloTodo & Knasta collapse to same model
    assert canonical_model_key("JBL Charge 6 Negro (JBLCHARGE6BLKAM)", "JBL") == (
        canonical_model_key("Parlante Bluetooth Charge 6 Azul", "Jbl")
    )
    assert canonical_model_key("Harman Kardon Onyx Studio 9 (Negro)", "Harman Kardon") == (
        canonical_model_key("Parlante Portátil Onyx Studio 9 Negro", "Harman Kardon")
    )
