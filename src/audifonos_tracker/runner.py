from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, Field

from audifonos_tracker.config import MonitorConfig
from audifonos_tracker.filters import filter_and_rank_offers
from audifonos_tracker.models import Offer, ProviderResult
from audifonos_tracker.notifier import NotificationError, Notifier, format_plain_alert
from audifonos_tracker.providers.base import OfferProvider, ProviderBlockedError
from audifonos_tracker.state import StateStore

logger = logging.getLogger(__name__)


class RunSummary(BaseModel):
    provider_results: list[ProviderResult] = Field(default_factory=list)
    total_fetched: int = 0
    total_filtered: int = 0
    total_candidates: int = 0
    total_notified: int = 0
    notification_errors: int = 0
    state_saved: bool = False
    exit_code: int = 0


def _run_provider_isolated(provider: OfferProvider, config: MonitorConfig) -> ProviderResult:
    start = time.monotonic()
    try:
        offers = provider.fetch_offers(config)
        elapsed = time.monotonic() - start
        logger.info("Provider %s fetched %d offers in %.2fs", provider.name, len(offers), elapsed)
        return ProviderResult(
            provider=provider.name,
            offers=offers,
            duration_seconds=elapsed,
        )
    except ProviderBlockedError as exc:
        elapsed = time.monotonic() - start
        logger.error("Provider %s was blocked (%.2fs): %s", provider.name, elapsed, exc)
        return ProviderResult(
            provider=provider.name,
            error=str(exc),
            blocked=True,
            duration_seconds=elapsed,
        )
    except Exception as exc:
        elapsed = time.monotonic() - start
        logger.error("Provider %s failed (%.2fs): %s", provider.name, elapsed, exc)
        return ProviderResult(
            provider=provider.name,
            error=str(exc),
            blocked=False,
            duration_seconds=elapsed,
        )


def run_monitor(
    config: MonitorConfig,
    *,
    providers: Sequence[OfferProvider],
    notifier: Notifier | None = None,
    state_path: str | Path | None = None,
    dry_run: bool = False,
    init_state: bool = False,
) -> RunSummary:
    """Execute all configured providers in isolation, filter, deduplicate, and notify."""
    if not providers:
        logger.error("No providers enabled to run")
        return RunSummary(exit_code=1)

    results = [_run_provider_isolated(provider, config) for provider in providers]
    succeeded = [r for r in results if r.ok]
    failed = [r for r in results if not r.ok]

    all_offers: list[Offer] = []
    for result in succeeded:
        all_offers.extend(result.offers)

    filtered = filter_and_rank_offers(all_offers, config)
    resolved_state_path = Path(state_path) if state_path is not None else Path(config.state.path)
    store = StateStore.load(resolved_state_path)
    dedup_by_model = config.deduplicate_by_model
    candidates = store.evaluate_alerts(
        filtered,
        min_price_drop_pct=config.notifications.min_price_drop_pct,
        deduplicate_by_model=dedup_by_model,
    )

    capped = candidates[: config.notifications.max_per_run]
    notified_count = 0
    notification_errors = 0
    state_saved = False

    if dry_run:
        if not capped:
            print("No hay nuevas ofertas o bajas significativas para notificar.")
        else:
            print(
                f"=== DRY-RUN: {len(capped)} alerta(s) de {len(candidates)} candidata(s) ==="
            )
            for candidate in capped:
                print()
                print(format_plain_alert(candidate))
    elif init_state:
        for candidate in candidates:
            store.record_notified(candidate.offer, deduplicate_by_model=dedup_by_model)
        if succeeded:
            store.touch_seen(filtered, deduplicate_by_model=dedup_by_model)
            store.prune(prune_after_days=config.state.prune_after_days)
            state_saved = store.save()
        logger.info("Initialized state with %d offers (no Telegram messages sent)", len(candidates))
    else:
        if capped and notifier is None:
            raise NotificationError("Notifier is required when not running in --dry-run mode")

        try:
            for candidate in capped:
                if notifier is None:
                    raise NotificationError("Notifier is required to send alerts")
                try:
                    notifier.send_alert(candidate)
                except NotificationError as exc:
                    notification_errors += 1
                    logger.error(
                        "Failed to notify %s: %s",
                        candidate.offer.dedup_key,
                        exc,
                    )
                    continue
                store.record_notified(candidate.offer, deduplicate_by_model=dedup_by_model)
                notified_count += 1
        finally:
            if succeeded:
                store.touch_seen(filtered, deduplicate_by_model=dedup_by_model)
                store.prune(prune_after_days=config.state.prune_after_days)
                state_saved = store.save()

    if not succeeded:
        exit_code = 1
    elif failed:
        exit_code = 2
    else:
        exit_code = 0

    return RunSummary(
        provider_results=results,
        total_fetched=len(all_offers),
        total_filtered=len(filtered),
        total_candidates=len(candidates),
        total_notified=notified_count,
        notification_errors=notification_errors,
        state_saved=state_saved,
        exit_code=exit_code,
    )
