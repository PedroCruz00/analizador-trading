"""Tamaño dinámico y límites de pérdida (sin red)."""
import dataclasses
import json
import tempfile
from pathlib import Path

import pandas as pd
from helpers import FakeJev, FakeMuse, find_snapshot, run_module

from analizador.config import AppConfig, LossLimitsConfig
from analizador.journal import Journal
from analizador.limits import compute
from analizador.metrics import NullLog
from analizador.pipeline import Analyzer

L = LossLimitsConfig(enabled=True)
NOW = pd.Timestamp("2026-11-01 12:00", tz="UTC")
FEE = 0.0007


def _closed(pnls, start="2026-10-01"):
    t0 = pd.Timestamp(start, tz="UTC")
    return [{"closed_at": (t0 + pd.Timedelta(hours=8 * i)).isoformat(), "pnl_usdt": p, "R": p / 50}
            for i, p in enumerate(pnls)]


def test_compute_equity_drawdown_streak_week():
    res = compute(_closed([100, 100, -50, -50, -50, -50]), 10_000, L, NOW)
    assert res["capital_actual"] == 10_000 and res["racha_perdedora"] == 4
    assert abs(res["drawdown_pct"] - 200 / 10_200 * 100) < 0.01            # redondeado a 2 decimales
    assert res["factor"] == 0.5 and not res["pausa"]                     # 4 pérdidas seguidas
    assert compute(_closed([100, -10]), 10_000, L, NOW)["factor"] == 1.0
    big_dd = compute(_closed([-1100]), 10_000, L, NOW)                   # −11 %
    assert big_dd["factor"] == 0.5 and "drawdown" in big_dd["motivos"][0]
    assert compute(_closed([-2100]), 10_000, L, NOW)["pausa"]            # −21 %: pausa
    recent = _closed([-200, -150], start="2026-10-30")                   # −3,5 % en 7 días
    wk = compute(recent, 10_000, L, NOW)
    assert wk["pausa"] and wk["perdida_7d_pct"] == 3.5 and wk["factor"] == 0.0
    old = _closed([-200, -150], start="2026-10-01")                      # fuera de la ventana
    assert not compute(old, 10_000, L, NOW)["pausa"]


def _journal_with(pnls):
    """Diario con posiciones cerradas que dan esos PnL (compras a 100, stop 95)."""
    j = Journal(Path(tempfile.mkdtemp()) / "p.jsonl", FEE)
    for i, pnl in enumerate(pnls):
        qty = 10.0
        exit_px = 100 + (pnl + (100 + 100) * qty * FEE) / qty                # aproximado: signo correcto
        pos = j.open(f"P{i}USDT", "compra", 100.0, 95.0, qty)
        j.close(pos["id"], max(exit_px, 0.01))
    return j


def _cfg(portfolio=False):
    base = AppConfig()
    return dataclasses.replace(base, limites=dataclasses.replace(base.limites, enabled=True),
                               cartera=dataclasses.replace(base.cartera, enabled=portfolio))


def _analyze(journal, cfg=None, muse=None):
    snap = find_snapshot("LONG")
    return Analyzer(cfg or _cfg(), jev=FakeJev({"compra": 0.7, "venta": 0.1, "esperar": 0.2}),
                    muse=muse or FakeMuse(), fetch=lambda s, c, with_book=True: snap,
                    log=NullLog(), journal=journal).analyze("TESTUSDT")


def test_card_halves_size_after_losing_streak():
    clean = _analyze(_journal_with([]))
    streak = _analyze(_journal_with([-20, -20, -20, -20]))
    assert streak.limites["factor"] == 0.5 and streak.limites["racha_perdedora"] == 4
    # Medio presupuesto de riesgo (la pérdida real puede no bajar justo a la mitad si el
    # apalancamiento máximo ya limitaba la operación completa)
    ratio = float(streak.plan["risk_budget"]) / float(clean.plan["risk_budget"])
    expected = 0.5 * streak.limites["capital_actual"] / clean.limites["capital_actual"]
    assert abs(ratio - expected) < 1e-9
    assert float(streak.plan["loss_at_sl"]) <= float(streak.plan["risk_budget"]) + 1e-9
    assert any("pérdidas seguidas" in w for w in streak.warnings)


def test_card_pauses_without_calling_muse():
    muse = FakeMuse()
    c = _analyze(_journal_with([-1200, -1200]), muse=muse)               # −24 % de drawdown
    assert c.direction == "esperar" and c.limites["pausa"] and muse.calls == 0
    assert any("Límite de pérdidas" in r for r in c.reasons)


def test_sizing_uses_current_capital():
    up = _analyze(_journal_with([500]))
    clean = _analyze(_journal_with([]))
    assert up.limites["capital_actual"] > 10_000
    assert float(up.plan["risk_budget"]) > float(clean.plan["risk_budget"])


def test_limits_and_portfolio_scaling_do_not_overshoot():
    # Racha (factor 0,5) + cartera con poco presupuesto: la pérdida en SL no debe pasar de lo que queda
    j = _journal_with([-20, -20, -20, -20])
    j.open("OPENUSDT", "venta", 100.0, 105.0, 270 / (5 + 205 * FEE))     # ~270 USDT de riesgo abierto
    c = _analyze(j, cfg=_cfg(portfolio=True))
    # Presupuesto restante exacto (no el porcentaje redondeado de la tarjeta)
    remaining = (c.limites["capital_actual"] * c.cartera["riesgo_max_pct"] / 100
                 - sum(p["risk_usdt"] for p in j.open_positions()))
    assert c.direction == "compra"
    assert float(c.plan["loss_at_sl"]) <= remaining + 1e-6, (c.plan["loss_at_sl"], remaining)
    json.dumps(c.to_dict())


if __name__ == "__main__":
    run_module(globals())
