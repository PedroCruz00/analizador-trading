"""Guardas de ejecución: ¿lo que vas a operar a mano sigue siendo el trade validado? Funciones puras.

La validación entra en la apertura de la vela siguiente a la señal, con costes estándar. Si el
precio ya se alejó, la señal es vieja o el libro no da para tu tamaño, operar sería OTRO trade.
Reglas en config.ejecucion, fijadas por principio (no optimizadas).
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional

import pandas as pd

from .config import ExecutionConfig


def pre_check(signal_price: float, atr: float, live_price: float, candle_close: pd.Timestamp,
              now: pd.Timestamp, spread_bps: Optional[float], ecfg: ExecutionConfig) -> Dict:
    """Comprobaciones que no necesitan el tamaño (se hacen antes de llamar a Muse)."""
    blocks: List[str] = []
    notes: List[str] = []
    drift_atr = abs(live_price - signal_price) / atr if atr > 0 else 0.0
    if drift_atr > ecfg.max_deriva_atr:
        blocks.append(f"el precio se alejó {drift_atr:.1f} ATR desde el cierre de la señal "
                      f"(máx. {ecfg.max_deriva_atr:g}): ya no es el trade validado")
    minutes = (now - candle_close).total_seconds() / 60
    if minutes > ecfg.max_minutos_desde_cierre:
        blocks.append(f"la señal cerró hace {minutes:.0f} min (máx. {ecfg.max_minutos_desde_cierre}): "
                      f"lo validado entra en la apertura de la vela siguiente")
    if spread_bps is None:
        notes.append("sin libro de órdenes: spread y liquidez sin comprobar")
    elif spread_bps > ecfg.max_spread_bps:
        blocks.append(f"spread de {spread_bps:.1f} pb (máx. {ecfg.max_spread_bps:g}): ejecución demasiado cara")
    return {"bloquear": bool(blocks), "motivos": blocks, "avisos": notes,
            "deriva_atr": round(drift_atr, 2), "minutos_desde_cierre": round(minutes, 1),
            "spread_bps": None if spread_bps is None else round(spread_bps, 2)}


def depth_scale(notional: float, side_depth_notional: Optional[float], ecfg: ExecutionConfig) -> float:
    """Escala (<= 1) para que tu nocional no supere la profundidad del libro / profundidad_min_x."""
    if side_depth_notional is None or notional <= 0:
        return 1.0
    allowed = side_depth_notional / ecfg.profundidad_min_x
    return min(1.0, allowed / notional)


def safe_leverage(entry: float, sl: float, ecfg: ExecutionConfig) -> int:
    """Apalancamiento máximo (margen aislado) para que la liquidación quede más allá del stop.

    Liquidación aproximada a una distancia del precio de 1/L − margen de mantenimiento; debe
    superar la distancia al stop más un colchón: 1/L ≥ d + mmr + colchón.
    """
    d = abs(entry - sl) / entry
    need = d + (ecfg.margen_mantenimiento_pct + ecfg.colchon_liquidacion_pct) / 100
    return max(1, int(math.floor(1 / need))) if need > 0 else 1
