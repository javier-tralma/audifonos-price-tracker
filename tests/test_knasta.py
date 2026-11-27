from __future__ import annotations

import json

import httpx

from audifonos_tracker.config import (
    HttpConfig,
    KnastaProviderConfig,
    MonitorConfig,
    ProvidersConfig,
)
from audifonos_tracker.http_client import ResilientHttpClient
from audifonos_tracker.providers.knasta import KnastaProvider

BUILD_ID = "c8f42da072aecfd64894bcced2c2f53cd6847ded"
NEW_BUILD_ID = "9999999999999999999999999999999999999999"

KNASTA_PAGE1_DATA = {
    "q": "audifonos",
    "count": 64,
    "page": 1,
    "page_size": 32,
    "total_pages": 2,
    "products": [
        {
            "kid": "falabella#80746921",
            "product_id": "80746921",
            "retail": "falabella",
            "retail_label": "Falabella",
            "title": "Audífonos Open-ear Clip 2 Pro Pink Rosa",
            "brand": "Honor",
            "url": "https://www.falabella.com/falabella-cl/product/80746920/audifonos-open-ear-clip-2-pro-pink-honor/80746921",
            "current_price": 57990,
            "price_internet": 59990,
            "price_card": 57990,
            "last_variation_price": 59990,
            "percent": -3,
            "current_day": "27-11-2026",
            "is_best_price": True,
            "descriptive": {
                "state": "OPPORTUNITY",
                "habitual_price": 66990,
                "historical_median": 66990,
            },
        }
    ],
}

KNASTA_PAGE2_DATA = {
    "q": "audifonos",
    "count": 64,
    "page": 2,
    "page_size": 32,
    "total_pages": 2,
    "products": [
        {
            "kid": "paris#777462999",
            "product_id": "777462999",
            "retail": "paris",
            "retail_label": "Paris",
            "title": "Audífonos Sony WH-1000XM4 Negro",
            "brand": "Sony",
            "url": (
                "/redirect/paris/777462999/"
                "?partner_url=https%3A%2F%2Fwww.paris.cl%2Fsony-xm4-777462999.html"
            ),
            "current_price": 139990,
            "price_internet": None,
            "price_card": None,
            "is_best_price": False,
            "descriptive": {
                "state": "REGULAR",
                "habitual_price": 189990,
            },
        },
        {
            "kid": "ripley#555",
            "product_id": "555",
            "retail": "ripley",
            "retail_label": "Ripley",
            "title": "Audífonos Sony WH-CH720N Reacondicionado",
            "brand": "Sony",
            "url": "https://simple.ripley.cl/sony-720n-reacondicionado",
            "current_price": 49990,
            "price_internet": None,
            "price_card": None,
            "is_best_price": False,
            "descriptive": {"state": "OPPORTUNITY", "habitual_price": 79990},
        },
    ],
}


def _ssr_html(build_id: str, initial_data: dict) -> str:
    payload = {"buildId": build_id, "props": {"pageProps": {"initialData": initial_data}}}
    return (
        "<!doctype html><html><head></head><body>"
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script>'
        "</body></html>"
    )


