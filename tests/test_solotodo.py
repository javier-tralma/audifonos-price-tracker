from __future__ import annotations

import httpx
import pytest

from audifonos_tracker.config import HttpConfig, MonitorConfig
from audifonos_tracker.http_client import ResilientHttpClient
from audifonos_tracker.providers.base import ProviderBlockedError
from audifonos_tracker.providers.solotodo import SoloTodoProvider

CURRENCIES_PAYLOAD = [
    {"id": 1, "name": "Peso chileno", "iso_code": "CLP", "exchange_rate": "1041.07"},
    {"id": 4, "name": "Dólar", "iso_code": "USD", "exchange_rate": "1.00"},
]

STORES_PAYLOAD = [
    {"id": 18, "name": "Ripley", "url": "https://simple.ripley.cl/"},
    {"id": 43, "name": "MacOnline", "url": "https://www.maconline.com/"},
]

BROWSE_PAYLOAD = {
    "count": 3,
    "results": [
        {
            "bucket": "1258999",
            "product_entries": [
                {
                    "product": {
                        "id": 90153,
                        "name": "Razer BlackShark V2 X (RZ04-03240100-R3U1)",
                        "brand": {"id": 657, "name": "Razer"},
                        "category_id": 50,
                        "slug": "razer-blackshark-v2-x-rz04-03240100-r3u1",
                        "picture_url": "https://media.solotodo.com/media/products/1258999.jpg",
                    },
                    "metadata": {
                        "score": 106.0,
                        "prices_per_currency": [
                            {
                                "currency": 1,
                                "currency_id": 1,
                                "normal_price": "31395.0",
                                "offer_price": "29900.0",
                            }
                        ],
                        "normal_price_usd": "30.25",
                        "offer_price_usd": "28.81",
                    },
                },
                {
                    "product": {
                        "id": 355272,
                        "name": "Apple AirPods Pro 3 (MFHP4AM/A)",
                        "brand": {"id": 10, "name": "Apple"},
                        "category_id": 50,
                        "slug": "apple-airpods-pro-3-mfhp4ama",
                    },
                    "metadata": {
                        "score": 200.0,
                        "prices_per_currency": [
                            {
                                "currency": 1,
                                "currency_id": 1,
                                "normal_price": "249990.0",
                                "offer_price": "219990.0",
                            }
                        ],
                    },
                },
                {
                    "product": {
                        "id": 999999,
                        "name": "Funda Silicona AirPods Pro",
                        "brand": {"id": 99, "name": "Genérica"},
                        "category_id": 50,
                        "slug": "funda-silicona-airpods-pro",
                    },
                    "metadata": {},
                },
            ],
        }
    ],
}

