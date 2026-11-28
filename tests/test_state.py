from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from audifonos_tracker.models import Offer
from audifonos_tracker.state import SeenItem, StateStore

NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)


def _offer(product_id: str = "80746921", price_clp: int = 57990) -> Offer:
    return Offer(
        provider="knasta",
        product_id=product_id,
        store_id="falabella",
        store_name="Falabella",
        title="Audífonos Open-ear Clip 2 Pro",
        price_clp=price_clp,
        url="https://www.falabella.com/item",
        observed_at=NOW,
    )


def test_state_load_missing_file_starts_empty(tmp_path: Path) -> None:
    store = StateStore.load(tmp_path / "missing.json")
    assert store.items == {}
    assert store.dirty is False


def test_state_evaluates_new_same_small_drop_and_significant_drop(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "seen.json")
    store.items["knasta:falabella:seen_same"] = SeenItem(
        provider="knasta",
        product_id="seen_same",
        store_id="falabella",
        store_name="Falabella",
        title="Model A",
        last_notified_price_clp=100000,
        lowest_seen_price_clp=100000,
        last_notified_at=NOW - timedelta(hours=2),
        last_seen_at=NOW - timedelta(hours=2),
        url="https://example.com/a",
    )
    store.items["knasta:falabella:small_drop"] = SeenItem(
        provider="knasta",
        product_id="small_drop",
        store_id="falabella",
        store_name="Falabella",
        title="Model B",
        last_notified_price_clp=100000,
        lowest_seen_price_clp=100000,
        last_notified_at=NOW - timedelta(hours=2),
        last_seen_at=NOW - timedelta(hours=2),
        url="https://example.com/b",
    )
    store.items["knasta:falabella:big_drop"] = SeenItem(
        provider="knasta",
        product_id="big_drop",
        store_id="falabella",
        store_name="Falabella",
        title="Model C",
        last_notified_price_clp=100000,
        lowest_seen_price_clp=100000,
        last_notified_at=NOW - timedelta(hours=2),
        last_seen_at=NOW - timedelta(hours=2),
        url="https://example.com/c",
    )

    offers = [
        _offer("brand_new", 60000),
        _offer("seen_same", 100000),
        _offer("small_drop", 95100),  # 4.9% drop -> skip
        _offer("big_drop", 95000),  # 5.0% drop -> notify
    ]

    candidates = store.evaluate_alerts(offers, min_price_drop_pct=5.0)
    assert [(c.offer.product_id, c.reason) for c in candidates] == [
        ("brand_new", "new"),
        ("big_drop", "price_drop"),
    ]
    assert candidates[1].previous_price_clp == 100000
    assert candidates[1].drop_pct == pytest.approx(5.0)


def test_state_saves_atomically_only_when_dirty_and_prunes_old_items(tmp_path: Path) -> None:
    state_path = tmp_path / "state" / "seen.json"
    store = StateStore.load(state_path)

    # Saving when clean does not even create the file
    assert store.save() is False
    assert not state_path.exists()

    offer = _offer("p1", 57990)
    store.record_notified(offer, now=NOW)
    store.items["knasta:falabella:stale"] = SeenItem(
        provider="knasta",
        product_id="stale",
        store_id="falabella",
        store_name="Falabella",
        title="Old model",
        last_notified_price_clp=50000,
        lowest_seen_price_clp=50000,
        last_notified_at=NOW - timedelta(days=90),
        last_seen_at=NOW - timedelta(days=90),
        url="https://example.com/old",
    )
    pruned = store.prune(prune_after_days=60, now=NOW)
    assert pruned == 1

    assert store.save(now=NOW) is True
    assert state_path.exists()

    raw = json.loads(state_path.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 1
    assert list(raw["items"].keys()) == ["knasta:falabella:p1"]
    assert raw["items"]["knasta:falabella:p1"]["last_notified_price_clp"] == 57990

    reloaded = StateStore.load(state_path)
    assert "knasta:falabella:p1" in reloaded.items
    assert reloaded.items["knasta:falabella:p1"].lowest_seen_price_clp == 57990


def test_state_touch_seen_prevents_pruning_active_offers(tmp_path: Path) -> None:
    state_path = tmp_path / "seen.json"
    store = StateStore(state_path)
    offer = _offer("active_item", 60000)
    old_ts = NOW - timedelta(days=59)
    store.record_notified(offer, now=old_ts)
    store.save(now=old_ts)

    reloaded = StateStore.load(state_path)
    later = NOW + timedelta(days=2)  # 61 days since initial alert
    touched = reloaded.touch_seen([offer], now=later)
    assert touched == 1
    assert reloaded.dirty is True

    pruned = reloaded.prune(prune_after_days=60, now=later)
    assert pruned == 0
    assert "knasta:falabella:active_item" in reloaded.items


def test_state_deduplicates_across_stores_and_colors_by_model_including_legacy_entries(
    tmp_path: Path,
) -> None:
    store = StateStore(tmp_path / "seen.json")
    # Simulate an existing legacy per-store entry already in state/seen.json
    store.items["solotodo:18:100"] = SeenItem(
        provider="solotodo",
        product_id="100",
        store_id="18",
        store_name="Falabella",
        title="Sony WH-CH720N - Blue (WH-CH720N/LZUC)",
        last_notified_price_clp=52990,
        lowest_seen_price_clp=52990,
        last_notified_at=NOW - timedelta(hours=2),
        last_seen_at=NOW - timedelta(hours=2),
        url="https://www.falabella.com/item",
    )

    same_model_other_store = Offer(
        provider="solotodo",
        product_id="101",
        store_id="19",
        store_name="Ripley",
        title="Sony WH-CH720N - Black (WH-CH720N/BZUC)",
        brand="Sony",
        price_clp=51990,  # Only ~1.9% cheaper -> should NOT re-alert
        url="https://simple.ripley.cl/item",
        observed_at=NOW,
    )
    same_model_big_drop = Offer(
        provider="solotodo",
        product_id="102",
        store_id="20",
        store_name="Paris",
        title="Sony WH-CH720N - White (WH-CH720N/WZUC)",
        brand="Sony",
        price_clp=47990,  # ~9.4% cheaper >= 5% -> SHOULD alert
        url="https://www.paris.cl/item",
        observed_at=NOW,
    )

    skipped = store.evaluate_alerts(
        [same_model_other_store],
        min_price_drop_pct=5.0,
        deduplicate_by_model=True,
    )
    assert skipped == []

    alerted = store.evaluate_alerts(
        [same_model_big_drop],
        min_price_drop_pct=5.0,
        deduplicate_by_model=True,
    )
    assert len(alerted) == 1
    assert alerted[0].reason == "price_drop"
    assert alerted[0].previous_price_clp == 52990

    store.record_notified(same_model_big_drop, now=NOW, deduplicate_by_model=True)
    assert same_model_big_drop.model_key in store.items
