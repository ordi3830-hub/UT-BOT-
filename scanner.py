"""
Scanner principal (UT Bot + ranking de las mejores senales):
  1. Descarga la lista de TODOS los pares swap USDT de BingX (o filtro/top-N).
  2. Para cada par, baja las velas del timeframe configurado (velas confirmadas).
  3. Calcula UT Bot y, si hay senal nueva, la puntua con signal_score() (0-100):
     fuerza del breakout vs ATR, volumen, tendencia EMA50/200 y RSI.
  4. Rankea TODAS las candidatas del ciclo y SOLO ENVIA las top TOP_SIGNALS
     (default 3; 0 = enviar todas). Las que no entran al top NO se marcan como
     procesadas: se re-evaluan en el siguiente ciclo.
  5. Envia mensaje a Telegram y, si TRADE_ENABLED=true, orden a mercado en BingX.
  6. Persiste el estado (posicion y ultima senal por simbolo) en JSON.
"""
import asyncio
import json
import logging
import os
import time

import aiohttp

import telegram
import utbot
from bingx import BingXClient, BingXError
from config import cfg
from utbot import Candle

log = logging.getLogger("scanner")


class Scanner:
    def __init__(self, session: aiohttp.ClientSession, bingx: BingXClient):
        self.session = session
        self.bingx = bingx
        # state[symbol] = {"pos": -1|0|1, "last_signal_bar": ms}
        self.state: dict = self._load_state()
        self._cycle_count = 0

    # ---------- estado ----------
    def _load_state(self) -> dict:
        try:
            with open(cfg.STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except (OSError, ValueError):
            pass
        return {}

    def _save_state(self):
        try:
            os.makedirs(os.path.dirname(cfg.STATE_FILE) or ".", exist_ok=True)
            with open(cfg.STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(self.state, f)
        except OSError as e:
            log.warning("No se pudo guardar estado: %s", e)

    # ---------- ciclo ----------
    async def run_forever(self):
        log.info(
            "Scanner iniciado | interval=%s | TRADE_ENABLED=%s | MAX_SYMBOLS=%s | TOP_SIGNALS=%s",
            cfg.INTERVAL, cfg.TRADE_ENABLED, cfg.MAX_SYMBOLS or "todos",
            cfg.TOP_SIGNALS or "todas",
        )
        while True:
            try:
                await self.scan_cycle()
            except Exception as e:  # noqa: BLE001
                log.exception("Error en ciclo de escaneo: %s", e)
            await asyncio.sleep(cfg.SCAN_INTERVAL_SEC)

    async def scan_cycle(self):
        self._cycle_count += 1

        # 1) Recolectar y rankear TODAS las senales candidatas del ciclo
        candidates = await self.collect_candidates()
        log.info("Ciclo #%d | %d senales candidatas", self._cycle_count, len(candidates))
        if not candidates:
            self._save_state()
            return

        # 2) Seleccionar solo las TOP_SIGNALS mejores (0 = todas)
        top = candidates if cfg.TOP_SIGNALS <= 0 else candidates[: cfg.TOP_SIGNALS]
        skipped = len(candidates) - len(top)
        if skipped > 0:
            log.info(
                "Top %d seleccionadas; %d descartadas (peor score enviado: %.1f)",
                len(top), skipped, top[-1]["score"],
            )

        # 3) Enviar solo las mejores
        for rank, cand in enumerate(top, start=1):
            await self._dispatch(cand, rank)

        self._save_state()

    async def collect_candidates(self) -> list:
        """Evalua todos los simbolos y devuelve candidatas rankeadas por score."""
        symbols = await self.bingx.swap_usdt_symbols(top_n=cfg.MAX_SYMBOLS)
        if cfg.SYMBOL_FILTER:
            symbols = [s for s in symbols if s in cfg.SYMBOL_FILTER]

        candidates = []
        for symbol in symbols:
            try:
                cand = await self._evaluate_symbol(symbol)
                if cand is not None:
                    candidates.append(cand)
            except BingXError as e:
                log.debug("%s: error API %s", symbol, e)
            except Exception as e:  # noqa: BLE001
                log.warning("%s: error %s", symbol, e)
            await asyncio.sleep(0.12)  # no saturar el rate limit publico

        candidates.sort(key=lambda c: c["score"], reverse=True)
        return candidates

    def _interval_ms(self) -> int:
        unit = cfg.INTERVAL[-1].lower()
        try:
            n = int(cfg.INTERVAL[:-1])
        except ValueError:
            return 60_000
        mult = {"m": 60, "h": 3600, "d": 86400, "w": 604800}.get(unit, 60)
        return n * mult * 1000

    async def _evaluate_symbol(self, symbol: str):
        """Devuelve una candidata {symbol, side, score, ...} o None.
        NO modifica estado ni envia nada (solo lectura)."""
        raw = await self.bingx.klines(symbol, cfg.INTERVAL, cfg.KLINE_LIMIT)
        if len(raw) < 30:
            return None
        # descartar la ultima vela si aun no cerro (BingX envia la vela en curso)
        now_ms = int(time.time() * 1000)
        confirmed = raw[:-1] if raw[-1]["time"] + self._interval_ms() > now_ms else raw
        if len(confirmed) < 30:
            return None

        candles = [Candle(**k) for k in confirmed]
        last = candles[-1]

        buy, sell, trail = utbot.scan_signals(candles, cfg.UT_MULT_BUY, cfg.UT_ATR_BUY)
        # El trailing de venta usa los parametros de venta; se combina cualquier senal.
        buy2, sell2, trail2 = utbot.scan_signals(candles, cfg.UT_MULT_SELL, cfg.UT_ATR_SELL)
        buy = buy or buy2
        sell = sell or sell2
        if sell and not buy and trail2 is not None:
            trail = trail2

        st = self.state.get(symbol) or {"pos": 0, "last_signal_bar": 0}
        if last.time <= st.get("last_signal_bar", 0):
            return None  # senal de esta vela ya procesada/enviada

        side = None
        if buy and st["pos"] <= 0:
            side = "LONG"
        elif sell and st["pos"] >= 0:
            side = "SHORT"
        if side is None:
            return None

        score = utbot.signal_score(candles, side, trail, cfg.UT_ATR_BUY)
        return {
            "symbol": symbol,
            "side": side,
            "score": score,
            "price": last.close,
            "trail": trail,
            "bar_time": last.time,
        }

    async def _dispatch(self, cand: dict, rank: int):
        """Marca la senal como procesada, envia Telegram y ejecuta orden si aplica."""
        symbol = cand["symbol"]
        side = cand["side"]

        st = self.state.setdefault(symbol, {"pos": 0, "last_signal_bar": 0})
        if cand["bar_time"] <= st.get("last_signal_bar", 0):
            return  # ya procesada (doble dispatch improbable, pero seguro)
        st["pos"] = 1 if side == "LONG" else -1
        st["last_signal_bar"] = cand["bar_time"]

        medal = {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, "🏅")
        msg = (
            f"{medal} <b>TOP {rank} — UT Bot {side}</b> — {symbol}\n"
            f"Score: <b>{cand['score']:.1f}</b>/100\n"
            f"Timeframe: {cfg.INTERVAL} | Precio: {cand['price']}\n"
            f"Trailing: {cand['trail']:.6f}\n"
            f"Hora vela: {time.strftime('%Y-%m-%d %H:%M', time.gmtime(cand['bar_time'] / 1000))} UTC"
        )
        await telegram.send_text(self.session, msg)
        log.info("ENVIADA top %d | %s %s | score %.1f", rank, symbol, side, cand["score"])

        if cfg.TRADE_ENABLED and self.bingx.api_key:
            await self._execute_trade(symbol, side, cand["price"])

    async def _execute_trade(self, symbol: str, side: str, price: float):
        """Cierra la posicion contraria (si existe) y abre la nueva a mercado."""
        try:
            size = round(cfg.ORDER_NOTIONAL_USDT / max(price, 1e-12), 4)
            if size <= 0:
                return
            pos_side = "LONG" if side == "LONG" else "SHORT"
            close_side = "BUY" if side == "LONG" else "SELL"
            old_side = "SHORT" if side == "LONG" else "LONG"
            try:
                await self.bingx.place_market_order(symbol, close_side, old_side, size)
                log.info("%s: cerrada posicion %s", symbol, old_side)
            except BingXError as e:
                # Si no habia posicion contraria, la API puede rechazarlo; continuamos.
                log.info("%s: nada que cerrar (%s)", symbol, e)
            await self.bingx.place_market_order(symbol, side, pos_side, size)
            log.info("%s: abierta posicion %s size=%s", symbol, pos_side, size)
            await telegram.send_text(
                self.session,
                f"✅ <b>Orden ejecutada</b> {symbol} {pos_side} size={size} "
                f"(apalancamiento x{cfg.LEVERAGE})",
            )
        except BingXError as e:
            log.error("%s: error ejecutando orden: %s", symbol, e)
            await telegram.send_text(self.session, f"⚠️ Error de orden en {symbol}: {e}")