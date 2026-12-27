"""Tests del cálculo de robustez (sin red)."""
import numpy as np
import pandas as pd
from helpers import run_module

from analizador.robustness import funding_r

H4 = 4 * 3_600_000


def _trade(direction, entry_time="2024-01-01 00:00", exit_time="2024-01-02 00:00"):
    return {"symbol": "XUSDT", "direction": direction, "entry": 100.0, "sl": 95.0 if direction == "LONG" else 105.0,
            "lev_scale": 1.0, "entry_time": pd.Timestamp(entry_time, tz="UTC"),
            "exit_time": pd.Timestamp(exit_time, tz="UTC")}


def test_funding_in_r_by_hand():
    # Cobros a las 08:00, 16:00 y 00:00 (+0,0003 c/u = 0,0009) dentro de (entrada, salida + 4h]
    rates = pd.Series([0.0003, 0.0003, 0.0003, 0.05],
                      index=pd.to_datetime(["2024-01-01 08:00", "2024-01-01 16:00",
                                            "2024-01-02 00:00", "2024-01-03 08:00"], utc=True))
    t = pd.DataFrame([_trade("LONG"), _trade("SHORT")])
    out = funding_r(t, {"XUSDT": rates}, fee_per_side=0.0007, bar_ms=H4)
    loss_long = 5 + (100 + 95) * 0.0007          # pérdida por unidad en SL con comisiones
    loss_short = 5 + (100 + 105) * 0.0007
    assert np.isclose(out[0], 0.0009 * 100 / loss_long)       # el largo paga
    assert np.isclose(out[1], -0.0009 * 100 / loss_short)     # el corto cobra
    assert out[0] < 0.02                                      # orden de magnitud: ~0,018 R


def test_funding_outside_trade_ignored():
    rates = pd.Series([0.01], index=pd.to_datetime(["2023-12-31 16:00"], utc=True))
    out = funding_r(pd.DataFrame([_trade("LONG")]), {"XUSDT": rates}, 0.0007, H4)
    assert out[0] == 0.0


if __name__ == "__main__":
    run_module(globals())
