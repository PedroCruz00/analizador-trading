"""Tests de la medición de Jev (sin red, sin llamadas reales)."""
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
from helpers import run_module

from analizador import jev_eval as E
from analizador.jev import JevDecision


def _df(n=5000, signal=0.6, seed=0):
    rng = np.random.default_rng(seed)
    p = rng.uniform(0.2, 0.8, n)
    # R ligado a p (signal) + ruido; trades a lo largo de ~2 años
    win = rng.random(n) < (0.5 + signal * (p - 0.5))
    r = np.where(win, 0.95, -1.0)
    t = pd.Series(pd.date_range("2024-01-01", periods=n, freq="3h", tz="UTC"))
    return pd.DataFrame({"R": r, "p_side": p, "entry_time": t,
                         "pool": np.where(np.arange(n) % 2, "supervivientes", "retirados")})


def test_terciles_balanced_with_ties():
    t = E._terciles(np.array([0.5] * 9))
    assert sorted(np.bincount(t)) == [3, 3, 3]


def test_detects_useful_jev():
    res = E.evaluate(_df(signal=0.8))
    assert res["veredicto"] == "APORTA", res["criterios"]
    assert res["auc_acierto"] > 0.55 and res["brier_jev"] < res["brier_tasa_base"] + 0.01


def test_useless_jev_is_rejected():
    res = E.evaluate(_df(signal=0.0, seed=1))
    assert res["veredicto"] == "NO APORTA"
    assert abs(res["delta"]) < 0.1


def test_must_hold_in_both_pools():
    df = _df(signal=0.8)
    # En retirados, Jev no sirve: R independiente de p
    rng = np.random.default_rng(5)
    m = df["pool"] == "retirados"
    df.loc[m, "R"] = np.where(rng.random(m.sum()) < 0.5, 0.95, -1.0)
    res = E.evaluate(df)
    assert not res["criterios"]["positivo en supervivientes y en retirados"]


def test_query_dedupes_and_resumes():
    cats_a = {"senal_estrategia": "compra", "rsi": "sobrecompra"}
    cats_b = {"senal_estrategia": "venta", "rsi": "sobreventa"}
    cases = pd.DataFrame({"categories": [cats_a, cats_a, cats_b, cats_a],
                          "key": [E._key(cats_a), E._key(cats_a), E._key(cats_b), E._key(cats_a)]})
    calls = []

    def decide(cats, ctx):
        calls.append(cats)
        return JevDecision(probs={"compra": 0.6, "venta": 0.2, "esperar": 0.2}, model_version="fake",
                           usage={"input_tokens": 700, "output_tokens": 50})
    store_path = Path(tempfile.mkdtemp()) / "r.jsonl"
    store = E.query_jev(cases, decide, lambda c: {"estrategia": "x"}, store_path, workers=2)
    assert len(calls) == 2 and len(store) == 2                  # una llamada por situación distinta
    E.query_jev(cases, decide, lambda c: {}, store_path, workers=2)
    assert len(calls) == 2                                       # reanudar no vuelve a pagar
    merged = E.merge(cases.assign(direction=["LONG", "LONG", "SHORT", "LONG"]), store)
    assert list(merged["p_side"]) == [0.6, 0.6, 0.2, 0.6]


if __name__ == "__main__":
    run_module(globals())
