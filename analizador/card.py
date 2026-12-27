"""Contrato de la tarjeta de resultado: lo que el pipeline entrega a la UI y al log.

Es lo único que la interfaz conoce del pipeline. `to_dict()` da un JSON estable
(Decimal -> float) para la API local y para metrics.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Dict, List, Optional

DISCLAIMER = "Solo análisis. No es una orden ni asesoramiento. La ejecución es manual."


@dataclass
class SignalCard:
    symbol: str
    timeframe: str
    profile: str
    direction: str                          # compra | venta | esperar
    probability: Optional[float]            # de la dirección mostrada (tras Muse)
    probs: Dict[str, float]                 # Jev completo (vacío si no se llamó)
    strategy_score: Optional[int]
    reference_price: float                  # cierre de la vela analizada
    live_price: float                       # precio actual (mid del libro)
    plan: Optional[Dict] = None             # niveles y tamaño (solo si hay entrada)
    discarded_setup: Optional[Dict] = None  # setup de la estrategia que Jev/Muse descartaron
    reasons: List[str] = field(default_factory=list)       # el porqué, legible
    categories: Dict[str, str] = field(default_factory=dict)
    context: Optional[Dict] = None          # revisión de Muse
    warnings: List[str] = field(default_factory=list)
    candle_time: str = ""                   # cierre de la vela analizada (UTC ISO)
    generated_at: str = ""
    versions: Dict[str, str] = field(default_factory=dict)
    timings_ms: Dict[str, float] = field(default_factory=dict)
    usage: Dict[str, int] = field(default_factory=dict)
    notice: str = ""                        # aviso fijo de configuración (estado de la estrategia)
    jev_signals: Dict[str, float] = field(default_factory=dict)  # preguntas sí/no de Jev (informativas)
    probability_source: str = ""            # "modelo" | "historica" | "jev" (no calibrada) | ""
    model_score: Optional[float] = None     # puntuación del modelo local (también si descarta)
    strategy_signal: Optional[Dict] = None  # señal original de la estrategia (para el forward test)
    cartera: Optional[Dict] = None          # comprobación de cartera (huecos, riesgo abierto, escala)
    ejecucion: Optional[Dict] = None        # guardas de ejecución (deriva, antigüedad, spread, liquidez)
    limites: Optional[Dict] = None          # capital actual, drawdown, racha y factor de tamaño
    perfiles: Dict[str, Dict] = field(default_factory=dict)  # tamaño nominal con cada perfil
    senal_repetida: Optional[str] = None    # cierre de la señal cuya operación (backtest) sigue abierta
    disclaimer: str = DISCLAIMER

    def to_dict(self) -> Dict:
        return _jsonable(dataclasses.asdict(self))


def _jsonable(x):
    if isinstance(x, Decimal):
        return float(x)
    if isinstance(x, dict):
        return {k: _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    return x
