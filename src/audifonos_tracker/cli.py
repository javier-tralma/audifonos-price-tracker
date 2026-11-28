from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence

from audifonos_tracker.config import load_config
from audifonos_tracker.http_client import ResilientHttpClient
from audifonos_tracker.notifier import NotificationError, TelegramNotifier, redact_telegram_token
from audifonos_tracker.providers.base import OfferProvider
from audifonos_tracker.providers.knasta import KnastaProvider
from audifonos_tracker.providers.solotodo import SoloTodoProvider
from audifonos_tracker.runner import run_monitor

logger = logging.getLogger(__name__)


class TelegramTokenRedactionFilter(logging.Filter):
    """Ensure Telegram bot tokens in URLs can never appear in log output."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_telegram_token(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: redact_telegram_token(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    redact_telegram_token(a) if isinstance(a, str) else a for a in record.args
                )
            elif isinstance(record.args, str):
                record.args = redact_telegram_token(record.args)
        return True


def configure_logging(level_name: str) -> None:
    """Configure stderr logging while clamping HTTP transport loggers and redacting bot tokens."""
    logging.basicConfig(
        level=getattr(logging, level_name),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        stream=sys.stderr,
        force=True,
    )
    redaction_filter = TelegramTokenRedactionFilter()
    root_logger = logging.getLogger()
    for handler in root_logger.handlers:
        handler.addFilter(redaction_filter)
    # Prevent httpx/httpcore from logging request URLs containing Telegram bot tokens
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audifonos-monitor",
        description="Monitor automatizado de ofertas de audífonos en SoloTodo y Knasta.",
    )
    parser.add_argument(
        "--config",
        default="config.yaml",
        help="Ruta al archivo YAML de configuración (default: config.yaml)",
    )
    parser.add_argument(
        "--state",
        default=None,
        help="Sobrescribe la ruta de state/seen.json definida en config.yaml",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Imprime alertas en consola sin enviar a Telegram ni sobrescribir estado",
    )
    parser.add_argument(
        "--init-state",
        action="store_true",
        help="Registra ofertas actuales en el archivo de estado sin enviar alertas a Telegram",
    )
    parser.add_argument(
        "--provider",
        choices=("all", "solotodo", "knasta"),
        default="all",
        help="Ejecuta solo un proveedor específico o todos los habilitados",
    )
    parser.add_argument(
        "--log-level",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        default="INFO",
        help="Nivel de logging hacia stderr (default: INFO)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.log_level)

    try:
        config = load_config(args.config)
    except Exception as exc:
        logger.error("Failed to load config %s: %s", args.config, exc)
        return 1

    notifier: TelegramNotifier | None = None
    if not args.dry_run and not args.init_state:
        try:
            notifier = TelegramNotifier.from_env(icon=config.notifications.icon)
        except NotificationError as exc:
            logger.error("%s", exc)
            return 1

    try:
        with ResilientHttpClient(config.http) as http_client:
            providers: list[OfferProvider] = []
            if args.provider in ("all", "solotodo") and config.providers.solotodo.enabled:
                providers.append(SoloTodoProvider(http_client))
            if args.provider in ("all", "knasta") and config.providers.knasta.enabled:
                providers.append(KnastaProvider(http_client))

            summary = run_monitor(
                config,
                providers=providers,
                notifier=notifier,
                state_path=args.state,
                dry_run=args.dry_run,
                init_state=args.init_state,
            )
    finally:
        if notifier is not None:
            notifier.close()

    logger.info(
        "Run finished: fetched=%d filtered=%d candidates=%d notified=%d "
        "notify_errors=%d state_saved=%s exit_code=%d",
        summary.total_fetched,
        summary.total_filtered,
        summary.total_candidates,
        summary.total_notified,
        summary.notification_errors,
        summary.state_saved,
        summary.exit_code,
    )
    return summary.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
