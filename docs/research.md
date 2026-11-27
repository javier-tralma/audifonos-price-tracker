# Investigación Técnica de Endpoints de Precios de Audífonos (SoloTodo & Knasta)

> **Fecha de observación:** 2026-11-27  
> **Metodología:** Replay controlado en Chromium 156 vía MCP `rea` (`capture_browser_scenario`, 0 eventos omitidos en capturas finales) + verificación directa HTTP `GET` sin cookies ni tokens CSRF desde IP local.  
> **Alcance:** Solo documentación técnica de hallazgos observados; sin código implementado ni evasión de controles de acceso.

---

## 1. Resumen Ejecutivo

| Aspecto | SoloTodo (`www.solotodo.cl` / `api.solotodo.com`) | Knasta (`knasta.cl`) |
| :--- | :--- | :--- |
| **Ruta web vigente (listado)** | `https://www.solotodo.cl/audifonos` *(nota: `/headphones` devuelve **HTTP 404**)* | `https://knasta.cl/results?q=audifonos` |
| **Arquitectura frontend** | Next.js App Router (`?_rsc=...`, `x-opennext`, AWS CloudFront + Cloudflare) | Next.js Pages Router (`_next/data/<BUILD_ID>/...json` + SSR `__NEXT_DATA__`) |
| **Tipo de API de datos** | **REST API pública** (Django REST Framework en `api.solotodo.com`, JSON limpio) | **Next.js Data Routes** (`/_next/data/<BUILD_ID>/es/*.json`, JSON limpio) |
| **GraphQL observado** | No | No |
| **Cookies / CSRF requeridos** | **No** (ninguno en `api.solotodo.com`) | **No** (ninguno en `/_next/data/...` ni SSR) |
| **WAF / CDN detectado** | **Sí: Cloudflare** (`server: cloudflare`, `cf-ray`, Browser Integrity Check Error `1010`) | **No se observó Cloudflare/WAF** (`server: nginx/1.14.1`, `x-cache-status: MISS`) |
| **Respuesta a `GET` directo** | **HTTP 200** con `User-Agent` estándar (`Mozilla/5.0` o `curl/8.x`); **HTTP 403 (`Error 1010`)** con `Python-urllib` por defecto | **HTTP 200** incluso con `Python-urllib` bare y sin `x-nextjs-data` |
| **Dato de stock/disponibilidad** | **Explícito por tienda** (`active_registry.is_available: true/false`) | **Implícito** (solo indexa publicaciones activas; no expone campo booleano de stock ni unidades) |
| **Mantenimiento / fragilidad** | **Muy baja** (ID de categoría `50` estable, `cache-control: max-age=7200`) | **Media** (`<BUILD_ID>` cambia en cada deploy; debe extraerse dinámicamente de `__NEXT_DATA__`) |

---

## 2. Tabla Consolidada de Endpoints Verificados