AVAILABLE_ENTITIES_PAYLOAD = {
    "count": 2,
    "results": [
        {
            "product": {"id": 355272, "name": "Apple AirPods Pro 3 (MFHP4AM/A)"},
            "entities": [
                {
                    "id": 2135831,
                    "name": "AIRPODS PRO 3 (Blanco)",
                    "store_id": 18,
                    "sku": "2000408336167P",
                    "external_url": "https://simple.ripley.cl/airpods-pro-3-2000408336167p",
                    "condition": "https://schema.org/NewCondition",
                    "is_visible": True,
                    "currency_id": 1,
                    "active_registry": {
                        "id": 588132068,
                        "timestamp": "2026-11-27T15:04:12.758085Z",
                        "is_available": True,
                        "normal_price": "249990.00",
                        "offer_price": "219990.00",
                        "cell_monthly_payment": None,
                    },
                },
                {
                    "id": 2135832,
                    "name": "AIRPODS PRO 3 (Negro)",
                    "store_id": 18,
                    "sku": "2000408336168P",
                    "external_url": "https://simple.ripley.cl/airpods-pro-3-negro",
                    "condition": "https://schema.org/NewCondition",
                    "is_visible": True,
                    "currency_id": 1,
                    "active_registry": {
                        "id": 588132069,
                        "timestamp": "2026-11-27T15:04:12.758085Z",
                        "is_available": True,
                        "normal_price": "249990.00",
                        "offer_price": "229990.00",
                        "cell_monthly_payment": None,
                    },
                },
                {
                    "id": 2135833,
                    "name": "AIRPODS PRO 3 Seminuevo",
                    "store_id": 43,
                    "sku": "REF-1",
                    "external_url": "https://www.maconline.com/airpods-pro-3-refurb",
                    "condition": "https://schema.org/RefurbishedCondition",
                    "is_visible": True,
                    "currency_id": 1,
                    "active_registry": {
                        "id": 588132070,
                        "timestamp": "2026-11-27T15:04:12.758085Z",
                        "is_available": True,
                        "normal_price": "199990.00",
                        "offer_price": "179990.00",
                    },
                },
                {
                    "id": 2135834,
                    "name": "AIRPODS PRO 3 Agotado",
                    "store_id": 43,
                    "sku": "OOS-1",
                    "external_url": "https://www.maconline.com/airpods-pro-3-oos",
                    "condition": "https://schema.org/NewCondition",
                    "is_visible": True,
                    "currency_id": 1,
                    "active_registry": {
                        "id": 588132071,
                        "timestamp": "2026-11-27T15:04:12.758085Z",
                        "is_available": False,
                        "normal_price": "209990.00",
                        "offer_price": "199990.00",
                    },
                },
            ],
        }
    ],
}


