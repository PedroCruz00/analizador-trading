"""Tests del motor de backtest (sin red)."""
import numpy as np
import pandas as pd
from helpers import make_ohlcv, run_module

from analizador.backtest import (grid_search, prepare, run_portfolio, run_variants,
                                 signals_for_variants, simulate_trade)
from analizador.config import MomentumConfig
from analizador.strategies import get_strategy

CFG = MomentumConfig()
MOM = get_strategy("momentum_4h")


def _bars(highs, lows, closes):
    return np.array(highs, float), np.array(lows, float), np.array(closes, float)


def test_sl_loses_exactly_one_r_with_fees():
    # Dimensionado como en vivo: pérdida en SL con comisiones = 1R
    h, l, c = _bars([101, 100.5], [99.5, 98.0], [100, 98.5])
    res = simulate_trade(h, l, c, 1, "LONG", entry=100.0, sl=99.0, tp1=102.0, tp2=104.0,
                         cfg=CFG)
    assert res["exit_reason"] == "sl" and abs(res["R"] + 1.0) < 1e-12


def test_tp1_net_of_fees():
    h, l, c = _bars([101, 102.5], [99.5, 99.8], [100, 102])
    res = simulate_trade(h, l, c, 1, "LONG", 100.0, 99.0, 102.0, 104.0, CFG)
    assert res["exit_reason"] == "tp1"
    assert 1.5 < res["R"] < 2.0          # 2R bruto menos comisiones


def test_same_bar_sl_first():
    h, l, c = _bars([101, 103], [99.5, 98.0], [100, 100])
    res = simulate_trade(h, l, c, 1, "SHORT", 100.0, 101.0, 98.5, 97.0, CFG)
    assert res["exit_reason"] == "sl_first" and res["R"] < 0


def test_tiny_stop_is_capped_by_leverage():
    # Stop a 0.01 %: el tamaño para perder 1R exigiría un apalancamiento enorme
    h, l, c = _bars([100.2, 100.1], [99.8, 99.0], [100, 99.5])
    res = simulate_trade(h, l, c, 1, "LONG", 100.0, 99.99, 100.05, 100.1, CFG)
    assert res["lev_scale"] < 1
    assert res["R"] > -1.0               # nunca peor que -1R en SL


def _prepared():
    df = make_ohlcv(600, seed=5, freq="4h")
    return prepare(df, df, CFG)


def test_cached_signals_match_per_candle_evaluation():
    prepared = _prepared()
    cached = signals_for_variants(prepared, [CFG])[0]
    naive = {}
    for t in range(CFG.signal_window - 1, len(prepared) - 1):
        s = MOM.evaluate_at(prepared, t, CFG, stop_early=False).signal
        if s:
            naive[t] = s
    assert cached.keys() == naive.keys() and len(naive) > 0
    assert all(cached[t] == naive[t] for t in naive)


def test_variants_differ():
    a, b = signals_for_variants(_prepared(), [CFG, CFG.copy_with(rsi_threshold=75.0)])
    assert set(b) <= set(a) and len(b) < len(a)


def test_portfolio_concurrency():
    t0 = pd.Timestamp("2026-01-01", tz="UTC")
    mk = lambda sym, start, end, score=5: {  # noqa: E731
        "symbol": sym, "entry_time": t0 + pd.Timedelta(minutes=start),
        "exit_time": t0 + pd.Timedelta(minutes=end), "R": 1.0, "score": score}
    trades = [mk("A", 0, 60), mk("A", 15, 30), mk("B", 15, 90), mk("C", 30, 45), mk("C", 75, 80)]
    out = run_portfolio(trades, CFG)
    taken = list(zip(out["symbol"], out["entry_time"].map(lambda x: int((x - t0).seconds / 60))))
    # A@15 rechazado (1 por símbolo), C@30 rechazado (máx. 2), C@75 aceptado (A ya cerró)
    assert sorted(taken) == [("A", 0), ("B", 15), ("C", 75)]


def test_grid_search_runs_offline():
    data = {s: {"4h": make_ohlcv(700, seed=i, freq="4h")} for i, s in enumerate(["AUSDT", "BUSDT"])}
    table = grid_search(data, CFG, {"rsi_threshold": [65.0, 70.0], "k_atr": [1.0, 1.5]},
                        workers=1, min_trades=1)
    assert len(table) == 4
    assert {"is_exp_R", "oos_exp_R", "fiable"} <= set(table.columns)
    res = run_variants(data, [CFG], workers=1)[0]
    assert res["metrics"]["n_trades"] > 0
    assert res["trades"]["R"].min() >= -1.0 - 1e-9     # con el dimensionado nuevo


if __name__ == "__main__":
    run_module(globals())