| Tienda | Endpoint | Método | Headers mínimos requeridos | Estructura JSON (Precio / Stock / Link) | Riesgo de bloqueo (GitHub Actions vs. IP local) |
| :--- | :--- | :---: | :--- | :--- | :--- |
| **SoloTodo** (Listado + filtro por precio) | `https://api.solotodo.com/categories/50/browse/?countries=1&page=1&page_size=20&offer_price_usd_min=<MIN>&offer_price_usd_max=<MAX>&exclude_refurbished=false` | `GET` | `User-Agent` no genérico de Python (ej. `Mozilla/5.0 ...` o `curl/8.x`), `Accept: application/json`. **Sin cookies ni CSRF.** | **Precio:** `results[].product_entries[].metadata.prices_per_currency[0].{offer_price, normal_price}` (CLP, `currency_id: 1`) y `metadata.{offer_price_usd, normal_price_usd}`.<br>**Stock:** Solo devuelve productos con oferta activa en el país (`countries=1`); sin stock por tienda aquí.<br>**Link:** Construible como `https://www.solotodo.cl/products/{product.id}-{product.slug}` (no trae `external_url` de tienda). | **IP local:** Bajo (Cloudflare Error `1010` solo bloquea UAs como `Python-urllib`; con UA normal respondió `200` sin challenge).<br>**GitHub Actions:** **Medio** (IPs de Azure/datacenter tras Cloudflare pueden recibir rate-limit o Managed Challenge si se consulta con alta frecuencia). |
| **SoloTodo** (Ofertas por tienda, stock y links en lote) | `https://api.solotodo.com/products/available_entities/?ids=<ID1>&ids=<ID2>&countries=1` | `GET` | `User-Agent` válido + `Accept: application/json`. **Sin cookies ni CSRF.** | **Precio:** `results[].entities[].active_registry.{offer_price, normal_price, timestamp}` (CLP cuando `currency_id: 1`).<br>**Stock:** `entities[].active_registry.is_available` (`boolean`) + `entities[].is_visible` + `entities[].condition` (`NewCondition` vs. seminuevo).<br>**Link:** `entities[].external_url` (URL directa al retail, ej. Ripley/MacOnline) + `entities[].store_id` (mapear con `/stores/`). | **IP local:** Bajo.<br>**GitHub Actions:** **Medio** (mismo edge de Cloudflare; admite múltiples `ids=` por request, lo que reduce drásticamente el volumen de llamadas). |
| **SoloTodo** (Ficha de producto) | `https://api.solotodo.com/products/<ID>/` | `GET` | `User-Agent` válido + `Accept: application/json`. **Sin cookies ni CSRF.** | **Precio / Stock:** No incluidos (solo metadatos y `specs`).<br>**Link:** `slug` + `id` + `picture_url`. | **IP local:** Bajo.<br>**GitHub Actions:** **Medio** (Cloudflare). |
| **SoloTodo** (Catálogo de tiendas y tasa USD/CLP) | `https://api.solotodo.com/stores/?countries=1` y `https://api.solotodo.com/currencies/` | `GET` | `User-Agent` válido + `Accept: application/json`. **Sin cookies ni CSRF.** | Permite resolver `store_id -> nombre/url` y convertir filtros CLP ↔ USD (`currencies` entrega `CLP.exchange_rate`, ej. `"1041.07"`). | **IP local:** Bajo.<br>**GitHub Actions:** **Bajo-Medio** (solo 1 llamada cacheable, `max-age=7200`). |
| **Knasta** (Listado + filtro por precio en CLP) | `https://knasta.cl/_next/data/<BUILD_ID>/es/results.json?q=audifonos&min_price=<CLP>&max_price=<CLP>&page=1` | `GET` | `Accept: application/json` (respondió `200` incluso con `Python-urllib` bare y sin `x-nextjs-data`, cookies ni CSRF). | **Precio:** `pageProps.initialData.products[].{current_price, price_internet, price_card, last_variation_price, percent, current_day, descriptive.habitual_price}` (enteros CLP).<br>**Stock:** **No explícito** (solo lista productos disponibles; sin campo de stock).<br>**Link:** `products[].url` (URL directa al retail, ej. Falabella/Paris/ML) + `retail` + `product_id`. | **IP local:** **Bajo** (sin Cloudflare/WAF observado; servido por `nginx/1.14.1`).<br>**GitHub Actions:** **Bajo-Medio** (sin WAF detectado, pero `cache-control: no-store` / `x-cache-status: MISS` implica que cada request llega al backend y puede disparar rate-limit de NGINX si hay ráfagas). |
| **Knasta** (Detalle + historial de 90 días) | `https://knasta.cl/_next/data/<BUILD_ID>/es/detail/<retail>/<sku>/<slug>.json?q=audifonos&slug=<retail>&slug=<sku>&slug=<slug>` | `GET` | `Accept: application/json`. **Sin cookies ni CSRF.** | **Precio:** `pageProps.initialData.product.{current_price, price_internet, price_card, formated_historical_best_price, price_state}` + serie diaria en `dprices[]` (`{date, price, retail}`, 90 días).<br>**Stock:** **No explícito**.<br>**Link:** `product.url` viene como `/redirect/<retail>/<sku>/?partner_url=<URL_ENCODED>` (decodificar `partner_url`, **no** seguir `/redirect` por `robots.txt`). | **IP local:** **Bajo**.<br>**GitHub Actions:** **Bajo-Medio** (mismo comportamiento NGINX sin Cloudflare; dependencia de `<BUILD_ID>` vigente). |
| **Knasta** (Descubrimiento de `BUILD_ID` / fallback SSR) | `https://knasta.cl/results?q=audifonos&min_price=<CLP>&max_price=<CLP>` | `GET` | `Accept: text/html`. **Sin cookies ni CSRF.** | Embebe `<script id="__NEXT_DATA__">` con `buildId` (observado: `c8f42da072aecfd64894bcced2c2f53cd6847ded`) y el mismo objeto `props.pageProps.initialData`. | **IP local:** **Bajo**.<br>**GitHub Actions:** **Bajo-Medio**. |

