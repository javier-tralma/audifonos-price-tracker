# Audífonos Price Tracker

Monitor automatizado de ofertas de audífonos en Chile usando las APIs públicas de **SoloTodo** y **Knasta**, con deduplicación persistente en `state/seen.json` y notificaciones por Telegram.

## Arquitectura

- **Configuración declarativa (`config.yaml`)**: rango CLP, marcas/palabras clave a incluir o excluir, exclusión de reacondicionados, filtro de oportunidades reales y umbral de caída de precio (`5%` por defecto).
- **Proveedores desacoplados (`src/audifonos_tracker/providers/`)**:
  - `SoloTodoProvider`: consulta `/currencies/`, `/stores/?countries=1`, `/categories/50/browse/` y `/products/available_entities/` en lote con `User-Agent` estándar.
  - `KnastaProvider`: extrae `buildId` e `initialData` dinámicamente desde `<script id="__NEXT_DATA__">` en `/results`, pagina `/_next/data/<BUILD_ID>/es/results.json` con fallback automático a SSR si cambia el build, y utiliza URLs directas al retail sin tocar `/redirect`.
- **Aislamiento de errores**: si Cloudflare bloquea SoloTodo (`HTTP 403`), Knasta igualmente se ejecuta, notifica y guarda su estado (retornando código de salida `2`).
- **Persistencia (`state/seen.json`)**: escritura atómica con claves ordenadas para diffs limpios en Git. Solo alerta ofertas nuevas o caídas `>= min_price_drop_pct`.

## Uso rápido

```bash
# Instalar dependencias
uv sync

# Probar sin enviar mensajes ni modificar state/seen.json
uv run audifonos-monitor --config config.yaml --dry-run

# (Opcional) Poblar state/seen.json inicialmente sin enviar flood de mensajes
uv run audifonos-monitor --config config.yaml --init-state

# Ejecución real (requiere variables de entorno de Telegram)
export TELEGRAM_BOT_TOKEN="tu_bot_token"
export TELEGRAM_CHAT_ID="tu_chat_id"
uv run audifonos-monitor --config config.yaml
```

### Flags del CLI

- `--config PATH`: archivo YAML de configuración (default: `config.yaml`).
- `--state PATH`: sobrescribe la ruta de `state/seen.json`.
- `--dry-run`: imprime alertas en consola sin llamar a Telegram ni sobrescribir estado.
- `--init-state`: registra el estado base actual sin enviar mensajes a Telegram.
- `--provider {all,solotodo,knasta}`: ejecuta solo un proveedor o todos los habilitados.
- `--log-level {DEBUG,INFO,WARNING,ERROR}`: nivel de logs en `stderr`.

### Códigos de salida

- `0`: ejecución completa exitosa.
- `2`: fallo parcial (un proveedor falló o fue bloqueado, pero el otro sí completó).
- `1`: fallo fatal (configuración inválida o todos los proveedores fallaron).

## Despliegue en GitHub Actions

El workflow [`.github/workflows/monitor.yml`](.github/workflows/monitor.yml) corre cada 2 horas (`0 */2 * * *`) y soporta ejecución manual (`workflow_dispatch`, incluyendo opción `dry_run` e `init_state`).

1. Configura los secretos en **Settings -> Secrets and variables -> Actions**:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
2. Asegura permisos de escritura de Actions en el repositorio (`permissions: contents: write` ya está declarado en el workflow).
3. Cada vez que haya alertas nuevas o bajas de precio, el workflow actualizará y hará push automático de `state/seen.json`.

## Plan B: Ejecución local (si Cloudflare bloquea IPs de GitHub Actions)

### Opción 1: `systemd` user timer (recomendado en Linux)

1. Crea el archivo de secretos con permisos restringidos:
   ```bash
   mkdir -p ~/.config/audifonos-monitor ~/.config/systemd/user
   cat <<'EOF' > ~/.config/audifonos-monitor/env
   TELEGRAM_BOT_TOKEN=tu_bot_token
   TELEGRAM_CHAT_ID=tu_chat_id
   EOF
   chmod 600 ~/.config/audifonos-monitor/env
   ```
2. Copia y ajusta `WorkingDirectory` en los archivos de `deploy/`:
   ```bash
   cp deploy/audifonos-monitor.service deploy/audifonos-monitor.timer ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now audifonos-monitor.timer
   systemctl --user list-timers audifonos-monitor.timer
   ```

### Opción 2: `cron`

```cron
# Ejecutar cada 2 horas desde el directorio del repositorio
7 */2 * * * cd /ruta/a/audifonos-price-tracker && set -a && . ~/.config/audifonos-monitor/env && set +a && ~/.local/bin/uv run audifonos-monitor --config config.yaml >> ~/.local/state/audifonos-monitor.log 2>&1
```

## Tests y Linting

```bash
uv run pytest -v --cov=audifonos_tracker --cov-report=term-missing
uv run ruff check src tests
```
