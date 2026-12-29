"""Prueba rapida de la logica UT Bot (datos sinteticos)."""
import utbot
from utbot import Candle


def make_candles():
    """Baja suave -> subida fuerte -> bajada: debe generar BUY y luego SELL."""
    cs = []
    px = 100.0
    drifts = ([-0.002] * 120) + ([0.004] * 60) + ([-0.004] * 60)
    t = 0
    for d in drifts:
        px *= 1 + d
        cs.append(Candle(t, px * 0.999, px * 1.003, px * 0.997, px, 1000))
        t += 1
    return cs


def signals_over_time(cs, mult=2.0, period=1):
    """Escanea prefijos y devuelve las senales detectadas en cada barra final."""
    buys, sells = [], []
    for n in range(30, len(cs) + 1):
        b, s, tr = utbot.scan_signals(cs[:n], mult, period)
        if b:
            buys.append(n - 1)
        if s:
            sells.append(n - 1)
    return buys, sells


def main():
    cs = make_candles()
    buys, sells = signals_over_time(cs)
    print("BUYS en barras:", buys)
    print("SELLS en barras:", sells)

    assert buys, "debio haber senal BUY tras la reversion alcista"
    assert sells, "debio haber senal SELL tras la reversion bajista"
    # La primera senal debe ser BUY (venimos de bajada) y luego SELL
    assert buys[0] < sells[0], "orden esperado: BUY primero, luego SELL"

    # Tendencia monotona alcista: close ya esta sobre el trailing -> sin senal
    up = []
    px = 100.0
    for t in range(200):
        px *= 1.005
        up.append(Candle(t, px * 0.999, px * 1.002, px * 0.998, px, 1))
    b, s, tr = utbot.scan_signals(up, 2.0, 1)
    assert not b and not s and tr is not None, "en subida continua no debe crucezar"

    # ATR sanity: con velas de rango fijo, ATR ~ rango
    print("UTBOT_TEST_OK")


if __name__ == "__main__":
    main()