---

## 3. Flujo Observado por Acción (Evidencia REA)

### 3.1 SoloTodo (`www.solotodo.cl`)

> **Hallazgo clave de URL:** La ruta de ejemplo `https://www.solotodo.cl/headphones` devolvió **HTTP 404** (`"404 - Página no encontrada"`). La ruta activa en la navegación (`Tecnología -> Audífonos`) es **`https://www.solotodo.cl/audifonos`** (categoría `id = 50`, "Audífonos y Headsets", 1.745 resultados).

1. **Carga inicial del listado (`/audifonos`):**
   - El HTML llega prerenderizado por **Next.js App Router** (`x-opennext` sobre CloudFront + Cloudflare), por lo que en el primer load no se dispara un XHR de listado desde el navegador; las ofertas iniciales vienen embebidas en el SSR.
   - En segundo plano, el cliente hace prefetch de RSC (`GET /products/<id>-<slug>?_rsc=...`), consulta `GET https://api.solotodo.com/favorite_products/` (enviando header `x-anonymous-id`, opcional) y carga imágenes vía `302` desde `https://api.solotodo.com/products/<id>/picture/?width=400&height=400`.
2. **Al filtrar por precio (slider de `Precio`):**
   - La URL se actualiza con `offer_price_usd_min` y `offer_price_usd_max` (en **USD**, no CLP).
   - Se dispara inmediatamente un XHR limpio contra la API REST:
     ```text
     GET https://api.solotodo.com/categories/50/browse/?countries=1&page=1&page_size=20&offer_price_usd_min=1.768122118092221&offer_price_usd_max=620.0124884723689&exclude_refurbished=false
     ```
   - Respuesta: `HTTP 200`, `application/json`, `cache-control: max-age=7200`, sin necesidad de cookies ni CSRF.
3. **Al abrir un producto (`/products/355272-apple-airpods-pro-3-mfhp4ama`):**
   - El frontend solicita el payload RSC (`GET /products/355272-...?_rsc=...`) para renderizar ficha y tabla de precios por tienda, y en cliente dispara XHR auxiliares:
     - `GET https://api.solotodo.com/products/355272/average_rating/`
     - `GET https://api.solotodo.com/stores/average_ratings/`
     - `GET https://api.solotodo.com/ratings/?page_size=6&with_product_rating_only=1&products=355272`
     - `GET https://api.solotodo.com/recommendations/customers_who_viewed_x_also_viewed/?product=355272`
   - **Equivalente REST directo (verificado `200 OK`):** Para obtener todas las tiendas, precios, stock y links externos sin parsear RSC ni HTML, la API expone:
     - `GET https://api.solotodo.com/products/available_entities/?ids=355272&countries=1` (soporta múltiples `ids=` en un solo request, ej. `?ids=355272&ids=90153&countries=1`).
     - `GET https://api.solotodo.com/products/355272/pricing_history/?countries=1&timestamp_after=YYYY-MM-DD` (historial por entidad).
   - **Nota sobre productos seminuevos:** En el frontend aparece un modal ("Producto Seminuevo"), y en la API cada entidad trae `condition` (`https://schema.org/NewCondition` u otra) y el browse acepta `exclude_refurbished=true|false`.

#### Ejemplo de estructura JSON observada — SoloTodo

