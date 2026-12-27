"""Utilidades compartidas por los tests: datos sintéticos, snapshots y clientes falsos."""
import os
import sys
import traceback
from decimal import Decimal

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analizador.config import AppConfig, MomentumConfig
from analizador.data.binance import BookSummary, SymbolFilters
from analizador.data.snapshot import MarketSnapshot
from analizador.jev import JevDecision
from analizador.muse import MuseReview
from analizador.strategies import get_strategy

FILTERS = SymbolFilters(tick_size=Decimal("0.01"), step_size=Decimal("0.001"),
                        min_qty=Decimal("0.001"), max_qty=Decimal("1000"),
                        min_notional=Decimal("5"))


def make_ohlcv(n, seed=0, start="2024-01-01", freq="15min"):
    rng = np.random.default_rng(seed)
    rets = rng.normal(0, 0.004, n)
    price = 100 * np.exp(np.cumsum(rets))
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    high = price * (1 + np.abs(rng.normal(0, 0.003, n)))
    low = price * (1 - np.abs(rng.normal(0, 0.003, n)))
    open_ = np.concatenate([[price[0]], price[:-1]])
    vol = rng.uniform(100, 1000, n)
    close_time = idx + (idx[1] - idx[0]) - pd.Timedelta(milliseconds=1)
    return pd.DataFrame({"open": open_, "high": np.maximum(high, np.maximum(open_, price)),
                         "low": np.minimum(low, np.minimum(open_, price)),
                         "close": price, "volume": vol, "close_time": close_time},
                        index=idx)


def _snapshot(df_signal, df_trend, t, symbol, with_book=True):
    sig = df_signal.iloc[:t + 1]
    last_close = sig["close_time"].iloc[-1]
    trend = df_trend[df_trend["close_time"] <= last_close]
    price = float(sig["close"].iloc[-1])
    book = BookSummary(price - 0.01, price + 0.01, 10.0, 10.0) if with_book else None
    return MarketSnapshot(symbol=symbol, df_signal=sig, df_trend=trend, book=book,
                          funding={"funding_rate": 0.0001, "mark_price": price} if with_book else None,
                          filters=FILTERS, fetched_at=last_close)


def find_snapshot(direction=None, seed=0, symbol="TESTUSDT", with_book=True):
    """Snapshot sintético cuya última vela da señal en `direction` (o ninguna si None)."""
    cfg = MomentumConfig()
    strategy = get_strategy("momentum_4h")
    df = make_ohlcv(900, seed=seed, freq="4h")
    prepared = strategy.prepare(df, df, cfg)
    for t in range(250, len(df)):
        sig = strategy.evaluate_at(prepared, t, cfg, stop_early=False).signal
        if (sig["direction"] if sig else None) == direction:
            return _snapshot(df, df, t, symbol, with_book)
    raise AssertionError(f"no se encontró snapshot con dirección {direction}")


def momentum_cfg(model: bool = False, jev: bool = True) -> AppConfig:
    """Config de momentum para tests. Sin el modelo local por defecto: así el test no depende
    del archivo modelos/*.json ni pide velas de BTC por red. jev=False refleja la app real."""
    import dataclasses
    cfg = AppConfig()
    return dataclasses.replace(cfg, modelo_local=dataclasses.replace(cfg.modelo_local, enabled=model),
                               jev=dataclasses.replace(cfg.jev, enabled=jev))


def app_config(**sections) -> AppConfig:
    cfg = AppConfig()
    for name, changes in sections.items():
        import dataclasses
        setattr(cfg, name, dataclasses.replace(getattr(cfg, name), **changes))
    return cfg


class FakeJev:
    def __init__(self, probs):
        self.probs, self.calls = probs, 0

    def decide(self, categories, context=None):
        self.calls += 1
        self.last_context = context
        return JevDecision(probs=dict(self.probs), model_version="fake-jev")


class FakeMuse:
    def __init__(self, verdict="confirma", error=None):
        self.verdict, self.error, self.calls = verdict, error, 0

    def review(self, req):
        self.calls += 1
        if self.error:
            raise self.error
        return MuseReview(verdict=self.verdict, regime="tendencia", note="nota", risks=(),
                          model_version="fake-muse", prompt_version="1",
                          input_tokens=90, output_tokens=30)


def run_module(globals_):
    fns = [v for k, v in sorted(globals_.items()) if k.startswith("test_") and callable(v)]
    passed = 0
    for fn in fns:
        try:
            fn()
            print(f"PASS {fn.__name__}")
            passed += 1
        except Exception:
            print(f"FAIL {fn.__name__}")
            traceback.print_exc()
    print(f"\n{passed}/{len(fns)} tests OK")
    return passed == len(fns)
