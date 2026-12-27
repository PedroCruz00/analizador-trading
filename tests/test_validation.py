"""Tests del script de validación (sin red, datos sintéticos)."""
import numpy as np
import pandas as pd
from helpers import run_module

from analizador import validation as V
from analizador.config import MomentumConfig

DAY = 86_400_000


def _trades(r, symbols=None, start="2023-01-01", freq="6h"):
    n = len(r)
    return pd.DataFrame({"R": r, "entry_time": pd.date_range(start, periods=n, freq=freq, tz="UTC"),
                         "symbol": symbols if symbols is not None else
                         [f"P{i % 10}USDT" for i in range(n)]})


def test_config_matches_preregistration():
    assert V.config_mismatches(MomentumConfig()) == []
    bad = V.config_mismatches(MomentumConfig(rsi_threshold=72.0, timeout_bars=10))
    assert len(bad) == 2 and any("rsi_threshold" in b for b in bad)


def test_universe_rule():
    now = 2_000_000_000_000
    syms = [  # (símbolo, volumen M, antigüedad días, tipo, estado)
        ("NEWUSDT", 90, 100, "PERPETUAL", "TRADING"),      # < 1 año de historial
        ("BIGUSDT", 80, 900, "PERPETUAL", "TRADING"),
        ("BTCUSDT", 999, 2000, "PERPETUAL", "TRADING"),    # prioritario: excluido
        ("ZILUSDT", 70, 2000, "PERPETUAL", "TRADING"),     # ya mirado: excluido
        ("LOWUSDT", 5, 2000, "PERPETUAL", "TRADING"),      # bajo volumen
        ("QTRUSDT", 60, 2000, "CURRENT_QUARTER", "TRADING"),
        ("MIDUSDT", 40, 400, "PERPETUAL", "TRADING"),
    ]
    info = {"symbols": [{"symbol": s, "contractType": c, "status": st, "quoteAsset": "USDT",
                         "onboardDate": now - age * DAY} for s, _, age, c, st in syms]}
    vol = {s: v * 1e6 for s, v, *_ in syms}
    cfg = MomentumConfig()
    assert V.select_universe(cfg, info, vol, now, V.excluded_pairs(cfg)) == ["BIGUSDT", "MIDUSDT"]


def test_bootstrap_covers_true_mean():
    rng = np.random.default_rng(1)
    r = rng.choice([-1.0, 1.0], 3000) + 0.10            # media real 0,10
    lo, hi = V.block_bootstrap_ci(r, _trades(r)["entry_time"], n_boot=2000)
    assert lo < 0.10 < hi and lo > 0


def test_block_bootstrap_wider_under_correlation():
    # Todos los pares ganan o pierden a la vez cada semana: el IC por bloques debe ser
    # mucho más ancho que uno que trate cada trade como independiente.
    rng = np.random.default_rng(2)
    weeks = 150
    week_r = rng.choice([-1.0, 1.0], weeks)
    r = np.repeat(week_r, 20)
    times = pd.Series(pd.date_range("2023-01-02", periods=weeks, freq="W-MON", tz="UTC").repeat(20))
    lo, hi = V.block_bootstrap_ci(r, times, n_boot=2000)
    iid_halfwidth = 1.96 * r.std(ddof=1) / np.sqrt(len(r))
    assert (hi - lo) / 2 > 3 * iid_halfwidth


def _base_trades(edge=0.3, n=1000):
    rng = np.random.default_rng(3)
    return _trades(rng.choice([-1.0, 1.0], n) + edge)


def test_go_when_every_criterion_holds():
    res = V.evaluate(_base_trades())
    assert res["veredicto"] == "GO", res["criterios"]
    assert all(res["criterios"].values())


def test_each_criterion_can_fail():
    # Pocos trades
    assert not V.evaluate(_base_trades(n=300))["criterios"]["n_trades >= 400"]
    # Media insuficiente (con mucha muestra el IC sí excluiría el cero)
    rng = np.random.default_rng(4)
    small = V.evaluate(_trades(rng.choice([-1.0, 1.0], 40000) + 0.03))
    assert not small["criterios"]["media_R >= 0.05"] and small["veredicto"] == "NO-GO"
    # Negativa en la segunda mitad
    t = _base_trades()
    t.loc[t.index[len(t) // 2:], "R"] = -0.5
    assert not V.evaluate(t)["criterios"]["positiva en ambas mitades"]
    # Pocos pares positivos: la ventaja concentrada en 2 de 10 pares
    t = _base_trades(edge=0.0)
    t["R"] = np.where(t["symbol"].isin(["P0USDT", "P1USDT"]), 3.0, -0.1)
    res = V.evaluate(t)
    assert res["media_R"] > 0.05 and not res["criterios"][">= 60% de pares positivos"]


def test_preflight_requires_seal_unchanged_and_single_pass():
    import tempfile
    from pathlib import Path
    from analizador import prereg
    d = Path(tempfile.mkdtemp())
    p = d / "Preregistration.md"
    p.write_text("Fecha: 2026-10-23\n  - [x] **Held-out por pares**\n  - [ ] **Walk-forward**\n")
    orig = (prereg.PREREG_PATH, prereg.SEALS_PATH, V.OUT_DIR)
    prereg.PREREG_PATH, prereg.SEALS_PATH, V.OUT_DIR = p, d / "s.jsonl", d / "out"
    try:
        assert "no está sellado" in V.preflight()
        prereg.seal(p, d / "s.jsonl")
        assert V.preflight() is None                       # sellado y sin resultado: se puede
        p.write_text(p.read_text() + "cambio\n")
        assert "cambió" in V.preflight()                   # tocado tras el sello: no
        prereg.seal(p, d / "s.jsonl")
        (d / "out").mkdir()
        (d / "out" / "resultado.json").write_text("{}")
        assert "una sola pasada" in V.preflight()          # ya se ejecutó: no
    finally:
        prereg.PREREG_PATH, prereg.SEALS_PATH, V.OUT_DIR = orig


if __name__ == "__main__":
    run_module(globals())
