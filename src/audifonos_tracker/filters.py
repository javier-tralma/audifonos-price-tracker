from __future__ import annotations

from collections.abc import Iterable

from audifonos_tracker.config import MonitorConfig
from audifonos_tracker.models import Offer
from audifonos_tracker.providers.base import is_refurbished_title, normalize_text


def is_real_opportunity(offer: Offer, config: MonitorConfig) -> bool:
    """Evaluate whether an offer qualifies as a real opportunity."""
    if offer.provider == "knasta":
        if offer.is_best_price:
            return True
        if offer.opportunity_state and offer.opportunity_state.upper() == "OPPORTUNITY":
            return True
        discount = offer.discount_vs_habitual_pct
        return discount is not None and discount >= config.opportunities.min_discount_pct

    # SoloTodo: configurable threshold against normal_price (default 0.0 -> passthrough)
    min_st_discount = config.opportunities.solotodo_min_discount_pct
    if min_st_discount <= 0.0:
        return True
    discount = offer.discount_vs_normal_pct
    return discount is not None and discount >= min_st_discount


def offer_matches_config(offer: Offer, config: MonitorConfig) -> bool:
    """Apply availability, price range, refurbished, keyword, and opportunity filters."""
    if not offer.is_available:
        return False

    if not (config.price_range.min_clp <= offer.price_clp <= config.price_range.max_clp):
        return False

    if config.exclude_refurbished and (offer.is_refurbished or is_refurbished_title(offer.title)):
        return False

    normalized_title = normalize_text(offer.title)
    if any(normalize_text(kw) in normalized_title for kw in config.exclude_keywords if kw.strip()):
        return False

    if config.include_keywords:
        searchable = normalize_text(f"{offer.brand or ''} {offer.title}")
        matches_include = any(
            normalize_text(kw) in searchable for kw in config.include_keywords if kw.strip()
        )
        if not matches_include:
            return False

    return not (config.only_real_opportunities and not is_real_opportunity(offer, config))


def _rank_key(offer: Offer) -> tuple[int, float, int]:
    is_featured = int(
        offer.is_best_price
        or (
            offer.opportunity_state is not None
            and offer.opportunity_state.upper() == "OPPORTUNITY"
        )
    )
    best_discount = (
        offer.discount_vs_habitual_pct
        if offer.discount_vs_habitual_pct is not None
        else (offer.discount_vs_normal_pct or 0.0)
    )
    return (-is_featured, -best_discount, offer.price_clp)


def filter_and_rank_offers(offers: Iterable[Offer], config: MonitorConfig) -> list[Offer]:
    """Filter offers by declarative config, optionally keep 1 cheapest per model, and rank."""
    matched = [offer for offer in offers if offer_matches_config(offer, config)]
    if config.deduplicate_by_model:
        best_per_model: dict[str, Offer] = {}
        for offer in matched:
            key = offer.model_key
            existing = best_per_model.get(key)
            if existing is None or (offer.price_clp, _rank_key(offer)) < (
                existing.price_clp,
                _rank_key(existing),
            ):
                best_per_model[key] = offer
        matched = list(best_per_model.values())
    matched.sort(key=_rank_key)
    return matched
