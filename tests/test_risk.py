"""Tests de la capa de riesgo determinista."""
import random
from decimal import Decimal

from helpers import FILTERS, run_module

from analizador.config import RiskProfile
from analizador.data.binance import SymbolFilters
from analizador.risk import Levels, plan_position

FEE = 0.0007  # comisión + slippage por lado (valores por defecto)


def test_fixed_long_case():
    # budget = 1% de 10000 = 100. Pérdida por unidad = 1 + (100 + 99) * 0.0007 = 1.1393
    # qty = 100 / 1.1393 = 87.7732... -> redondeo hacia abajo a 0.001 = 87.773
    lv = Levels("LONG", entry=100.0, sl=99.0, tp1=102.0, tp2=104.0)
    p = plan_position(lv, 10_000, RiskProfile(risk_pct=1.0, max_leverage=5), FILTERS, FEE)
    assert p.operable, p.reason
    assert p.qty == Decimal("87.773")
    assert p.loss_at_sl <= Decimal("100")
    assert p.loss_at_sl > Decimal("99.99")
    assert not p.capped_by_leverage


def test_fixed_short_case():
    lv = Levels("SHORT", entry=100.0, sl=101.0, tp1=98.0, tp2=96.0)
    p = plan_position(lv, 10_000, RiskProfile(risk_pct=1.0, max_leverage=5), FILTERS, FEE)
    assert p.operable
    assert p.sl > p.entry > p.tp1
    assert p.loss_at_sl <= Decimal("100")


def test_leverage_cap():
    # Stop muy ajustado -> la cantidad pedida superaría el apalancamiento máximo
    lv = Levels("LONG", entry=100.0, sl=99.9, tp1=100.3, tp2=100.6)
    p = plan_position(lv, 1_000, RiskProfile(risk_pct=2.0, max_leverage=3), FILTERS, FEE)
    assert p.capped_by_leverage
    assert p.leverage <= Decimal("3")
    assert p.loss_at_sl < p.risk_budget


def test_below_min_notional_not_operable():
    big = SymbolFilters(Decimal("0.1"), Decimal("0.001"), Decimal("0.001"),
                        Decimal("1000"), Decimal("50"))
    lv = Levels("LONG", entry=80_000.0, sl=79_000.0, tp1=82_000.0, tp2=84_000.0)
    p = plan_position(lv, 100, RiskProfile(risk_pct=0.5, max_leverage=3), big, FEE)
    assert not p.operable
    assert "mínimo" in p.reason


def test_without_filters_still_sizes_with_warning():
    lv = Levels("LONG", entry=100.0, sl=99.0, tp1=102.0, tp2=104.0)
    p = plan_position(lv, 10_000, RiskProfile(), None, FEE)
    assert p.operable and not p.exchange_rules and p.reason


def test_incoherent_levels():
    lv = Levels("LONG", entry=100.0, sl=101.0, tp1=102.0, tp2=104.0)
    p = plan_position(lv, 10_000, RiskProfile(), FILTERS, FEE)
    assert not p.operable


def test_properties_random():
    rng = random.Random(42)
    for _ in range(2000):
        long = rng.random() < 0.5
        entry = rng.uniform(0.5, 50_000)
        d = entry * rng.uniform(0.001, 0.05)
        sl = entry - d if long else entry + d
        tp1 = entry + 2 * d if long else entry - 2 * d
        prof = RiskProfile(risk_pct=rng.choice([0.5, 1.0, 2.0]), max_leverage=rng.choice([3, 5, 10]))
        capital = rng.uniform(200, 100_000)
        p = plan_position(Levels("LONG" if long else "SHORT", entry, sl, tp1, tp1), capital,
                          prof, FILTERS, FEE)
        if not p.operable:
            continue
        assert p.loss_at_sl <= p.risk_budget * Decimal("1.000001"), (p.loss_at_sl, p.risk_budget)
        assert p.qty % FILTERS.step_size == 0
        assert p.leverage <= Decimal(str(prof.max_leverage)) * Decimal("1.000001")
        if long:
            assert p.sl < p.entry < p.tp1
        else:
            assert p.sl > p.entry > p.tp1
        for price in (p.entry, p.sl, p.tp1):
            assert price % FILTERS.tick_size == 0


if __name__ == "__main__":
    run_module(globals())
