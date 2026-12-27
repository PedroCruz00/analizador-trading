"""Capa de cartera: ¿cabe esta operación con lo que ya tienes abierto? Función pura.

Reglas (config.cartera, fijadas por principio): 1 posición por par, máximo de posiciones,
máximo por dirección (varias señales en la misma dirección son, en la práctica, una sola
apuesta) y presupuesto de riesgo total abierto. Si la operación no cabe entera en el
presupuesto, se puede reducir su tamaño en vez de descartarla.
"""
from __future__ import annotations

from typing import Dict, List

from .config import PortfolioConfig


def check(symbol: str, side: str, trade_risk_usdt: float, open_positions: List[Dict],
          pcfg: PortfolioConfig, capital: float) -> Dict:
    """open_positions: [{symbol, direction ('compra'|'venta'), risk_usdt}].
    Devuelve permitido, escala (1 = tamaño completo) y el motivo, más el estado de la cartera."""
    n = len(open_positions)
    same_dir = sum(p["direction"] == side for p in open_positions)
    open_risk = sum(float(p["risk_usdt"]) for p in open_positions)
    budget = capital * pcfg.riesgo_total_max_pct / 100
    remaining = budget - open_risk
    state = {"posiciones_abiertas": n, "max_posiciones": pcfg.max_posiciones,
             "misma_direccion": same_dir, "max_por_direccion": pcfg.max_por_direccion,
             "riesgo_abierto_pct": round(open_risk / capital * 100, 3),
             "riesgo_max_pct": pcfg.riesgo_total_max_pct,
             "riesgo_restante_pct": round(max(remaining, 0.0) / capital * 100, 3)}

    def deny(motivo):
        return {"permitido": False, "escala": 0.0, "motivo": motivo, **state}

    if any(p["symbol"] == symbol for p in open_positions):
        return deny(f"ya tienes una posición abierta en {symbol}")
    if n >= pcfg.max_posiciones:
        return deny(f"cartera llena: {n} de {pcfg.max_posiciones} posiciones")
    if same_dir >= pcfg.max_por_direccion:
        return deny(f"ya tienes {same_dir} posiciones en {side} (máximo {pcfg.max_por_direccion}): "
                    f"más sería la misma apuesta")
    if remaining <= 0:
        return deny(f"presupuesto de riesgo agotado ({state['riesgo_abierto_pct']:.2f} % de "
                    f"{pcfg.riesgo_total_max_pct:g} %)")
    if trade_risk_usdt > remaining:
        if not pcfg.reducir_para_encajar:
            return deny("no cabe en el presupuesto de riesgo restante")
        scale = remaining / trade_risk_usdt
        return {"permitido": True, "escala": scale,
                "motivo": f"tamaño reducido al {scale:.0%} para no superar el "
                          f"{pcfg.riesgo_total_max_pct:g} % de riesgo total", **state}
    return {"permitido": True, "escala": 1.0, "motivo": "", **state}