**`GET /categories/50/browse/?countries=1&page=1&page_size=2&offer_price_usd_min=10&offer_price_usd_max=100&exclude_refurbished=false`**
```json
{
  "count": 1113,
  "results": [
    {
      "bucket": "1258999",
      "product_entries": [
        {
          "product": {
            "id": 90153,
            "name": "Razer BlackShark V2 X (RZ04-03240100-R3U1)",
            "brand": { "id": 657, "name": "Razer" },
            "category_id": 50,
            "slug": "razer-blackshark-v2-x-rz04-03240100-r3u1",
            "picture_url": "https://media.solotodo.com/media/products/1258999_picture_1603896925.jpg"
          },
          "metadata": {
            "score": 106.0,
            "prices_per_currency": [
              {
                "currency": 1,
                "currency_id": 1,
                "normal_price": "31395.0",
                "offer_price": "29900.0"
              }
            ],
            "normal_price_usd": "30.25",
            "offer_price_usd": "28.810000000000002"
          }
        }
      ]
    }
  ]
}
```

**`GET /products/available_entities/?ids=355272&countries=1`** (detalle por tienda)
```json
{
  "count": 1,
  "results": [
    {
      "product": { "id": 355272, "name": "Apple AirPods Pro 3 (MFHP4AM/A)" },
      "entities": [
        {
          "id": 2135831,
          "name": "AIRPODS PRO 3 (Blanco)",
          "store_id": 18,
          "sku": "2000408336167P",
          "external_url": "https://simple.ripley.cl/airpods-pro-3-2000408336167p",
          "condition": "https://schema.org/NewCondition",
          "is_visible": true,
          "currency_id": 1,
          "active_registry": {
            "id": 588132068,
            "timestamp": "2026-11-27T15:04:12.758085Z",
            "is_available": true,
            "normal_price": "249990.00",
            "offer_price": "219990.00",
            "cell_monthly_payment": null
          }
        }
      ]
    }
  ]
}
```

---

### 3.2 Knasta (`knasta.cl`)

1. **Carga inicial del listado (`/results?q=audifonos`):**
   - Servido vía **Next.js Pages Router SSR** detrás de `nginx/1.14.1` (sin Cloudflare). No realiza llamadas XHR de productos en el primer render porque todos los datos vienen en `<script id="__NEXT_DATA__">`.
   - Solo emite telemetría (`POST https://knasta.cl/cx?o=74208&p=6771975&r=us` y `POST /api/analytics`).
2. **Al filtrar por precio (`$ Desde = 20000`, `$ Hasta = 100000`):**
   - La URL cambia a `/results?q=audifonos&min_price=20000&max_price=100000`.
   - El cliente hace un `fetch` directo a la ruta de datos de Next.js:
     ```text
     GET https://knasta.cl/_next/data/c8f42da072aecfd64894bcced2c2f53cd6847ded/es/results.json?q=audifonos&min_price=20000&max_price=100000
     ```
   - Devuelve `page_size: 32`, `count: 7172`, `total_pages: 100`, facetas (`retails`, `brands`, `categories_tree`) y cada producto ya incluye precio actual, precio internet/tarjeta, precio habitual y URL directa del retail.
3. **Al abrir un producto (`/detail/paris/777462999/audifonos-bluetooth-freeclip-negro?q=audifonos`):**
   - El cliente solicita:
     ```text
     GET https://knasta.cl/_next/data/c8f42da072aecfd64894bcced2c2f53cd6847ded/es/detail/paris/777462999/audifonos-bluetooth-freeclip-negro.json?q=audifonos&slug=paris&slug=777462999&slug=audifonos-bluetooth-freeclip-negro
     ```
   - Agrega `specs[]`, `price_state` (calificación de oportunidad) y `dprices[]` (serie histórica de hasta 90 días).

#### Ejemplo de estructura JSON observada — Knasta

**`GET /_next/data/<BUILD_ID>/es/results.json?q=audifonos&min_price=20000&max_price=100000`**
```json
{
  "pageProps": {
    "initialData": {
      "q": "audifonos",
      "count": 7172,
      "page": 1,
      "page_size": 32,
      "total_pages": 100,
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
          "is_best_price": true,
          "descriptive": {
            "state": "OPPORTUNITY",
            "habitual_price": 66990,
            "historical_median": 66990
          }
        }
      ]
    }
  },
  "__N_SSP": true
}
```
*(Nota: cuando el producto no tiene precio diferenciado por tarjeta, `price_internet` y `price_card` vienen en `null` y el precio vigente está en `current_price`.)*

