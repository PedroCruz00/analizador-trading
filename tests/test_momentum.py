"""Tests de momentum_4h y del registro de estrategias."""
import json

import numpy as np
import pandas as pd
from helpers import FakeJev, FakeMuse, make_ohlcv, momentum_cfg, run_module

from analizador.backtest import run_variants
from analizador.config import AppConfig, MomentumConfig, STRATEGY_CONFIGS
from analizador.data.binance import BookSummary
from analizador.data.snapshot import MarketSnapshot
from analizador.metrics import NullLog
from analizador.pipeline import Analyzer
from analizador.strategies import STRATEGIES, get_strategy, strategy_for
from analizador.strategy_base import SIGNAL_KEYS

CFG = MomentumConfig()
MOM = get_strategy("momentum_4h")


def _data(n=900, seed=3):
    # Paso más grande que en 15m para que el RSI visite los extremos a menudo
    df = make_ohlcv(n, seed=seed, freq="4h")
    return df, df.copy()          # TF de tendencia = TF de señal (4h)


def test_registry_matches_configs():
    assert set(STRATEGIES) == set(STRATEGY_CONFIGS) == {"momentum_4h"}
    assert strategy_for(MomentumConfig()) is MOM


def test_no_lookahead():
    df, trend = _data()
    full = MOM.prepare(df, trend, CFG)
    signals = 0
    for t in range(CFG.signal_window, len(df) - 1, 7):
        # Con 200 velas futuras presentes...
        with_future = MOM.evaluate_at(full, t, CFG).signal
        # ...y sin ninguna vela futura (solo velas cerradas hasta t)
        cut = df.iloc[:t + 1]
        without = MOM.generate_signal(cut, trend[trend["close_time"] <= cut["close_time"].iloc[-1]], CFG)
        assert with_future == without, t
        signals += with_future is not None
    assert signals > 5


def test_categories_coherent_with_signal():
    df, trend = _data()
    prepared = MOM.prepare(df, trend, CFG)
    seen = set()
    for t in range(CFG.signal_window - 1, len(df) - 1):
        ev = MOM.evaluate_at(prepared, t, CFG, stop_early=False)
        cats = MOM.categories(ev, AppConfig().features)
        expected = {"LONG": ("sobrecompra", "compra"), "SHORT": ("sobreventa", "venta"),
                    None: ("neutral", "ninguna")}[ev.signal["direction"] if ev.signal else None]
        assert (cats["rsi"], cats["senal_estrategia"]) == expected, (t, cats, ev.indicators)
        assert cats["tendencia"] in ("alcista", "bajista")
        seen.add(cats["rsi"])
    assert seen == {"sobrecompra", "sobreventa", "neutral"}


def test_threshold_boundary_is_inclusive():
    df, trend = _data(120)
    prepared = MOM.prepare(df, trend, CFG)
    t = 100
    for rsi_value, side, zone in ((70.0, "LONG", "sobrecompra"), (30.0, "SHORT", "sobreventa"),
                                  (69.99, None, "neutral")):
        prepared.iloc[t, prepared.columns.get_loc("rsi")] = rsi_value
        ev = MOM.evaluate_at(prepared, t, CFG)
        assert (ev.signal["direction"] if ev.signal else None) == side
        assert MOM.categories(ev, AppConfig().features)["rsi"] == zone


def test_extract_categories_matches_last_candle():
    df, trend = _data()
    cats = MOM.extract_categories(df, trend, CFG)
    sig = MOM.generate_signal(df, trend, CFG)
    assert cats["senal_estrategia"] == ("compra" if sig and sig["direction"] == "LONG"
                                        else "venta" if sig else "ninguna")


def test_signal_schema_and_symmetric_levels():
    df, trend = _data()
    prepared = MOM.prepare(df, trend, CFG)
    sigs = MOM.signals_for_variants(prepared, [CFG])[0]
    assert sigs
    for sig in sigs.values():
        assert set(SIGNAL_KEYS) <= set(sig)
        d = CFG.k_atr * sig["atr"]
        s = 1 if sig["direction"] == "LONG" else -1
        assert np.isclose(sig["sl"], sig["price"] - s * d) and np.isclose(sig["tp1"], sig["price"] + s * d)
        assert sig["rr"] == 1.0 and sig["score"] is None


def test_backtest_runs_with_momentum():
    df, trend = _data()
    data = {"AUSDT": {"4h": df}}      # señal y tendencia comparten TF
    res = run_variants(data, [CFG], workers=1)[0]
    t = res["trades"]
    assert len(t) > 0
    assert t["bars_held"].max() <= CFG.timeout_bars
    assert t["R"].min() >= -1.0 - 1e-9
    assert set(t["exit_reason"]) <= {"sl", "sl_first", "tp1", "timeout"}
    assert set(res["breakdowns"]["by_score"]["score_bucket"]) == {"sin score"}


def _snapshot_4h(direction):
    df, trend = _data()
    prepared = MOM.prepare(df, trend, CFG)
    for t in range(CFG.signal_window, len(df)):
        sig = MOM.evaluate_at(prepared, t, CFG).signal
        if (sig["direction"] if sig else None) == direction:
            cut = df.iloc[:t + 1]
            price = float(cut["close"].iloc[-1])
            return MarketSnapshot("TESTUSDT", cut, cut, BookSummary(price - 0.01, price + 0.01, 1, 1),
                                  {"funding_rate": 0.0001, "mark_price": price}, None,
                                  cut["close_time"].iloc[-1])
    raise AssertionError(direction)


def test_card_end_to_end_with_momentum():
    cfg = momentum_cfg()
    for direction, side in (("LONG", "compra"), ("SHORT", "venta"), (None, "esperar")):
        snap = _snapshot_4h(direction)
        probs = {"compra": 0.1, "venta": 0.1, "esperar": 0.8}
        if side != "esperar":
            probs = {side: 0.7, "esperar": 0.2, ("venta" if side == "compra" else "compra"): 0.1}
        a = Analyzer(cfg, jev=FakeJev(probs), muse=FakeMuse(),
                     fetch=lambda s, c, with_book=True: snap, log=NullLog())
        c = a.analyze("TESTUSDT")
        assert c.direction == side, (direction, c.reasons)
        assert c.timeframe == "4h" and c.strategy_score is None
        assert {"senal_estrategia", "rsi", "tendencia", "presion_libro"} <= set(c.categories)
        assert c.versions["estrategia"].startswith("momentum_4h@")
        assert "NO-GO" in c.notice            # aviso propio de la estrategia
        if side != "esperar":
            assert c.plan is not None and c.reasons[0].startswith("Estrategia momentum RSI 4h")
        json.dumps(c.to_dict())


if __name__ == "__main__":
    run_module(globals())
