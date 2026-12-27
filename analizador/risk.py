"""Capa de riesgo determinista: niveles redondeados y tamaño de posición.

Funciones puras (sin red, sin modelos, sin aleatoriedad). Garantía principal:
la pérdida si salta el SL, comisiones y slippage incluidos, nunca supera
capital * risk_pct.

Redondeo conservador:
  - cantidad hacia abajo al step_size del par;
  - SL y TP hacia el precio de entrada (el SL nunca se aleja; el TP nunca promete más).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Optional

from .config import RiskProfile
from .data.binance import SymbolFilters


@dataclass(frozen=True)
class Levels:
    direction: str      # LONG | SHORT
    entry: float
    sl: float
    tp1: float
    tp2: float


@dataclass(frozen=True)
class PositionPlan:
    operable: bool
    reason: str                 # vacío si operable; si no, por qué
    entry: Decimal
    sl: Decimal
    tp1: Decimal
    tp2: Decimal
    qty: Decimal
    notional: Decimal           # qty * entry (USDT)
    loss_at_sl: Decimal         # pérdida en SL con comisiones (USDT)
    gain_at_tp1: Decimal        # ganancia en TP1 neta de comisiones (USDT)
    risk_budget: Decimal        # capital * risk_pct
    leverage: Decimal           # notional / capital
    rr_tp1: Decimal             # neto de comisiones
    rr_tp2: Decimal
    capped_by_leverage: bool
    exchange_rules: bool        # False si no se pudieron aplicar los filtros del par


def _q(x: Decimal, step: Decimal, rounding) -> Decimal:
    if step <= 0:
        return x
    return (x / step).to_integral_value(rounding=rounding) * step


def _toward(price: Decimal, entry: Decimal, tick: Decimal) -> Decimal:
    """Redondea `price` al tick, hacia `entry`."""
    return _q(price, tick, ROUND_CEILING if price < entry else ROUND_FLOOR)


def plan_position(levels: Levels, capital: float, profile: RiskProfile,
                  filters: Optional[SymbolFilters], fee_per_side: float,
                  budget_factor: float = 1.0) -> PositionPlan:
    """budget_factor < 1 reduce el riesgo de la operación (p. ej. para que quepa en el
    presupuesto de riesgo de la cartera); los redondeos y mínimos del par se re-aplican."""
    D = lambda v: Decimal(str(v))  # noqa: E731
    long = levels.direction == "LONG"
    fee = D(fee_per_side)
    cap = D(capital)
    budget = cap * D(profile.risk_pct) / 100 * D(min(max(budget_factor, 0.0), 1.0))

    tick = filters.tick_size if filters else Decimal(0)
    step = filters.step_size if filters else Decimal(0)
    # Entrada redondeada alejándose del SL: la distancia usada para dimensionar no se acorta.
    entry = _q(D(levels.entry), tick, ROUND_CEILING if long else ROUND_FLOOR)
    sl = _toward(D(levels.sl), entry, tick)
    tp1 = _toward(D(levels.tp1), entry, tick)
    tp2 = _toward(D(levels.tp2), entry, tick)

    def plan(operable, reason, qty=Decimal(0), capped=False):
        dist = abs(entry - sl)
        loss = qty * (dist + (entry + sl) * fee)
        gain1 = qty * (abs(tp1 - entry) - (entry + tp1) * fee)
        gain2 = qty * (abs(tp2 - entry) - (entry + tp2) * fee)
        notional = qty * entry
        return PositionPlan(
            operable=operable, reason=reason, entry=entry, sl=sl, tp1=tp1, tp2=tp2,
            qty=qty, notional=notional, loss_at_sl=loss, gain_at_tp1=gain1,
            risk_budget=budget, leverage=notional / cap if cap else Decimal(0),
            rr_tp1=gain1 / loss if loss > 0 else Decimal(0),
            rr_tp2=gain2 / loss if loss > 0 else Decimal(0),
            capped_by_leverage=capped, exchange_rules=filters is not None,
        )

    wrong_side = (sl >= entry or tp1 <= entry) if long else (sl <= entry or tp1 >= entry)
    if wrong_side:
        return plan(False, "niveles incoherentes con la dirección tras redondear")

    # Pérdida por unidad en SL = distancia + comisión de entrada y de salida
    loss_per_unit = abs(entry - sl) + (entry + sl) * fee
    qty = budget / loss_per_unit

    capped = False
    max_qty = cap * D(profile.max_leverage) / entry
    if qty > max_qty:
        qty, capped = max_qty, True
    if filters and qty > filters.max_qty:
        qty, capped = filters.max_qty, True
    qty = _q(qty, step, ROUND_FLOOR)

    if filters:
        if qty < filters.min_qty or qty <= 0:
            return plan(False, f"cantidad {qty} por debajo del mínimo del par "
                               f"({filters.min_qty}); sube capital o riesgo")
        if qty * entry < filters.min_notional:
            return plan(False, f"nocional {qty * entry:.2f} USDT por debajo del mínimo "
                               f"del par ({filters.min_notional} USDT)", qty)
    elif qty <= 0:
        return plan(False, "cantidad nula")

    reason = "" if filters else "sin filtros del par: cantidades sin redondear al exchange"
    return plan(True, reason, qty, capped)
