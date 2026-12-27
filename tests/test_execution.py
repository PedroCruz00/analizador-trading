"""Guardas de ejecución (sin red)."""
import dataclasses

import pandas as pd
from helpers import FakeJev, FakeMuse, find_snapshot, run_module

from analizador import execution as X
from analizador.config import AppConfig, ExecutionConfig
from analizador.data.binance import BookSummary
from analizador.metrics import NullLog
from analizador.pipeline import Analyzer

E = ExecutionConfig(enabled=True)
T = pd.Timestamp("2026-10-25 12:00", tz="UTC")


def test_pre_check_each_rule():
    ok = X.pre_check(100.0, 2.0, 100.5, T, T + pd.Timedelta(minutes=5), 1.0, E)
    assert not ok["bloquear"] and ok["deriva_atr"] == 0.25
    assert X.pre_check(100.0, 2.0, 101.5, T, T, 1.0, E)["bloquear"]                       # 0,75 ATR
    assert X.pre_check(100.0, 2.0, 98.5, T, T, 1.0, E)["bloquear"]                        # también en contra
    old = X.pre_check(100.0, 2.0, 100.0, T, T + pd.Timedelta(minutes=90), 1.0, E)
    assert old["bloquear"] and "hace 90 min" in old["motivos"][0]
    assert X.pre_check(100.0, 2.0, 100.0, T, T, 25.0, E)["bloquear"]                      # spread
    nob = X.pre_check(100.0, 2.0, 100.0, T, T, None, E)
    assert not nob["bloquear"] and "sin libro" in nob["avisos"][0]


def test_safe_leverage_and_depth():
    # Stop al 5 %: 1/L >= 0,05 + 0,01 + 0,005 -> L <= 15,38 -> 15x
    assert X.safe_leverage(100.0, 95.0, E) == 15
    assert X.safe_leverage(100.0, 105.0, E) == 15                                         # corto
    assert X.depth_scale(1_000, 10_000, E) == 1.0                                         # libro 10x
    assert abs(X.depth_scale(1_000, 2_500, E) - 0.5) < 1e-12                              # libro 2,5x
    assert X.depth_scale(1_000, None, E) == 1.0


def _cfg(**exec_changes):
    base = AppConfig()
    return dataclasses.replace(base, ejecucion=dataclasses.replace(base.ejecucion, enabled=True, **exec_changes))


def _analyze(snap, cfg=None, muse=None):
    return Analyzer(cfg or _cfg(), jev=FakeJev({"compra": 0.7, "venta": 0.1, "esperar": 0.2}),
                    muse=muse or FakeMuse(), fetch=lambda s, c, with_book=True: snap,
                    log=NullLog()).analyze("TESTUSDT")


def test_card_blocks_drifted_price_without_calling_muse():
    snap = find_snapshot("LONG")
    far = float(snap.df_signal["close"].iloc[-1]) * 1.05       # +5 %: muy por encima de 0,5 ATR
    snap.book = BookSummary(far - 0.01, far + 0.01, 10.0, 10.0)
    muse = FakeMuse()
    c = _analyze(snap, muse=muse)
    assert c.direction == "esperar" and c.ejecucion["bloquear"]
    assert any("se alejó" in r for r in c.reasons) and muse.calls == 0


def test_card_reduces_size_for_thin_book():
    snap = find_snapshot("LONG")
    px = snap.book.mid
    snap.book = BookSummary(px - 0.01, px + 0.01, 1e9, 1e9)
    deep = _analyze(snap)
    notional = float(deep.plan["notional"])
    thin_qty = 2.5 * notional / px                               # libro = 2,5x el nocional completo
    snap.book = BookSummary(px - 0.01, px + 0.01, thin_qty, thin_qty)
    c = _analyze(snap)
    assert c.direction == "compra" and float(c.plan["notional"]) <= notional * 0.5 + 1e-6
    assert any("profundidad del libro" in w for w in c.warnings)


def test_card_caps_leverage_so_liquidation_stays_beyond_stop():
    snap = find_snapshot("LONG")
    px = snap.book.mid
    snap.book = BookSummary(px - 0.01, px + 0.01, 1e9, 1e9)
    base = AppConfig()
    # Perfil agresivo con apalancamiento permitido muy alto: la regla de liquidación debe frenarlo
    profiles = dict(base.riesgo.profiles)
    profiles["agresivo"] = dataclasses.replace(profiles["agresivo"], max_leverage=50.0)
    cfg = dataclasses.replace(_cfg(margen_mantenimiento_pct=1.0),
                              riesgo=dataclasses.replace(base.riesgo, profiles=profiles))
    c = Analyzer(cfg, jev=FakeJev({"compra": 0.7, "venta": 0.1, "esperar": 0.2}), muse=FakeMuse(),
                 fetch=lambda s, cc, with_book=True: snap, log=NullLog()).analyze("TESTUSDT", "agresivo")
    safe = c.ejecucion["apalancamiento_max_seguro"]
    assert float(c.plan["leverage"]) <= safe + 1e-9
    entry, sl = float(c.plan["entry"]), float(c.plan["sl"])
    assert 1 / safe >= abs(entry - sl) / entry + 0.015 - 1e-12   # liquidación más allá del stop


if __name__ == "__main__":
    run_module(globals())
