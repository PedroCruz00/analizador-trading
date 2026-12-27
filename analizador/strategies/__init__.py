"""Registro de estrategias por nombre. `config.estrategia_activa` elige cuál se usa.

Para añadir una: implementar `Strategy` (strategy_base.py), añadir su clase de
config en config.py (con `strategy_name`) y registrarla aquí.
"""
from __future__ import annotations

from typing import Dict

from ..config import STRATEGY_CONFIGS, BaseStrategyConfig
from ..strategy_base import Strategy
from .momentum_4h import Momentum4h

STRATEGIES: Dict[str, Strategy] = {s.name: s for s in (Momentum4h(),)}

assert set(STRATEGIES) == set(STRATEGY_CONFIGS), "registro y configs desalineados"


def get_strategy(name: str) -> Strategy:
    try:
        return STRATEGIES[name]
    except KeyError:
        raise ValueError(f"Estrategia desconocida '{name}'; opciones: {sorted(STRATEGIES)}") from None


def strategy_for(cfg: BaseStrategyConfig) -> Strategy:
    """La estrategia que corresponde a una config (cada clase de config sabe su nombre)."""
    return get_strategy(cfg.strategy_name)
