from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, Field

from audifonos_tracker.models import AlertCandidate, Offer, canonical_model_key


class SeenItem(BaseModel):
    provider: str
    product_id: str
    store_id: str
    store_name: str
    title: str
    last_notified_price_clp: int
    lowest_seen_price_clp: int
    last_notified_at: datetime
    last_seen_at: datetime
    url: str


class SeenStateFile(BaseModel):
    schema_version: int = 1
    updated_at: datetime | None = None
    items: dict[str, SeenItem] = Field(default_factory=dict)


class StateStore:
    """JSON-backed deduplication state with atomic saves and dirty tracking."""

    def __init__(
        self,
        path: str | Path,
        items: dict[str, SeenItem] | None = None,
        updated_at: datetime | None = None,
    ) -> None:
        self.path = Path(path)
        self.items: dict[str, SeenItem] = dict(items or {})
        self.updated_at = updated_at
        self.dirty = False

    @classmethod
    def load(cls, path: str | Path) -> StateStore:
        state_path = Path(path)
        if not state_path.exists():
            return cls(state_path)
        raw_text = state_path.read_text(encoding="utf-8").strip()
        if not raw_text:
            return cls(state_path)
        parsed = SeenStateFile.model_validate_json(raw_text)
        return cls(state_path, items=parsed.items, updated_at=parsed.updated_at)

    @staticmethod
    def _key_for(offer: Offer, *, deduplicate_by_model: bool) -> str:
        return offer.model_key if deduplicate_by_model else offer.dedup_key

    def _previous_notified_price(
        self,
        offer: Offer,
        *,
        deduplicate_by_model: bool,
        legacy_prices_by_model: dict[str, int] | None = None,
    ) -> int | None:
        key = self._key_for(offer, deduplicate_by_model=deduplicate_by_model)
        existing = self.items.get(key)
        if existing is not None:
            return existing.last_notified_price_clp
        if deduplicate_by_model and legacy_prices_by_model is not None:
            return legacy_prices_by_model.get(key)
        return None

    def _index_legacy_prices_by_model(self) -> dict[str, int]:
        prices: dict[str, int] = {}
        for item_key, item in self.items.items():
            if item_key.startswith("model:"):
                continue
            model_key = f"model:{canonical_model_key(item.title)}"
            prev = prices.get(model_key)
            if prev is None or item.last_notified_price_clp < prev:
                prices[model_key] = item.last_notified_price_clp
        return prices

    def evaluate_alerts(
        self,
        offers: Iterable[Offer],
        *,
        min_price_drop_pct: float,
        deduplicate_by_model: bool = False,
    ) -> list[AlertCandidate]:
        """Return offers that are either unseen or dropped by >= min_price_drop_pct."""
        candidates: list[AlertCandidate] = []
        seen_in_batch: set[str] = set()
        legacy_prices = self._index_legacy_prices_by_model() if deduplicate_by_model else None

        for offer in offers:
            key = self._key_for(offer, deduplicate_by_model=deduplicate_by_model)
            if key in seen_in_batch:
                continue
            seen_in_batch.add(key)

            prev = self._previous_notified_price(
                offer,
                deduplicate_by_model=deduplicate_by_model,
                legacy_prices_by_model=legacy_prices,
            )
            if prev is None:
                candidates.append(AlertCandidate(offer=offer, reason="new"))
                continue

            if prev > 0 and offer.price_clp < prev:
                drop_pct = ((prev - offer.price_clp) / prev) * 100.0
                if drop_pct + 1e-9 >= min_price_drop_pct:
                    candidates.append(
                        AlertCandidate(
                            offer=offer,
                            reason="price_drop",
                            previous_price_clp=prev,
                            drop_pct=drop_pct,
                        )
                    )

        return candidates

    def record_notified(
        self,
        offer: Offer,
        *,
        now: datetime | None = None,
        deduplicate_by_model: bool = False,
    ) -> None:
        """Record an offer as notified (or initialized) and mark state dirty."""
        timestamp = now or datetime.now(UTC)
        key = self._key_for(offer, deduplicate_by_model=deduplicate_by_model)
        existing = self.items.get(key)
        lowest = (
            min(existing.lowest_seen_price_clp, offer.price_clp)
            if existing is not None
            else offer.price_clp
        )
        self.items[key] = SeenItem(
            provider=offer.provider,
            product_id=offer.product_id,
            store_id=offer.store_id,
            store_name=offer.store_name,
            title=offer.title,
            last_notified_price_clp=offer.price_clp,
            lowest_seen_price_clp=lowest,
            last_notified_at=timestamp,
            last_seen_at=timestamp,
            url=offer.url,
        )
        self.dirty = True

    def touch_seen(
        self,
        offers: Iterable[Offer],
        *,
        now: datetime | None = None,
        refresh_interval_hours: int = 24,
        deduplicate_by_model: bool = False,
    ) -> int:
        """Refresh last_seen_at/lowest_seen_price_clp on active offers to prevent pruning."""
        timestamp = now or datetime.now(UTC)
        refresh_delta = timedelta(hours=refresh_interval_hours)
        touched = 0
        for offer in offers:
            key = self._key_for(offer, deduplicate_by_model=deduplicate_by_model)
            existing = self.items.get(key)
            if existing is None:
                continue
            price_lowered = offer.price_clp < existing.lowest_seen_price_clp
            needs_refresh = (timestamp - existing.last_seen_at) >= refresh_delta
            if price_lowered or needs_refresh or self.dirty:
                updated = existing.model_copy(
                    update={
                        "lowest_seen_price_clp": min(
                            existing.lowest_seen_price_clp,
                            offer.price_clp,
                        ),
                        "last_seen_at": timestamp,
                    }
                )
                self.items[key] = updated
                if price_lowered or needs_refresh:
                    self.dirty = True
                touched += 1
        return touched

    def prune(self, *, prune_after_days: int, now: datetime | None = None) -> int:
        """Remove entries not seen within prune_after_days."""
        cutoff = (now or datetime.now(UTC)) - timedelta(days=prune_after_days)
        stale_keys = [
            key for key, item in self.items.items() if item.last_seen_at < cutoff
        ]
        for key in stale_keys:
            del self.items[key]
        if stale_keys:
            self.dirty = True
        return len(stale_keys)

    def save(self, *, now: datetime | None = None) -> bool:
        """Atomically persist state if dirty; returns True if file was written."""
        if not self.dirty:
            return False

        self.updated_at = now or datetime.now(UTC)
        sorted_items = {k: self.items[k] for k in sorted(self.items)}
        payload = SeenStateFile(
            schema_version=1,
            updated_at=self.updated_at,
            items=sorted_items,
        )
        serialized = json.dumps(
            payload.model_dump(mode="json"),
            indent=2,
            ensure_ascii=False,
        ) + "\n"

        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(serialized)
            os.replace(tmp_name, self.path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

        self.dirty = False
        return True
