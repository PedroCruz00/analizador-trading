"""Nivel 1 (modelo local) en la tarjeta, con un modelo sintético y BTC simulado (sin red)."""
import json

import pandas as pd
from helpers import FakeMuse, make_ohlcv, momentum_cfg, run_module
from test_momentum import _snapshot_4h

from analizador.metrics import NullLog
from analizador.pipeline import Analyzer
from analizador.ranker import LocalRanker, alignment, btc_regime_frame, live_features

FEATURES = ["senal_estrategia", "volumen", "btc_tendencia", "alineacion_btc"]


def _ranker(volumen_coef):
    return LocalRanker({"version": "test", "features": FEATURES, "intercept": 0.0, "cut": 0.5,
                        "btc_symbol": "BTCUSDT", "btc_ema_period": 50,
                        "coefficients": {"senal_estrategia": {}, "btc_tendencia": {}, "alineacion_btc": {},
                                         "volumen": {v: volumen_coef for v in ("bajo", "normal", "alto", "muy_alto")}}})


def _btc_fetch(calls):
    def fetch(sym, tf, n):
        calls.append(sym)
        return make_ohlcv(400, seed=9, freq="4h", start="2023-01-01")
    return fetch


def test_score_ignores_unknown_categories():
    r = _ranker(1.0)
    assert abs(r.score({"volumen": "alto"}) - 1 / (1 + pow(2.718281828459045, -1.0))) < 1e-9
    assert r.score({"volumen": "categoria_nueva"}) == 0.5          # no suma nada (handle_unknown)


def test_alignment_and_live_features():
    assert alignment("compra", "alcista") == "a_favor" and alignment("venta", "alcista") == "en_contra"
    assert alignment("compra", None) == "sin_datos"
    f = live_features({"senal_estrategia": "venta"}, {"btc_tendencia": "bajista", "btc_impulso_7d": "caida"})
    assert f["alineacion_btc"] == "a_favor" and f["btc_impulso_7d"] == "caida"


def test_btc_regime_is_causal():
    btc = make_ohlcv(300, seed=4, freq="4h")
    from analizador.config import MomentumConfig
    m = MomentumConfig()
    full = btc_regime_frame(btc, 50, m.impulse_long_bars, m.impulse_long_bins)
    cut = btc_regime_frame(btc.iloc[:200], 50, m.impulse_long_bars, m.impulse_long_bins)
    assert full.iloc[199].to_dict() == cut.iloc[-1].to_dict()     # añadir futuro no cambia el pasado


def _analyze(ranker, muse=None):
    snap = _snapshot_4h("LONG")
    calls = []
    a = Analyzer(momentum_cfg(jev=False), muse=muse or FakeMuse(), fetch=lambda s, c, with_book=True: snap,
                 log=NullLog(), ranker=ranker, btc_fetch=_btc_fetch(calls))
    return a.analyze("X"), calls


def test_model_above_cut_sets_headline():
    c, calls = _analyze(_ranker(1.0))                               # p ≈ 0,73 > 0,5
    assert c.direction == "compra" and c.probability_source == "modelo"
    assert abs(c.probability - c.model_score) < 1e-12 and c.model_score > 0.5
    assert {"btc_tendencia", "btc_impulso_7d", "alineacion_btc"} <= set(c.categories)
    assert calls == ["BTCUSDT"] and c.strategy_signal["direction"] == "LONG"
    assert c.versions["modelo_local"] == "test"


def test_model_below_cut_discards_and_logs_score():
    c, _ = _analyze(_ranker(-1.0))                                  # p ≈ 0,27 < 0,5
    assert c.direction == "esperar" and c.plan is None and c.discarded_setup is not None
    assert c.model_score < 0.5 and any("se descarta" in r for r in c.reasons)
    assert c.strategy_signal is not None                             # queda para el forward test
    json.dumps(c.to_dict())


def test_muse_downgrade_does_not_touch_model_probability():
    c, _ = _analyze(_ranker(1.0), muse=FakeMuse("rebaja"))
    assert c.direction == "compra" and abs(c.probability - c.model_score) < 1e-12


def test_btc_failure_keeps_card_alive():
    snap = _snapshot_4h("LONG")
    def broken(sym, tf, n):
        raise RuntimeError("sin red")
    a = Analyzer(momentum_cfg(jev=False), muse=FakeMuse(), fetch=lambda s, c, with_book=True: snap,
                 log=NullLog(), ranker=_ranker(1.0), btc_fetch=broken)
    c = a.analyze("X")
    assert c.direction == "compra" and c.probability_source == "historica"
    assert any("Modelo local no disponible" in w for w in c.warnings)


def test_scanner_prints_cards_without_score(capsys=None):
    import io, contextlib
    from analizador.scanner import print_cards
    c_in, _ = _analyze(_ranker(1.0))
    c_out, _ = _analyze(_ranker(-1.0))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        print_cards([c_in, c_out], 1.2)
    out = buf.getvalue()
    assert "compra" in out and "(modelo)" in out and "Descartadas por el modelo local: TESTUSDT" in out


if __name__ == "__main__":
    run_module(globals())
