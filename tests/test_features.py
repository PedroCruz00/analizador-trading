"""Tests de la conversión a categorías."""
from helpers import find_snapshot, run_module

from analizador.config import AppConfig, Bins
from analizador.features import SIN_DATOS, build_features, categorize
from analizador.pipeline import Analyzer
from analizador.metrics import NullLog

RSI = Bins([30, 45, 55, 70], ["sobreventa", "debil", "neutral", "fuerte", "sobrecompra"])


def test_bins_are_half_open():
    assert categorize(29.99, RSI) == "sobreventa"
    assert categorize(30.0, RSI) == "debil"        # [30, 45)
    assert categorize(45.0, RSI) == "neutral"
    assert categorize(70.0, RSI) == "sobrecompra"


def test_missing_value_is_sin_datos():
    assert categorize(None, RSI) == SIN_DATOS
    assert categorize(float("nan"), RSI) == SIN_DATOS


def _features(snap):
    cfg = AppConfig()
    ev = Analyzer(cfg, log=NullLog())._evaluate(snap)
    return build_features(ev, snap, cfg.features), ev


def test_categories_are_words_only():
    fs, _ = _features(find_snapshot("LONG"))
    for k, v in fs.categories.items():
        assert isinstance(v, str) and v, k
        try:
            float(v)
            raise AssertionError(f"{k}={v} es un número")
        except ValueError:
            pass


def test_signal_categories_match_strategy():
    fs, ev = _features(find_snapshot("SHORT"))
    assert ev.signal["direction"] == "SHORT"
    assert fs.categories["senal_estrategia"] == "venta"
    assert fs.categories["rsi"] == "sobreventa"


def test_no_book_gives_sin_datos():
    fs, _ = _features(find_snapshot("LONG", with_book=False))
    assert fs.categories["spread"] == SIN_DATOS
    assert fs.categories["presion_libro"] == SIN_DATOS
    assert fs.categories["funding"] == SIN_DATOS


def test_context_present_even_without_signal():
    # En vivo (stop_early=False) Jev recibe el contexto completo aunque no haya señal
    fs, ev = _features(find_snapshot(None))
    assert ev.signal is None
    assert fs.categories["senal_estrategia"] == "ninguna"
    assert fs.categories["rsi"] != SIN_DATOS


if __name__ == "__main__":
    run_module(globals())
