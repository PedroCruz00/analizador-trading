"""Evaluador del forward test (sin red)."""
import json
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
from helpers import run_module

from analizador import forward as F
from analizador.config import MomentumConfig

CFG = MomentumConfig()
T0 = pd.Timestamp("2026-01-01 04:00", tz="UTC")       # cierre de la vela de señal


def _card(symbol, candle_time, score, shown=True, strategy="momentum_4h@x"):
    return {"symbol": symbol, "candle_time": candle_time.isoformat(), "model_score": score,
            "direction": "compra" if shown else "esperar", "generated_at": "g",
            "versions": {"estrategia": strategy},
            "strategy_signal": {"direction": "LONG", "price": 100.0, "sl": 95.0, "tp1": 105.0,
                                "tp2": 105.0, "atr": 3.3}}


def _log(cards):
    p = Path(tempfile.mkdtemp()) / "a.jsonl"
    p.write_text("\n".join(json.dumps(c) for c in cards) + "\n")
    return p


def test_dedupes_and_filters_strategy():
    p = _log([_card("A", T0, 0.6), _card("A", T0, 0.6),                       # misma vela 2 veces
              _card("B", T0, 0.4, shown=False), _card("C", T0, 0.7, strategy="otra_estrategia@y")])
    s = F.load_signals(p, "momentum_4h")
    assert list(s["symbol"]) == ["A", "B"] and list(s["shown"]) == [True, False]


def _candles(path_highs, path_lows, start=T0 + pd.Timedelta(milliseconds=1)):
    n = len(path_highs)
    idx = pd.date_range(T0, periods=n, freq="4h")
    return pd.DataFrame({"open": [100.0] * n, "high": path_highs, "low": path_lows,
                         "close": [100.0] * n}, index=idx)


def test_resolves_tp_and_sl_and_pending():
    sig = F.load_signals(_log([_card("A", T0, 0.6)]), "momentum_4h").iloc[0]
    win = _candles([101, 106] + [101] * 10, [99] * 12)
    lose = _candles([101] * 12, [99, 94] + [99] * 10)
    assert F.resolve(sig, win, CFG)["exit_reason"] == "tp1"
    assert F.resolve(sig, lose, CFG)["R"] == -1.0
    assert F.resolve(sig, win.iloc[:5], CFG) is None                         # aún dentro del horizonte


def test_summary_splits_kept_and_discarded():
    sigs = F.load_signals(_log([_card("A", T0, 0.6), _card("B", T0, 0.4, shown=False)]), "momentum_4h")
    candles = {"A": _candles([101, 106] + [101] * 10, [99] * 12),
               "B": _candles([101] * 12, [99, 94] + [99] * 10)}
    df = F.evaluate(sigs, 0.5, lambda sym, tf, s, e: candles[sym], CFG)
    s = F.summary(df)
    assert s["resueltas"] == 2
    assert s["pasan_el_modelo"]["n"] == 1 and s["pasan_el_modelo"]["media_R"] > 0
    assert s["descartadas_por_el_modelo"]["media_R"] == -1.0


def test_counts_and_stop_rule():
    df = pd.DataFrame({"resolved": [True] * 5 + [False], "kept": [True, True, True, False, False, True],
                       "R": [1, -1, 1, -1, -1, np.nan], "candle_time": [T0] * 6, "model_score": [0.6] * 6})
    c = F.counts(df)
    assert c == {"señales": 6, "resueltas": 5, "resueltas_que_pasan": 3, "resueltas_descartadas": 2,
                 "pendientes": 1}
    assert not {"media_R", "R", "acierto", "ic95"} & set(c)              # solo recuentos, sin rendimiento
    sealed = pd.Timestamp("2026-10-24", tz="UTC")
    assert F.stop_reached(c, sealed, sealed + pd.Timedelta(days=10)) is None
    assert "caja de tiempo" in F.stop_reached(c, sealed, sealed + pd.Timedelta(days=F.BOX_DAYS))
    assert "señales resueltas" in F.stop_reached({**c, "resueltas_que_pasan": F.TARGET_PASSING}, sealed, sealed)


def test_final_verdicts():
    rng = np.random.default_rng(0)
    n = 500
    t = pd.Series(pd.date_range("2026-11-01", periods=n + 200, freq="3h", tz="UTC"))
    good = pd.DataFrame({"resolved": True, "kept": [True] * n + [False] * 200,
                         "R": np.r_[np.where(rng.random(n) < 0.6, 0.95, -1.0), np.where(rng.random(200) < 0.45, 0.95, -1.0)],
                         "candle_time": t, "model_score": 0.58})
    assert F.final_result(good, "x")["veredicto"] == "CONFIRMA"
    few = good.iloc[list(range(100)) + list(range(n, n + 50))]
    assert F.final_result(few, "caja")["veredicto"] == "NO concluyente"
    bad = good.assign(R=np.where(rng.random(len(good)) < 0.5, 0.95, -1.0))
    assert F.final_result(bad, "x")["veredicto"] == "NO CONFIRMA"


if __name__ == "__main__":
    run_module(globals())