def test_solotodo_fetches_currencies_stores_browse_and_entities_in_batch() -> None:
    recorded_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded_urls.append(str(request.url))
        path = request.url.path
        if path == "/currencies/":
            return httpx.Response(200, json=CURRENCIES_PAYLOAD)
        if path == "/stores/":
            return httpx.Response(200, json=STORES_PAYLOAD)
        if path == "/categories/50/browse/":
            assert request.url.params["countries"] == "1"
            assert request.url.params["exclude_refurbished"] == "true"
            usd_min = float(request.url.params["offer_price_usd_min"])
            usd_max = float(request.url.params["offer_price_usd_max"])
            assert 18.0 < usd_min < 20.0  # 20000 / 1041.07 with small margin
            assert 235.0 < usd_max < 250.0  # 250000 / 1041.07 with small margin
            return httpx.Response(200, json=BROWSE_PAYLOAD)
        if path == "/products/available_entities/":
            ids = request.url.params.get_list("ids")
            # Prefilter excludes Razer (doesn't match include_keywords) and Funda (exclude_keywords)
            assert ids == ["355272"]
            assert request.url.params["countries"] == "1"
            return httpx.Response(200, json=AVAILABLE_ENTITIES_PAYLOAD)
        raise AssertionError(f"Unexpected URL: {request.url}")

    config = MonitorConfig(
        price_range={"min_clp": 20000, "max_clp": 250000},
        include_keywords=["airpods"],
        exclude_keywords=["funda"],
        exclude_refurbished=True,
        http=HttpConfig(max_retries=0, request_delay_seconds=0.0),
    )

    with ResilientHttpClient(
        config.http,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client:
        offers = SoloTodoProvider(client).fetch_offers(config)

    # Expects 2 offers: cheapest NewCondition at Ripley (219990, deduped against 229990)
    # and the RefurbishedCondition at MacOnline (flagged is_refurbished=True); OOS entity skipped
    assert len(offers) == 2

    by_store = {o.store_id: o for o in offers}
    ripley = by_store["18"]
    assert ripley.provider == "solotodo"
    assert ripley.product_id == "355272"
    assert ripley.store_name == "Ripley"
    assert ripley.price_clp == 219990
    assert ripley.normal_price_clp == 249990
    assert ripley.url == "https://simple.ripley.cl/airpods-pro-3-2000408336167p"
    assert ripley.is_available is True
    assert ripley.is_refurbished is False

    maconline = by_store["43"]
    assert maconline.store_name == "MacOnline"
    assert maconline.price_clp == 179990
    assert maconline.is_refurbished is True


def test_solotodo_propagates_cloudflare_block_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            headers={"server": "cloudflare"},
            text="Error 1010",
        )

    config = MonitorConfig(http=HttpConfig(max_retries=0, request_delay_seconds=0.0))
    with ResilientHttpClient(
        config.http,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client, pytest.raises(ProviderBlockedError):
        SoloTodoProvider(client).fetch_offers(config)


def test_solotodo_new_entity_beats_cheaper_refurbished_and_sanitizes_url() -> None:
    entities_payload = {
        "count": 1,
        "results": [
            {
                "product": {"id": 355272, "name": "Apple AirPods Pro 3"},
                "entities": [
                    {
                        "id": 1,
                        "name": "AIRPODS PRO 3 Reacondicionado",
                        "store_id": 18,
                        "external_url": "https://simple.ripley.cl/refurb",
                        "condition": "https://schema.org/RefurbishedCondition",
                        "is_visible": True,
                        "currency_id": 1,
                        "active_registry": {
                            "is_available": True,
                            "normal_price": "150000",
                            "offer_price": "120000",
                        },
                    },
                    {
                        "id": 2,
                        "name": "AIRPODS PRO 3 Nuevo",
                        "store_id": 18,
                        "external_url": "tg://resolve?domain=evil",
                        "condition": "https://schema.org/NewCondition",
                        "is_visible": True,
                        "currency_id": 1,
                        "active_registry": {
                            "is_available": True,
                            "normal_price": "249990",
                            "offer_price": "219990",
                        },
                    },
                ],
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/currencies/":
            return httpx.Response(200, json=CURRENCIES_PAYLOAD)
        if request.url.path == "/stores/":
            return httpx.Response(200, json=STORES_PAYLOAD)
        if request.url.path == "/categories/50/browse/":
            return httpx.Response(200, json=BROWSE_PAYLOAD)
        if request.url.path == "/products/available_entities/":
            return httpx.Response(200, json=entities_payload)
        raise AssertionError(f"Unexpected URL: {request.url}")

    config = MonitorConfig(
        price_range={"min_clp": 20000, "max_clp": 250000},
        include_keywords=["airpods"],
        exclude_keywords=["funda"],
        exclude_refurbished=True,
        http=HttpConfig(max_retries=0, request_delay_seconds=0.0),
    )

    with ResilientHttpClient(
        config.http,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client:
        offers = SoloTodoProvider(client).fetch_offers(config)

    assert len(offers) == 1
    assert offers[0].is_refurbished is False
    assert offers[0].price_clp == 219990
    assert offers[0].url == "https://www.solotodo.cl/products/355272-apple-airpods-pro-3-mfhp4ama"


def test_solotodo_forwards_extra_browse_params() -> None:
    seen_params: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/currencies/":
            return httpx.Response(200, json=CURRENCIES_PAYLOAD)
        if request.url.path == "/stores/":
            return httpx.Response(200, json=STORES_PAYLOAD)
        if request.url.path == "/categories/25/browse/":
            seen_params.update(dict(request.url.params))
            return httpx.Response(200, json={"count": 0, "results": []})
        raise AssertionError(f"Unexpected URL: {request.url}")

    config = MonitorConfig(
        http=HttpConfig(max_retries=0, request_delay_seconds=0.0),
        providers={
            "solotodo": {
                "category_id": 25,
                "extra_params": {"mmc_categories": "504823"},
            }
        },
    )

    with ResilientHttpClient(
        config.http,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client:
        offers = SoloTodoProvider(client).fetch_offers(config)

    assert offers == []
    assert seen_params["mmc_categories"] == "504823"
