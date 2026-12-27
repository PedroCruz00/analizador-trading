"""Nivel 1 del árbol v1: el modelo local validado (PREREG_MODELO_LOCAL.md) puntúa cada señal.

El modelo se guarda como datos (intercepto + coeficiente por variable y categoría), así la
app no depende de scikit-learn ni de pickle. Puntuación = probabilidad de acierto; las
señales por debajo del corte fijado en entrenamiento se descartan.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Dict, List, Mapping, Optional

import numpy as np
import pandas as pd

from .indicators import ema
from .strategy_base import SIN_DATOS, categorize


class LocalRanker:
    def __init__(self, payload: Dict):
        self.payload = payload
        self.features: List[str] = payload["features"]
        self.cut: float = float(payload["cut"])
        self.version: str = payload.get("version", "")

    @classmethod
    def load(cls, path: Path) -> Optional["LocalRanker"]:
        if not Path(path).exists():
            return None
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def score(self, feats: Mapping[str, str]) -> float:
        """Probabilidad de acierto. Una categoría no vista en entrenamiento no suma nada
        (igual que OneHotEncoder(handle_unknown="ignore"))."""
        z = self.payload["intercept"]
        for f in self.features:
            z += self.payload["coefficients"][f].get(str(feats.get(f, SIN_DATOS)), 0.0)
        return 1.0 / (1.0 + math.exp(-z))


def btc_regime_frame(btc: pd.DataFrame, ema_period: int, impulse_bars: int, impulse_bins) -> pd.DataFrame:
    """Régimen de BTC por vela (causal): tendencia frente a su EMA e impulso a N velas."""
    c = btc["close"]
    trend = np.where(c > ema(c, ema_period), "alcista", "bajista")
    imp = (c / c.shift(impulse_bars) - 1) * 100
    return pd.DataFrame({"btc_tendencia": trend,
                         "btc_impulso_7d": [categorize(v, impulse_bins) for v in imp]},
                        index=btc.index)


def alignment(signal: str, btc_trend: Optional[str]) -> str:
    if btc_trend in (None, SIN_DATOS):
        return SIN_DATOS
    favor = "alcista" if signal == "compra" else "bajista"
    return "a_favor" if btc_trend == favor else "en_contra"


def live_features(categories: Mapping[str, str], btc_row: Optional[Mapping[str, str]]) -> Dict[str, str]:
    """Variables del modelo a partir de las categorías de la tarjeta + régimen de BTC actual."""
    feats = dict(categories)
    feats["btc_tendencia"] = (btc_row or {}).get("btc_tendencia", SIN_DATOS)
    feats["btc_impulso_7d"] = (btc_row or {}).get("btc_impulso_7d", SIN_DATOS)
    feats["alineacion_btc"] = alignment(feats.get("senal_estrategia", ""), feats["btc_tendencia"])
    return feats
