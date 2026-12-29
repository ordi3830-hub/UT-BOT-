# BingX UT Bot — Señales a Telegram + Trading automatizado en Railway

Bot en Python que replica la lógica **UT Bot** de tu Pine Script de TradingView:

- Escanea **TODOS los pares perpetual (swap) USDT de BingX** (o una lista filtrada).
- Detecta señales **LONG/SHORT** en velas **confirmadas** (sin repintar).
- Envía las señales a **Telegram**.
- Opcionalmente **ejecuta órdenes reales** en BingX (`TRADE_ENABLED=true`).
- Diseñado para correr 24/7 en **Railway** (servidor con health-check).

> ⚠️ **ADVERTENCIA — DINERO REAL**: el trading de criptomonedas con
> apalancamiento puede hacer que **pierdas todo tu capital**. Este bot es
> herramientas, no asesoría financiera. Empieza en modo señales
> (`TRADE_ENABLED=false`), luego prueba con `ORDER_NOTIONAL_USDT` mínimo y
> solo activa el trading real cuando conozcas perfectamente su comportamiento.

---

## Estructura

```
(root del repositorio — subir TODO suelto a la raiz de GitHub)
├── Dockerfile          # imagen para Railway
├── requirements.txt    # aiohttp, python-dotenv
├── .env.example        # plantilla de configuracion (copiala a .env)
├── .gitignore
├── main.py             # servidor HTTP (health) + arranca el scanner
├── scanner.py          # escaneo de todos los simbolos, estado, ordenes
├── utbot.py            # logica UT Bot (ATR Wilder + trailing + cruce)
├── bingx.py            # API publica y firmada (HMAC-SHA256) de BingX
├── telegram.py         # envio de mensajes
└── config.py           # configuracion por variables de entorno
```

**Importante para Railway**: el `Dockerfile` y `requirements.txt` deben estar en
la RAIZ del repositorio (no dentro de una subcarpeta). Al subir a GitHub, sube
el CONTENIDO de esta carpeta, no la carpeta en si.

---

## 1) Configurar BingX

1. Entra en BingX → **Usuario → API Management → Create API Key**.
2. Elige permisos de **Futuros/Perpetual swaps** (marca "Trade"; NO aktives retiros).
3. Configura **IP whitelist** con la IP de Railway si es posible (más seguro).
4. Guarda `API Key` y `Secret Key` — los usarás en las variables de entorno.
5. En tu cuenta de BingX, activa **Perpetual Swaps USDT-M** y deposita USDT en el
   contrato de futuros si vas a operar con dinero real.

## 2) Configurar Telegram

1. En Telegram, habla con **@BotFather** → `/newbot` → copia el **token**.
2. Envía cualquier mensaje a tu nuevo bot y visita:
   `https://api.telegram.org/bot<TU_TOKEN>/getUpdates` → copia el `chat_id`.

## 3) Probar en local (opcional pero recomendado)

```bash
cd bingx-utbot
python -m venv .venv
.venv\Scripts\activate        # Windows  (Linux/Mac: source .venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env        # (Linux/Mac: cp .env.example .env) y edítalo
python src/main.py
```

Verás logs tipo:

```
INFO [scanner] Ciclo #1 | 320 simbolos
🟢 <b>UT Bot LONG</b> — BTC-USDT ...   <- llega a tu Telegram
```

Para probar solo unos pares: `SYMBOL_FILTER=BTC-USDT,ETH-USDT` y
`SCAN_INTERVAL_SEC=30`.

## 4) Desplegar en Railway

