from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, urlparse

from audifonos_tracker.config import MonitorConfig
from audifonos_tracker.http_client import ResilientHttpClient
from audifonos_tracker.models import Offer, validate_http_url
from audifonos_tracker.providers.base import ProviderError, is_refurbished_title

logger = logging.getLogger(__name__)

KNASTA_BASE = "https://knasta.cl"
HTML_HEADERS = {"Accept": "text/html,application/xhtml+xml"}
JSON_HEADERS = {"Accept": "application/json"}
_BUILD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class _NextDataParser(HTMLParser):
    """Stdlib HTML parser that extracts the JSON payload inside <script id="__NEXT_DATA__">."""

    def __init__(self) -> None:
        super().__init__()
        self._in_next_data = False
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "script":
            attr_map = dict(attrs)
            if attr_map.get("id") == "__NEXT_DATA__":
                self._in_next_data = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_next_data:
            self._in_next_data = False

    def handle_data(self, data: str) -> None:
        if self._in_next_data:
            self._chunks.append(data)

    @property
    def raw_json(self) -> str:
        return "".join(self._chunks).strip()


def extract_next_data(html: str) -> dict[str, Any]:
    parser = _NextDataParser()
    parser.feed(html)
    if not parser.raw_json:
        raise ProviderError("Knasta SSR HTML did not contain <script id='__NEXT_DATA__'>")
    try:
        parsed = json.loads(parser.raw_json)
    except json.JSONDecodeError as exc:
        raise ProviderError(f"Invalid JSON inside Knasta __NEXT_DATA__: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ProviderError("Knasta __NEXT_DATA__ payload is not a JSON object")
    return parsed


def sanitize_knasta_url(raw_url: str) -> str:
    """Return direct retail URL, unwrapping partner_url if /redirect ever appears."""
    url = raw_url.strip()
    parsed = urlparse(url)
    if parsed.path.startswith("/redirect"):
        partner_values = parse_qs(parsed.query).get("partner_url")
        if partner_values and partner_values[0]:
            return partner_values[0].strip()
    return url


def _positive_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = round(float(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


class KnastaProvider:
    """Fetches headphone offers from Knasta via dynamic Next.js buildId with SSR fallback."""

    name = "knasta"

    def __init__(self, client: ResilientHttpClient) -> None:
        self._client = client

    def _build_queries(self, config: MonitorConfig) -> list[str]:
        kn_cfg = config.providers.knasta
        base = kn_cfg.base_query.strip()
        if kn_cfg.search_per_keyword and config.include_keywords:
            queries: list[str] = []
            seen: set[str] = set()
            for kw in config.include_keywords:
                cleaned = kw.strip()
                if not cleaned:
                    continue
                combined = f"{base} {cleaned}".strip()
                key = combined.lower()
                if key not in seen:
                    seen.add(key)
                    queries.append(combined)
            if queries:
                return queries
        return [base]

    def _fetch_ssr_page(
        self,
        query: str,
        min_clp: int,
        max_clp: int,
        page: int,
    ) -> tuple[str | None, dict[str, Any]]:
        resp = self._client.get(
            f"{KNASTA_BASE}/results",
            params={
                "q": query,
                "min_price": str(min_clp),
                "max_price": str(max_clp),
                "page": str(page),
            },
            headers=HTML_HEADERS,
        )
        next_data = extract_next_data(resp.text)
        raw_build_id = next_data.get("buildId")
        build_id: str | None = None
        if isinstance(raw_build_id, str) and _BUILD_ID_RE.fullmatch(raw_build_id):
            build_id = raw_build_id
        elif raw_build_id is not None:
            logger.warning("Ignoring invalid Knasta buildId format; staying on SSR fallback")
        initial_data = (
            next_data.get("props", {}).get("pageProps", {}).get("initialData")
        )
        if not isinstance(initial_data, dict):
            raise ProviderError("Knasta __NEXT_DATA__ missing props.pageProps.initialData")
        return build_id, initial_data

    def _fetch_data_page(
        self,
        build_id: str,
        query: str,
        min_clp: int,
        max_clp: int,
        page: int,
    ) -> dict[str, Any] | None:
        resp = self._client.get(
            f"{KNASTA_BASE}/_next/data/{build_id}/es/results.json",
            params={
                "q": query,
                "min_price": str(min_clp),
                "max_price": str(max_clp),
                "page": str(page),
            },
            headers=JSON_HEADERS,
            allow_404=True,
        )
        if resp.status_code == 404:
            logger.info(
                "Knasta buildId %s returned 404 on page %d; falling back to SSR",
                build_id,
                page,
            )
            return None
        try:
            payload = resp.json()
        except ValueError:
            logger.warning(
                "Knasta results.json returned non-JSON on page %d; falling back to SSR",
                page,
            )
            return None
        initial_data = (
            payload.get("pageProps", {}).get("initialData") if isinstance(payload, dict) else None
        )
        return initial_data if isinstance(initial_data, dict) else None

    def _parse_product(self, item: dict[str, Any], observed_at: datetime) -> Offer | None:
        product_id = item.get("product_id") or item.get("kid")
        retail = item.get("retail")
        title = item.get("title")
        raw_url = item.get("url")
        if not product_id or not retail or not title or not raw_url:
            return None

        current_price = _positive_int(item.get("current_price"))
        card_price = _positive_int(item.get("price_card"))
        internet_price = _positive_int(item.get("price_internet"))
        candidates = [p for p in (current_price, card_price) if p is not None]
        if not candidates:
            return None
        effective_price = min(candidates)

        descriptive = item.get("descriptive") if isinstance(item.get("descriptive"), dict) else {}
        habitual_price = _positive_int(descriptive.get("habitual_price"))
        state = descriptive.get("state")

        try:
            clean_url = validate_http_url(sanitize_knasta_url(str(raw_url)))
        except ValueError:
            return None

        store_id = str(retail).strip().lower()
        store_name = str(item.get("retail_label") or retail).strip()
        brand = str(item["brand"]).strip() if item.get("brand") else None

        return Offer(
            provider="knasta",
            product_id=str(product_id),
            store_id=store_id,
            store_name=store_name,
            title=str(title).strip(),
            brand=brand,
            price_clp=effective_price,
            normal_price_clp=internet_price,
            card_price_clp=card_price,
            habitual_price_clp=habitual_price,
            url=clean_url,
            is_available=True,
            is_refurbished=is_refurbished_title(str(title)),
            is_best_price=bool(item.get("is_best_price")),
            opportunity_state=str(state) if state else None,
            observed_at=observed_at,
        )

    def fetch_offers(self, config: MonitorConfig) -> list[Offer]:
        kn_cfg = config.providers.knasta
        min_clp = config.price_range.min_clp
        max_clp = config.price_range.max_clp
        observed_at = datetime.now(UTC)

        best_by_key: dict[str, Offer] = {}
        build_id: str | None = None

        for query in self._build_queries(config):
            if build_id is None:
                build_id, page1_data = self._fetch_ssr_page(query, min_clp, max_clp, page=1)
            else:
                page1_data = self._fetch_data_page(build_id, query, min_clp, max_clp, page=1)
                if page1_data is None:
                    build_id, page1_data = self._fetch_ssr_page(query, min_clp, max_clp, page=1)

            pages_data = [page1_data]
            total_pages = int(page1_data.get("total_pages") or 1)
            last_page = min(kn_cfg.max_pages, total_pages)

            for page in range(2, last_page + 1):
                page_data: dict[str, Any] | None = None
                if build_id is not None:
                    page_data = self._fetch_data_page(build_id, query, min_clp, max_clp, page=page)
                if page_data is None:
                    build_id, page_data = self._fetch_ssr_page(query, min_clp, max_clp, page=page)
                pages_data.append(page_data)

            for data in pages_data:
                for raw_item in data.get("products", []):
                    if not isinstance(raw_item, dict):
                        continue
                    offer = self._parse_product(raw_item, observed_at)
                    if offer is None:
                        continue
                    existing = best_by_key.get(offer.dedup_key)
                    if existing is None or offer.price_clp < existing.price_clp:
                        best_by_key[offer.dedup_key] = offer

        return list(best_by_key.values())
