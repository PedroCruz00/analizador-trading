"""Tests del modelo local (sin red; datos sintéticos)."""
import numpy as np
import pandas as pd
from helpers import run_module

from analizador import local_model as L


def _synthetic(n, seed, edge):
    rng = np.random.default_rng(seed)
    df = pd.DataFrame({f: rng.choice(["a", "b", "c"], n) for f in L.FEATURES})
    df["senal_estrategia"] = rng.choice(["compra", "venta"], n)
    p_win = 0.5 + np.where(df["volatilidad"] == "a", edge, -edge / 2)   # señal plantada en una variable
    df["R"] = np.where(rng.random(n) < p_win, 0.95, -1.0)
    df["entry_time"] = pd.date_range("2023-01-01", periods=n, freq="4h", tz="UTC")
    df["pool"] = np.where(np.arange(n) % 2, "supervivientes", "retirados")
    return df


def test_detects_planted_signal_out_of_sample():
    train, test = _synthetic(6000, 1, 0.25), _synthetic(6000, 2, 0.25)
    model = L.fit(train)
    res = L.evaluate_test(test, L.score(model, test))
    assert res["veredicto"] == "APORTA", res["criterios"]
    assert L.top_coefficients(model, 1)[0][0].startswith("volatilidad")


def test_no_signal_is_rejected():
    train, test = _synthetic(6000, 3, 0.0), _synthetic(6000, 4, 0.0)
    res = L.evaluate_test(test, L.score(L.fit(train), test))
    assert res["veredicto"] == "NO APORTA"


def test_delisted_split_is_disjoint_and_stable():
    syms = [f"S{i}USDT" for i in range(96)]
    a, b = L.split_delisted(syms)
    assert not a & b and len(a | b) == 96 and len(a) == 48
    assert L.split_delisted(list(reversed(syms))) == (a, b)        # no depende del orden


def test_btc_alignment():
    t = pd.to_datetime(["2024-01-01 00:00", "2024-01-01 04:00", "2024-01-01 08:00"], utc=True)
    regime = pd.DataFrame({"btc_tendencia": ["alcista", "bajista", "alcista"],
                           "btc_impulso_7d": ["subida", "caida", "plano"]}, index=t)
    df = pd.DataFrame({"signal_time": [t[0], t[1], pd.Timestamp("2025-01-01", tz="UTC")],
                       "senal_estrategia": ["compra", "compra", "venta"]})
    out = L.add_btc(df, regime)
    assert list(out["alineacion_btc"]) == ["a_favor", "en_contra", "sin_datos"]


if __name__ == "__main__":
    run_module(globals())