1. Sube la carpeta a un repositorio de GitHub.
2. En [railway.app](https://railway.app) → **New Project → Deploy from GitHub repo**.
3. Railway detecta el `Dockerfile` automáticamente.
4. En **Variables** agrega (Production):

   | Variable | Ejemplo |
   |---|---|
   | `BINGX_API_KEY` | tu api key |
   | `BINGX_API_SECRET` | tu secret |
   | `TELEGRAM_BOT_TOKEN` | 123456:ABC... |
   | `TELEGRAM_CHAT_ID` | 987654321 |
   | `TRADE_ENABLED` | `false` primero, `true` cuando confíes |
   | `CANDLE_INTERVAL` | `5m` |
   | `MAX_SYMBOLS` | `0` (todos) o p. ej. `50` |
   | `SCAN_INTERVAL_SEC` | `60` |
   | `ORDER_NOTIONAL_USDT` | `50` |
   | `LEVERAGE` | `3` |
   | `STATE_FILE` | `/data/state.json` (usa un Volume de Railway para persistencia) |

5. Deploy. El health-check `/` mantiene el servicio vivo.

**Nota**: en Railway el sistema de archivos es efímero; para no perder el estado
de posiciones entre redepliegues, monta un **Volume** en `/data` y usa
`STATE_FILE=/data/state.json`.

---

## Parámetros (equivalen a tu Pine Script)

| Variable | Pine | Default |
|---|---|---|
| `UT_MULT_BUY` / `UT_ATR_BUY` | Buy Sensitivity / Buy ATR Period | 2 / 1 |
| `UT_MULT_SELL` / `UT_ATR_SELL` | Sell Sensitivity / Sell ATR Period | 2 / 1 |
| `CANDLE_INTERVAL` | timeframe del gráfico | `5m` |
| `MAX_SYMBOLS` | — | `0` = todos los pares USDT |

## Cómo funciona la señal

1. Cada ciclo baja ~300 velas por par y descarta la vela en curso.
2. Calcula ATR(14… config) con suavizado Wilder y el trailing stop UT Bot.
3. Señal = cruce del close sobre/bajo el trailing **en la última vela confirmada**,
   alternando lado (long ↔ short), igual que `posState` en tu Pine Script.
4. Cada vela solo dispara **una** señal (estado persistido por símbolo).
4. Cada vela solo dispara **una** señal (estado persistido por símbolo).

## 🏆 Selección de las mejores señales (TOP_SIGNALS)

En cada ciclo el bot **no envía todas las señales**: primero recolecta TODAS
las candidatas del scan, las puntúa con un score 0–100 y **solo envía las N
mejores** (default `TOP_SIGNALS=3`; pon `0` para enviar todas).

El score pondera 4 cualidades (función `signal_score()` en `utbot.py`):

| Componente | Puntos | Qué mide |
|---|---|---|
| Fuerza del breakout | 40 | Distancia close↔trailing en unidades de ATR (tope 3 ATR) |
| Volumen | 25 | Volumen de la vela señal vs su media de 20 periodos (tope 2×) |
| Tendencia | 20 | Acuerdo con EMA50/EMA200 (precio y cruce de EMAs a favor) |
| Momentum RSI | 15 | RSI(14) a favor de la dirección, con castigo en extremos |

- Las señales que **no** entraron al top NO se marcan como procesadas: se
  re-evalúan en el siguiente ciclo por si mejoran su puntuación.
- El mensaje de Telegram incluye medalla (🥇🥈🥉), posición TOP y el score.
- Si `TRADE_ENABLED=true`, solo se ejecutan órdenes de las TOP N enviadas.

## Limitaciones conocidas

- El tamaño de orden se calcula como `ORDER_NOTIONAL_USDT / precio` redondeado a
  4 decimales; según el par, BingX puede requerir otra precisión (`volUnit`).
  Si una orden es rechazada por precisión, ajusta el tamaño manualmente o
  amplía `bingx.py`.
- El modo hedge/one-way de tu cuenta de BingX afecta el parámetro `positionSide`;
  el bot usa `LONG`/`SHORT` (modo hedge, que es el default en perpetuals).
- No hay gestión de stop-loss/take-profit más allá del trailing del propio UT Bot.

## Seguridad

- **Nunca subas el `.env` a GitHub** (ya está en `.gitignore`).
- API keys solo con permiso de trading, sin retiros.
- Empieza con montos mínimos y revisa las órdenes ejecutadas en el historial de BingX.