def test_knasta_extracts_build_id_paginates_results_json_and_sanitizes_redirect() -> None:
    requested_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        assert not request.url.path.startswith("/redirect")

        if request.url.path == "/results" and request.url.params.get("page", "1") == "1":
            return httpx.Response(200, text=_ssr_html(BUILD_ID, KNASTA_PAGE1_DATA))
        if request.url.path == f"/_next/data/{BUILD_ID}/es/results.json":
            assert request.url.params["page"] == "2"
            assert request.url.params["min_price"] == "20000"
            assert request.url.params["max_price"] == "150000"
            return httpx.Response(
                200,
                json={"pageProps": {"initialData": KNASTA_PAGE2_DATA}, "__N_SSP": True},
            )
        raise AssertionError(f"Unexpected URL: {request.url}")

    config = MonitorConfig(
        include_keywords=[],
        http=HttpConfig(max_retries=0, request_delay_seconds=0.0),
        providers=ProvidersConfig(knasta=KnastaProviderConfig(max_pages=2)),
    )

    with ResilientHttpClient(
        config.http,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client:
        offers = KnastaProvider(client).fetch_offers(config)

    assert len(offers) == 3
    by_id = {o.product_id: o for o in offers}

    honor = by_id["80746921"]
    assert honor.provider == "knasta"
    assert honor.store_name == "Falabella"
    assert honor.price_clp == 57990
    assert honor.card_price_clp == 57990
    assert honor.normal_price_clp == 59990
    assert honor.habitual_price_clp == 66990
    assert honor.is_best_price is True
    assert honor.opportunity_state == "OPPORTUNITY"
    assert honor.url.startswith("https://www.falabella.com/")

    sony = by_id["777462999"]
    assert sony.price_clp == 139990
    assert sony.card_price_clp is None
    # Redirect partner_url decoded without ever hitting /redirect
    assert sony.url == "https://www.paris.cl/sony-xm4-777462999.html"

    refurb = by_id["555"]
    assert refurb.is_refurbished is True


def test_knasta_falls_back_to_ssr_when_build_id_changes_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/results" and request.url.params.get("page", "1") == "1":
            return httpx.Response(200, text=_ssr_html(BUILD_ID, KNASTA_PAGE1_DATA))
        if request.url.path == f"/_next/data/{BUILD_ID}/es/results.json":
            return httpx.Response(404, text="Not Found")
        if request.url.path == "/results" and request.url.params.get("page") == "2":
            return httpx.Response(200, text=_ssr_html(NEW_BUILD_ID, KNASTA_PAGE2_DATA))
        raise AssertionError(f"Unexpected URL: {request.url}")

    config = MonitorConfig(
        include_keywords=[],
        http=HttpConfig(max_retries=0, request_delay_seconds=0.0),
        providers=ProvidersConfig(knasta=KnastaProviderConfig(max_pages=2)),
    )

    with ResilientHttpClient(
        config.http,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client:
        offers = KnastaProvider(client).fetch_offers(config)

    assert len(offers) == 3
    assert {o.product_id for o in offers} == {"80746921", "777462999", "555"}


def test_knasta_searches_per_keyword_and_deduplicates_results() -> None:
    seen_requests: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        q = request.url.params["q"]
        seen_requests.append((request.url.path, q))
        data = {
            "q": q,
            "count": 1,
            "page": 1,
            "page_size": 32,
            "total_pages": 1,
            "products": [KNASTA_PAGE1_DATA["products"][0]],
        }
        if request.url.path == f"/_next/data/{BUILD_ID}/es/results.json":
            return httpx.Response(200, json={"pageProps": {"initialData": data}, "__N_SSP": True})
        return httpx.Response(200, text=_ssr_html(BUILD_ID, data))

    config = MonitorConfig(
        include_keywords=["sony", "soundcore"],
        http=HttpConfig(max_retries=0, request_delay_seconds=0.0),
        providers=ProvidersConfig(
            knasta=KnastaProviderConfig(search_per_keyword=True, max_pages=1)
        ),
    )

    with ResilientHttpClient(
        config.http,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client:
        offers = KnastaProvider(client).fetch_offers(config)

    assert seen_requests == [
        ("/results", "audifonos sony"),
        (f"/_next/data/{BUILD_ID}/es/results.json", "audifonos soundcore"),
    ]
    assert len(offers) == 1


def test_knasta_rejects_malicious_build_id_and_preserves_encoded_partner_url() -> None:
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path == "/results" and request.url.params.get("page") == "1":
            return httpx.Response(200, text=_ssr_html("../../redirect/evil", KNASTA_PAGE1_DATA))
        if request.url.path == "/results" and request.url.params.get("page") == "2":
            page2 = {
                **KNASTA_PAGE2_DATA,
                "products": [
                    {
                        **KNASTA_PAGE2_DATA["products"][0],
                        "url": (
                            "/redirect/paris/777462999/"
                            "?partner_url=https%3A%2F%2Fwww.paris.cl%2Fitem%3Fa%3D1%26b%3D2%25263"
                        ),
                    },
                    {
                        **KNASTA_PAGE2_DATA["products"][1],
                        "url": "tg://resolve?domain=bad",
                    },
                ],
            }
            return httpx.Response(200, text=_ssr_html("../../redirect/evil", page2))
        raise AssertionError(f"Unexpected URL: {request.url}")

    config = MonitorConfig(
        include_keywords=[],
        http=HttpConfig(max_retries=0, request_delay_seconds=0.0),
        providers=ProvidersConfig(knasta=KnastaProviderConfig(max_pages=2)),
    )

    with ResilientHttpClient(
        config.http,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    ) as client:
        offers = KnastaProvider(client).fetch_offers(config)

    # Never requested /_next/data/ with traversal buildId
    assert seen_paths == ["/results", "/results"]
    by_id = {o.product_id: o for o in offers}
    # Encoded %26 inside partner_url was NOT double-decoded
    assert by_id["777462999"].url == "https://www.paris.cl/item?a=1&b=2%263"
    # tg:// item rejected safely
    assert "555" not in by_id
