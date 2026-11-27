# TDD Evidence Report — Monitor Automatizado de Ofertas de Audífonos

- **Source plan:** `implementation_plan.md` (aprobado por el usuario el 2026-11-27)
- **Test runner:** `uv run pytest -v --cov=audifonos_tracker --cov-report=term-missing`
- **Linter:** `uv run ruff check src tests`

## User Journeys Cubiertos

1. **Configuración declarativa (`config.yaml`):** Como usuario, quiero definir rango CLP, palabras clave a incluir/excluir, exclusión de reacondicionados, filtro de oportunidades reales y porcentaje mínimo de rebaja en un YAML validado.
2. **Scraping desacoplado de SoloTodo y Knasta:** Como operador, quiero obtener ofertas normalizadas (`Offer`) desde SoloTodo (conversión CLP→USD, catálogo de tiendas, `browse` y `available_entities` en lote) y Knasta (`buildId` dinámico en `__NEXT_DATA__`, paginación `_next/data`, fallback SSR en `404`, URLs directas sin `/redirect`).
3. **Aislamiento de fallos y resiliencia HTTP:** Como operador, quiero que si Cloudflare bloquea SoloTodo (`HTTP 403 Error 1010`), Knasta igual se ejecute, notifique y guarde estado.
4. **Deduplicación y persistencia (`state/seen.json`):** Como usuario, quiero recibir alerta solo ante ofertas nuevas o caídas de precio `>= 5%` respecto al último aviso, sin commits vacíos cuando nada cambia.
5. **Notificación Telegram y CLI segura:** Como usuario, quiero probar con `--dry-run` sin enviar mensajes ni modificar estado, inicializar baseline con `--init-state` y recibir mensajes HTML limpios en producción.

## Evidencia RED → GREEN por Módulo

| Módulo | RED (antes de implementar) | GREEN (tras implementar) |
| :--- | :--- | :--- |
| Config, Modelos y HTTP Client | `uv run pytest tests/test_config.py tests/test_http_client.py -v` → `2 errors` (`ModuleNotFoundError: audifonos_tracker.config`) | `11 passed in 0.23s` |
| Proveedores SoloTodo y Knasta | `uv run pytest tests/test_solotodo.py tests/test_knasta.py -v` → `2 errors` (`ModuleNotFoundError: providers.solotodo / knasta`) | `5 passed in 0.11s` |
| Filtros y Estado (`seen.json`) | `uv run pytest tests/test_filters.py tests/test_state.py -v` → `2 errors` (`ModuleNotFoundError: filters / state`) | `8 passed in 0.08s` *(detectó y corrigió priorización de `habitual_price` sobre `normal_price` en ranking)* |
| Notificador Telegram, Runner y CLI | `uv run pytest tests/test_notifier.py tests/test_runner.py -v` → `2 errors` (`ModuleNotFoundError: notifier / cli`) | `10 passed in 0.15s` |

## Especificación de Tests (34/34 PASS)

| # | Garantía verificada | Archivo de test | Tipo | Resultado |
|---|---------------------|-----------------|------|-----------|
| 1 | `config.yaml` del repo carga y valida límites, keywords y defaults confirmados | `tests/test_config.py` | unit | PASS |
| 2 | Rango invertido (`min_clp > max_clp`) y archivo inexistente fallan explícitamente | `tests/test_config.py` | unit | PASS |
| 3 | `Offer.dedup_key` y cálculos de descuento sobre `habitual_price` y `normal_price` | `tests/test_config.py` | unit | PASS |
| 4 | `ResilientHttpClient` envía `User-Agent` estándar, reintenta `503`/`429`/`ReadTimeout` y falla rápido en Cloudflare `403 Error 1010` | `tests/test_http_client.py` | unit | PASS |
| 5 | `SoloTodoProvider` consulta `/currencies/`, `/stores/`, `/categories/50/browse/`, prefiltra keywords y pide `/products/available_entities/` en lote con fixtures reales | `tests/test_solotodo.py` | integration (mock) | PASS |
| 6 | `SoloTodoProvider` propaga `ProviderBlockedError` ante Cloudflare `403` | `tests/test_solotodo.py` | integration (mock) | PASS |
| 7 | `KnastaProvider` extrae `buildId` de `__NEXT_DATA__`, pagina `results.json`, decodifica `partner_url` sin tocar `/redirect` y marca reacondicionados | `tests/test_knasta.py` | integration (mock) | PASS |
| 8 | `KnastaProvider` cae automáticamente a SSR ante `404` por cambio de `buildId` y soporta `search_per_keyword` deduplicando resultados | `tests/test_knasta.py` | integration (mock) | PASS |
| 9 | `filters.py` aplica rango CLP, stock, exclusión de reacondicionados/keywords con tildes, `only_real_opportunities` (Knasta y SoloTodo configurable) y ranking | `tests/test_filters.py` | unit | PASS |
| 10 | `StateStore` detecta nuevas ofertas, ignora rebajas `< 5%`, alerta rebajas `>= 5%`, limpia entradas antiguas y guarda atómicamente solo si `dirty=True` | `tests/test_state.py` | unit | PASS |
| 11 | `TelegramNotifier` formatea CLP, escapa HTML, valida variables de entorno y maneja `429 Retry-After` | `tests/test_notifier.py` | unit | PASS |
| 12 | `runner.py` / `cli.py` aíslan bloqueo de SoloTodo permitiendo operar a Knasta (`exit_code=2`), respetan `--dry-run`, `--init-state` y `max_per_run` | `tests/test_runner.py` | integration | PASS |

## Cobertura, Lint y Smoke Test en Vivo

- **Pytest + cobertura:** `34 passed in 0.31s` — **82% de cobertura total (sentencias + ramas)** (`filters.py` 100%, `models.py` 97%, `config.py` 94%, `runner.py` 91%, `state.py` 91%, `knasta.py` 85%).
- **Ruff:** `uv run ruff check src tests` → `All checks passed!`
- **Smoke test en vivo (`--dry-run`):** `uv run audifonos-monitor --config config.yaml --dry-run --log-level INFO` → `exit_code=0`, SoloTodo obtuvo 154 ofertas (`200 OK`), Knasta obtuvo 268 ofertas (`200 OK` usando `buildId` dinámico), 280 candidatas filtradas, top 15 mostradas con enlaces directos al retail, `state/seen.json` intacto.
- **Brechas conocidas intencionales:** `__main__.py` y ramas de wiring de `cli.py` contra clientes reales se cubrieron vía smoke test en vivo en lugar de unit tests con mocks profundos.