---

## 4. Verificación de Autenticación, WAF, `robots.txt` y Riesgos Operativos

### 4.1 Cookies, CSRF y Headers
- **SoloTodo:** Ningún endpoint de lectura de `api.solotodo.com` requirió cookies de sesión, `Authorization`, token CSRF ni `x-anonymous-id`. El único requisito observado fue enviar un `User-Agent` estándar (con `Python-urllib/3.x`, Cloudflare rechazó la petición con `HTTP 403` / `Error 1010: The site owner has blocked access based on your browser's signature`).
- **Knasta:** Ningún endpoint (`/_next/data/...` ni `/results`) requirió cookies, CSRF, `Referer`, `x-nextjs-data` ni `User-Agent` de navegador. La respuesta incluye `set-cookie: search=; Max-Age=0; Path=/` (borrado de cookie temporal), pero no es requerida en peticiones posteriores.

### 4.2 `robots.txt` Observados
- **`https://www.solotodo.cl/robots.txt`:** `Disallow: /search` (permite `/audifonos`, `/products/*`). `api.solotodo.com/robots.txt` devuelve `404`.
- **`https://knasta.cl/robots.txt`:** `Disallow: /api` y `Disallow: /redirect` (permite `/results`, `/detail/*`, `/_next/data/*`). Por esta razón, en el detalle de Knasta conviene extraer la URL del retail desde el parámetro `partner_url` sin hacer requests a `/redirect/...`.

### 4.3 Riesgo de Bloqueo: GitHub Actions vs. IP Local
- **SoloTodo (`api.solotodo.com`):**
  - **IP local:** Riesgo **Bajo** con ritmo moderado y `User-Agent` estándar. Las respuestas de `/categories/50/browse/` y `/products/available_entities/` tienen `cache-control: max-age=7200`, lo que favorece consultas espaciadas y en lote (`?ids=...&ids=...`).
  - **GitHub Actions (IPs de datacenter Azure):** Riesgo **Medio**. Cloudflare aplica puntuación de reputación por ASN; aunque hoy no exige Turnstile/JS challenge para `GET` simples, un cambio en las reglas de Cloudflare o ráfagas desde IPs compartidas de GitHub Actions puede devolver `403` / `429` o activar Managed Challenge.
- **Knasta (`knasta.cl`):**
  - **IP local:** Riesgo **Bajo**. Sin Cloudflare ni CDN WAF delante (sirve `nginx/1.14.1` directo).
  - **GitHub Actions:** Riesgo **Bajo-Medio**. No se observaron bloqueos por firma TLS/UA, pero al devolver `cache-control: no-store` y `x-cache-status: MISS`, cada consulta impacta al servidor de origen; sin throttling puede sufrir rate-limit por IP o roturas silenciosas (`404`) cuando cambie el `BUILD_ID` de Next.js.

---

## 5. Trazabilidad de Evidencia REA

| Escenario | Evidence ID (REA) | Cobertura / Omissions |
| :--- | :--- | :--- |
| SoloTodo `/headphones` (confirmación 404) | `ev_bba0b9e5713f7d617bd0a20851259003154c0c9f81913af3b276c8d08257a889` | 57 txs, 0 dropped |
| SoloTodo `/audifonos` + filtro precio + detalle `355272` | `ev_7f8cbd34d60ef55c4b31de32d2730d42b3488e1fb82192a62a944f43ca600dbe` | 223 txs, 0 dropped (`complete`) |
| SoloTodo producto `355272` directo | `ev_e60bab9466496091b9caa0da0007c34e52a74d834779d711792b170e86546c13` | 168 txs, 0 dropped (`complete`) |
| Knasta `/results?q=audifonos` inicial | `ev_ca4ce258a20cf87375c8bc3bf3d530296137755111a06623c3cf1993798af110` | 44 txs, 0 dropped |
| Knasta filtro `20000–100000` + detalle `paris/777462999` | `ev_5fd723b98307e124d7d8bffc07d66d4bd30bf767e66ac54f4b3e39d36a5425aa` | 85 txs, 0 dropped |
