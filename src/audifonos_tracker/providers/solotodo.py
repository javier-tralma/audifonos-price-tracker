from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from audifonos_tracker.config import MonitorConfig
from audifonos_tracker.http_client import ResilientHttpClient
from audifonos_tracker.models import Offer, validate_http_url
from audifonos_tracker.providers.base import ProviderError, is_refurbished_title, normalize_text

logger = logging.getLogger(__name__)

SOLOTODO_API_BASE = "https://api.solotodo.com"
SOLOTODO_WEB_BASE = "https://www.solotodo.cl"
NEW_CONDITION_URI = "https://schema.org/NewCondition"
JSON_HEADERS = {"Accept": "application/json"}


def _parse_clp(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        value = round(Decimal(str(raw)))
    except (InvalidOperation, ValueError):
        return None
    return value if value > 0 else None


def _extract_store_id(entity: dict[str, Any]) -> int | None:
    store_id = entity.get("store_id")
    if isinstance(store_id, int):
        return store_id
    store_url = entity.get("store")
    if isinstance(store_url, str):
        parts = [p for p in store_url.rstrip("/").split("/") if p]
        if parts and parts[-1].isdigit():
            return int(parts[-1])
    return None


def _matches_prefilter(text: str, include_keywords: list[str], exclude_keywords: list[str]) -> bool:
    normalized = normalize_text(text)
    if any(normalize_text(kw) in normalized for kw in exclude_keywords if kw.strip()):
        return False
    if include_keywords:
        return any(normalize_text(kw) in normalized for kw in include_keywords if kw.strip())
    return True


class SoloTodoProvider:
    """Fetches headphone offers from SoloTodo's public REST API."""

    name = "solotodo"

    def __init__(self, client: ResilientHttpClient) -> None:
        self._client = client

    def _fetch_clp_exchange_rate(self, clp_currency_id: int = 1) -> Decimal:
        resp = self._client.get(f"{SOLOTODO_API_BASE}/currencies/", headers=JSON_HEADERS)
        data = resp.json()
        currencies = data.get("results", data) if isinstance(data, dict) else data
        if not isinstance(currencies, list):
            raise ProviderError("Unexpected /currencies/ payload from SoloTodo")

        for item in currencies:
            if not isinstance(item, dict):
                continue
            if item.get("id") == clp_currency_id or item.get("iso_code") == "CLP":
                raw_rate = item.get("exchange_rate")
                try:
                    rate = Decimal(str(raw_rate))
                except (InvalidOperation, ValueError) as exc:
                    raise ProviderError(f"Invalid CLP exchange_rate: {raw_rate!r}") from exc
                if rate <= 0:
                    raise ProviderError(f"Non-positive CLP exchange_rate: {rate}")
                return rate
        raise ProviderError("CLP currency not found in SoloTodo /currencies/ response")

    def _fetch_stores(self, country_id: int) -> dict[int, str]:
        resp = self._client.get(
            f"{SOLOTODO_API_BASE}/stores/",
            params={"countries": str(country_id)},
            headers=JSON_HEADERS,
        )
        data = resp.json()
        stores = data.get("results", data) if isinstance(data, dict) else data
        if not isinstance(stores, list):
            raise ProviderError("Unexpected /stores/ payload from SoloTodo")

        mapping: dict[int, str] = {}
        for item in stores:
            if isinstance(item, dict) and isinstance(item.get("id"), int) and item.get("name"):
                mapping[item["id"]] = str(item["name"])
        return mapping

    def _browse_candidate_products(
        self,
        config: MonitorConfig,
        clp_rate: Decimal,
    ) -> dict[int, dict[str, Any]]:
        st_cfg = config.providers.solotodo
        usd_min_raw = (Decimal(config.price_range.min_clp) / clp_rate) * Decimal("0.98")
        usd_min = max(0.0, float(usd_min_raw))
        usd_max = float((Decimal(config.price_range.max_clp) / clp_rate) * Decimal("1.02"))

        candidates: dict[int, dict[str, Any]] = {}
        for page in range(1, st_cfg.max_pages + 1):
            browse_params = {
                "countries": str(st_cfg.country_id),
                "page": str(page),
                "page_size": str(st_cfg.page_size),
                "offer_price_usd_min": f"{usd_min:.4f}",
                "offer_price_usd_max": f"{usd_max:.4f}",
                "exclude_refurbished": str(config.exclude_refurbished).lower(),
                **st_cfg.extra_params,
            }
            resp = self._client.get(
                f"{SOLOTODO_API_BASE}/categories/{st_cfg.category_id}/browse/",
                params=browse_params,
                headers=JSON_HEADERS,
            )
            payload = resp.json()
            buckets = payload.get("results", []) if isinstance(payload, dict) else []
            if not buckets:
                break

            for bucket in buckets:
                for entry in bucket.get("product_entries", []):
                    product = entry.get("product") or {}
                    pid = product.get("id")
                    name = product.get("name")
                    if not isinstance(pid, int) or not name:
                        continue
                    brand_obj = product.get("brand") or {}
                    brand_name = brand_obj.get("name") if isinstance(brand_obj, dict) else None
                    searchable = f"{brand_name or ''} {name}"
                    if not _matches_prefilter(
                        searchable,
                        config.include_keywords,
                        config.exclude_keywords,
                    ):
                        continue
                    candidates[pid] = {
                        "id": pid,
                        "name": str(name),
                        "brand": str(brand_name) if brand_name else None,
                        "slug": str(product.get("slug") or ""),
                    }

            total_count = payload.get("count") if isinstance(payload, dict) else None
            if isinstance(total_count, int) and page * st_cfg.page_size >= total_count:
                break

        return candidates

    def fetch_offers(self, config: MonitorConfig) -> list[Offer]:
        st_cfg = config.providers.solotodo
        clp_rate = self._fetch_clp_exchange_rate()
        stores = self._fetch_stores(st_cfg.country_id)
        candidates = self._browse_candidate_products(config, clp_rate)
        if not candidates:
            logger.info("SoloTodo browse returned 0 matching candidate products")
            return []

        product_ids = list(candidates.keys())
        observed_at = datetime.now(UTC)
        best_by_key: dict[str, tuple[tuple[int, int, int, int], Offer]] = {}

        batch_size = st_cfg.entities_batch_size
        for start in range(0, len(product_ids), batch_size):
            chunk = product_ids[start : start + batch_size]
            params = [("ids", str(pid)) for pid in chunk] + [
                ("countries", str(st_cfg.country_id))
            ]
            resp = self._client.get(
                f"{SOLOTODO_API_BASE}/products/available_entities/",
                params=params,
                headers=JSON_HEADERS,
            )
            payload = resp.json()
            results = payload.get("results", []) if isinstance(payload, dict) else []

            for item in results:
                product_info = item.get("product") or {}
                pid = product_info.get("id")
                if not isinstance(pid, int):
                    continue
                meta = candidates.get(pid, {})
                title = str(meta.get("name") or product_info.get("name") or f"Producto {pid}")
                brand = meta.get("brand")
                slug = meta.get("slug", "")
                fallback_url = (
                    f"{SOLOTODO_WEB_BASE}/products/{pid}-{slug}"
                    if slug
                    else f"{SOLOTODO_WEB_BASE}/products/{pid}"
                )

                for entity in item.get("entities", []):
                    if not isinstance(entity, dict):
                        continue
                    if not entity.get("is_visible", True):
                        continue
                    if entity.get("currency_id") not in (None, 1):
                        continue
                    registry = entity.get("active_registry")
                    if not isinstance(registry, dict) or not registry.get("is_available"):
                        continue

                    offer_price = _parse_clp(registry.get("offer_price"))
                    normal_price = _parse_clp(registry.get("normal_price"))
                    if offer_price is None:
                        continue

                    store_id = _extract_store_id(entity)
                    if store_id is None:
                        continue
                    store_name = stores.get(store_id, f"Tienda #{store_id}")
                    condition = entity.get("condition")
                    entity_name = str(entity.get("name") or "")
                    is_refurbished = (
                        condition != NEW_CONDITION_URI
                        or is_refurbished_title(title)
                        or is_refurbished_title(entity_name)
                    )
                    raw_external = str(entity.get("external_url") or "")
                    try:
                        external_url = validate_http_url(raw_external)
                    except ValueError:
                        external_url = validate_http_url(fallback_url)

                    has_card_discount = normal_price is not None and offer_price < normal_price
                    offer = Offer(
                        provider="solotodo",
                        product_id=str(pid),
                        store_id=str(store_id),
                        store_name=store_name,
                        title=title,
                        brand=brand,
                        price_clp=offer_price,
                        normal_price_clp=normal_price,
                        card_price_clp=offer_price if has_card_discount else None,
                        habitual_price_clp=None,
                        url=external_url,
                        is_available=True,
                        is_refurbished=is_refurbished,
                        observed_at=observed_at,
                    )

                    normalized_entity = normalize_text(entity_name)
                    entity_excluded = any(
                        normalize_text(kw) in normalized_entity
                        for kw in config.exclude_keywords
                        if kw.strip()
                    )
                    refurb_penalty = int(config.exclude_refurbished and offer.is_refurbished)
                    in_range = (
                        config.price_range.min_clp <= offer.price_clp <= config.price_range.max_clp
                    )
                    range_penalty = int(not in_range)
                    preference_key = (
                        refurb_penalty,
                        int(entity_excluded),
                        range_penalty,
                        offer.price_clp,
                    )

                    existing = best_by_key.get(offer.dedup_key)
                    if existing is None or preference_key < existing[0]:
                        best_by_key[offer.dedup_key] = (preference_key, offer)

        return [offer for _, offer in best_by_key.values()]
