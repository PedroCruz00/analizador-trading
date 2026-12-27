"""Chequeo de ausencia de look-ahead.

La señal en t no debe cambiar si se agregan velas futuras. Esto se cumple si
los indicadores son causales (calcular sobre la serie completa y cortar [:t+1]
da lo mismo que calcular sobre el corte) y si generate_signal solo lee <= t.
"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analizador.config import MomentumConfig
from analizador.strategies import get_strategy

CFG = MomentumConfig()
MOM = get_strategy("momentum_4h")


def _make_ohlcv(n, seed=0, start="2024-01-01", freq="4h"):
    rng = np.random.default_rng(seed)
    rets = rng.normal(0, 0.004, n)
    price = 100 * np.exp(np.cumsum(rets))
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    high = price * (1 + np.abs(rng.normal(0, 0.003, n)))
    low = price * (1 - np.abs(rng.normal(0, 0.003, n)))
    open_ = np.concatenate([[price[0]], price[:-1]])
    vol = rng.uniform(100, 1000, n)
    close_time = idx + (idx[1] - idx[0])
    return pd.DataFrame({"open": open_, "high": np.maximum(high, np.maximum(open_, price)),
                         "low": np.minimum(low, np.minimum(open_, price)),
                         "close": price, "volume": vol, "close_time": close_time},
                        index=idx)


def test_indicators_slice_invariant():
    df = _make_ohlcv(600, seed=1)
    full = MOM.prepare(df, df, CFG)
    t = 400
    cut = df.iloc[:t + 1]
    partial = MOM.prepare(cut, cut, CFG)
    for col in ["rsi", "atr", "adx", "vol_ratio", "extension_atr", "trend_ema"]:
        a = full[col].iloc[t]
        b = partial[col].iloc[-1]
        assert np.isclose(a, b, rtol=1e-9, atol=1e-9), f"{col}: {a} != {b}"


def test_signal_unchanged_with_future_candles():
    df = _make_ohlcv(600, seed=7)

    def signal_at(source, t):
        return MOM.evaluate_at(MOM.prepare(source, source, CFG), t, CFG, stop_early=False).signal

    signals = 0
    for t in range(120, 180):
        sig_full = signal_at(df, t)                                 # con velas futuras presentes
        sig_trunc = signal_at(df.iloc[:t + 1], t)                   # sin ninguna vela futura
        assert sig_full == sig_trunc, t
        signals += sig_full is not None
    assert signals > 0


if __name__ == "__main__":
    import traceback
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = 0
    for fn in fns:
        try:
            fn(); print(f"PASS {fn.__name__}"); passed += 1
        except Exception:
            print(f"FAIL {fn.__name__}"); traceback.print_exc()
    print(f"\n{passed}/{len(fns)} tests OK")
