"""
Scanner principal:
  1. Descarga la lista de TODOS los pares swap USDT de BingX (ordenados por volumen).
  2. Para cada par, baja las velas del timeframe configurado.
  3. Calcula UT Bot sobre las velas CONFIRMADAS (descarta la ultima si esta en curso).
  4. Si hay senal nueva (no reportada antes) -> mensaje a Telegram y, si
     TRADE_ENABLED=true, orden a mercado en BingX.
  5. Persiste el estado (posicion y ultima senal por simbolo) en JSON.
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
            "Scanner iniciado | interval=%s | TRADE_ENABLED=%s | MAX_SYMBOLS=%s",
            cfg.INTERVAL, cfg.TRADE_ENABLED, cfg.MAX_SYMBOLS or "todos",
        )
        while True:
            try:
                await self.scan_cycle()
            except Exception as e:  # noqa: BLE001
                log.exception("Error en ciclo de escaneo: %s", e)
            await asyncio.sleep(cfg.SCAN_INTERVAL_SEC)

    async def scan_cycle(self):
        # MAX_SYMBOLS > 0 -> top N por volumen 24h; 0 -> todos los pares USDT
        symbols = await self.bingx.swap_usdt_symbols(top_n=cfg.MAX_SYMBOLS)
        if cfg.SYMBOL_FILTER:
            symbols = [s for s in symbols if s in cfg.SYMBOL_FILTER]

        self._cycle_count += 1
        log.info("Ciclo #%d | %d simbolos", self._cycle_count, len(symbols))

        for symbol in symbols:
            try:
                await self.process_symbol(symbol)
            except BingXError as e:
                log.debug("%s: error API %s", symbol, e)
            except Exception as e:  # noqa: BLE001
                log.warning("%s: error %s", symbol, e)
            await asyncio.sleep(0.12)  # no saturar el rate limit publico

        self._save_state()

    def _interval_ms(self) -> int:
        unit = cfg.INTERVAL[-1].lower()
        try:
            n = int(cfg.INTERVAL[:-1])
        except ValueError:
            return 60_000
        mult = {"m": 60, "h": 3600, "d": 86400, "w": 604800}.get(unit, 60)
        return n * mult * 1000

    async def process_symbol(self, symbol: str):
        raw = await self.bingx.klines(symbol, cfg.INTERVAL, cfg.KLINE_LIMIT)
        if len(raw) < 30:
            return
        # descartar la ultima vela si aun no cerro (BingX envia la vela en curso)
        now_ms = int(time.time() * 1000)
        confirmed = raw[:-1] if raw[-1]["time"] + self._interval_ms() > now_ms else raw
        if len(confirmed) < 30:
            return

        candles = [Candle(**k) for k in confirmed]
        last = candles[-1]

        buy, sell, trail = utbot.scan_signals(candles, cfg.UT_MULT_BUY, cfg.UT_ATR_BUY)
        # El trailing de venta usa los parametros de venta; se combina cualquier senal.
        buy2, sell2, _ = utbot.scan_signals(candles, cfg.UT_MULT_SELL, cfg.UT_ATR_SELL)
        buy = buy or buy2
        sell = sell or sell2

        st = self.state.setdefault(symbol, {"pos": 0, "last_signal_bar": 0})
        if last.time <= st.get("last_signal_bar", 0):
            return  # senal de esta vela ya procesada

        side = None
        if buy and st["pos"] <= 0:
            side = "LONG"
        elif sell and st["pos"] >= 0:
            side = "SHORT"
        if side is None:
            return

        st["pos"] = 1 if side == "LONG" else -1
        st["last_signal_bar"] = last.time

        msg = (
            f"{'🟢' if side == 'LONG' else '🔴'} <b>UT Bot {side}</b> — {symbol}\n"
            f"Timeframe: {cfg.INTERVAL} | Precio: {last.close}\n"
            f"Trailing: {trail:.6f}\n"
            f"Hora vela: {time.strftime('%Y-%m-%d %H:%M', time.gmtime(last.time / 1000))} UTC"
        )
        await telegram.send_text(self.session, msg)

        if cfg.TRADE_ENABLED and self.bingx.api_key:
            await self._execute_trade(symbol, side, last.close)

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