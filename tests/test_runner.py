from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from audifonos_tracker.cli import build_parser, main
from audifonos_tracker.config import MonitorConfig, NotificationsConfig, StateConfig
from audifonos_tracker.models import AlertCandidate, Offer
from audifonos_tracker.notifier import NotificationError
from audifonos_tracker.providers.base import ProviderBlockedError
from audifonos_tracker.runner import run_monitor

NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)


class _BlockedSoloTodo:
    name = "solotodo"

    def fetch_offers(self, config: MonitorConfig) -> list[Offer]:
        raise ProviderBlockedError("Cloudflare 403 Error 1010")


class _StaticProvider:
    def __init__(self, name: str, offers: list[Offer]) -> None:
        self.name = name
        self._offers = offers

    def fetch_offers(self, config: MonitorConfig) -> list[Offer]:
        return list(self._offers)


class _RecordingNotifier:
    def __init__(self, fail_product_ids: set[str] | None = None) -> None:
        self.sent: list[AlertCandidate] = []
        self._fail_ids = fail_product_ids or set()

    def send_alert(self, candidate: AlertCandidate) -> None:
        if candidate.offer.product_id in self._fail_ids:
            raise NotificationError("Simulated Telegram failure")
        self.sent.append(candidate)


def _knasta_offer(pid: str, price: int) -> Offer:
    return Offer(
        provider="knasta",
        product_id=pid,
        store_id="falabella",
        store_name="Falabella",
        title=f"Audífonos Sony Serie {pid}",
        brand="Sony",
        price_clp=price,
        habitual_price_clp=120000,
        url=f"https://www.falabella.com/item/{pid}",
        is_best_price=True,
        opportunity_state="OPPORTUNITY",
        observed_at=NOW,
    )


def test_runner_isolates_solotodo_cloudflare_block_and_still_reports_knasta(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "seen.json"
    cfg = MonitorConfig(
        include_keywords=["sony"],
        state=StateConfig(path=str(state_path)),
    )
    notifier = _RecordingNotifier()

    summary = run_monitor(
        cfg,
        providers=[_BlockedSoloTodo(), _StaticProvider("knasta", [_knasta_offer("1", 79990)])],
        notifier=notifier,
        dry_run=False,
    )

    assert summary.exit_code == 2  # Partial failure: SoloTodo blocked, Knasta succeeded
    assert len(notifier.sent) == 1
    assert notifier.sent[0].offer.product_id == "1"
    assert state_path.exists()
    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert _knasta_offer("1", 79990).model_key in persisted["items"]


def test_runner_dry_run_prints_alerts_without_telegram_or_state_mutation(
    tmp_path: Path,
    capsys,
) -> None:
    state_path = tmp_path / "seen.json"
    cfg = MonitorConfig(
        include_keywords=["sony"],
        state=StateConfig(path=str(state_path)),
    )
    notifier = _RecordingNotifier()

    summary = run_monitor(
        cfg,
        providers=[_StaticProvider("knasta", [_knasta_offer("dry1", 69990)])],
        notifier=notifier,
        dry_run=True,
    )

    captured = capsys.readouterr()
    assert summary.exit_code == 0
    assert notifier.sent == []
    assert not state_path.exists()
    assert "$69.990" in captured.out
    assert "https://www.falabella.com/item/dry1" in captured.out


def test_runner_init_state_records_baseline_without_notifying(tmp_path: Path) -> None:
    state_path = tmp_path / "seen.json"
    cfg = MonitorConfig(
        include_keywords=["sony"],
        state=StateConfig(path=str(state_path)),
    )
    notifier = _RecordingNotifier()

    summary = run_monitor(
        cfg,
        providers=[_StaticProvider("knasta", [_knasta_offer("seed1", 79990)])],
        notifier=notifier,
        init_state=True,
    )

    assert summary.exit_code == 0
    assert notifier.sent == []
    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert _knasta_offer("seed1", 79990).model_key in persisted["items"]


def test_runner_respects_max_per_run_and_skips_state_on_send_error(tmp_path: Path) -> None:
    state_path = tmp_path / "seen.json"
    cfg = MonitorConfig(
        include_keywords=["sony"],
        notifications=NotificationsConfig(max_per_run=2),
        state=StateConfig(path=str(state_path)),
    )
    offers = [
        _knasta_offer("p1", 50000),
        _knasta_offer("p2", 60000),
        _knasta_offer("p3", 70000),
    ]
    notifier = _RecordingNotifier(fail_product_ids={"p2"})

    summary = run_monitor(
        cfg,
        providers=[_StaticProvider("knasta", offers)],
        notifier=notifier,
    )

    assert summary.exit_code == 0
    assert [c.offer.product_id for c in notifier.sent] == ["p1"]
    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert list(persisted["items"].keys()) == [_knasta_offer("p1", 50000).model_key]


def test_runner_returns_exit_code_1_when_all_providers_fail(tmp_path: Path) -> None:
    cfg = MonitorConfig(state=StateConfig(path=str(tmp_path / "seen.json")))
    summary = run_monitor(cfg, providers=[_BlockedSoloTodo()], dry_run=True)
    assert summary.exit_code == 1


def test_cli_parser_and_missing_config_exit_code() -> None:
    parser = build_parser()
    args = parser.parse_args(["--config", "custom.yaml", "--dry-run", "--provider", "knasta"])
    assert args.config == "custom.yaml"
    assert args.dry_run is True
    assert args.provider == "knasta"

    assert main(["--config", "nonexistent-config-xyz.yaml", "--dry-run"]) == 1


def test_runner_persists_already_sent_alerts_when_later_notification_crashes(
    tmp_path: Path,
) -> None:
    import pytest

    class _CrashingSecondNotifier:
        def __init__(self) -> None:
            self.sent: list[str] = []

        def send_alert(self, candidate: AlertCandidate) -> None:
            if len(self.sent) == 1:
                raise RuntimeError("Unexpected crash mid-loop")
            self.sent.append(candidate.offer.product_id)

    state_path = tmp_path / "seen.json"
    cfg = MonitorConfig(
        include_keywords=["sony"],
        state=StateConfig(path=str(state_path)),
    )
    offers = [_knasta_offer("first", 50000), _knasta_offer("second", 60000)]

    with pytest.raises(RuntimeError, match="Unexpected crash"):
        run_monitor(
            cfg,
            providers=[_StaticProvider("knasta", offers)],
            notifier=_CrashingSecondNotifier(),
        )

    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert list(persisted["items"].keys()) == [_knasta_offer("first", 50000).model_key]
