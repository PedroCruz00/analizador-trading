"""Interfaz común de estrategias.

Una estrategia implementa tres primitivas puras y causales:
  prepare(df_signal_raw, df_trend_raw, cfg) -> DataFrame preparado (indicadores + tendencia
      de la última vela del TF de tendencia ya CERRADA, alineada por fila).
  evaluate_at(prepared, t, cfg, stop_early) -> Evaluation   (usa solo filas <= t)
  categories(ev, fc) -> {nombre: categoría}                 (lo que ve Jev, sin números)

Todo lo demás se deriva aquí y no hace falta reimplementarlo:
  generate_signal(df_signal, df_trend, cfg) -> dict | None
  extract_categories(df_signal, df_trend, cfg, fc) -> dict
  signals_for_variants(prepared, cfgs) -> [{t: señal}]      (backtest / grid search)

Todas las estrategias devuelven el MISMO esquema de señal (SIGNAL_KEYS), así que la
tarjeta, la capa de riesgo, Jev, Muse y la simulación de salidas no cambian.
"""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from bisect import bisect_right
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Dict, List, Optional, Sequence

import pandas as pd

if TYPE_CHECKING:  # solo para anotaciones: evita el import circular con config
    from .config import BaseStrategyConfig, Bins, FeaturesConfig

# Esquema común de señal. "score" es None en estrategias que no puntúan.
SIGNAL_KEYS = ("direction", "price", "sl", "tp1", "tp2", "rr", "score", "atr", "cost_r")

SIN_DATOS = "sin_datos"

# Significado de las categorías comunes a todas las estrategias (libro y funding),
# para que los modelos interpreten bien las etiquetas. Texto definitorio, no datos.
MICRO_LEGEND = {
    "spread": "Diferencia entre la mejor oferta de compra y de venta: estrecho = mucha liquidez; "
              "amplio = ejecución cara.",
    "presion_libro": "Desequilibrio de órdenes en los primeros niveles del libro: compra / compra_fuerte "
                     "= más órdenes compradoras; venta / venta_fuerte = más vendedoras.",
    "funding": "Tasa de financiación de los perpetuos: positivo / extremo = los largos pagan a los "
               "cortos (mercado cargado al alza); negativo = los cortos pagan a los largos.",
    "btc_tendencia": "BTC en velas de 4h frente a su media exponencial de 50: alcista o bajista.",
    "btc_impulso_7d": "Variación de BTC en 7 días: caída fuerte, caída, plano, subida, subida fuerte.",
    "alineacion_btc": "La señal va a favor o en contra de la tendencia de BTC.",
}


@dataclass
class Evaluation:
    """Todo lo que la estrategia vio en la vela t. `signal` es None si no hay entrada."""
    price: float
    indicators: Dict[str, float] = field(default_factory=dict)
    trend_long: Optional[bool] = None
    signal: Optional[Dict] = None
    reject_reason: Optional[str] = None
    strategy: str = ""
    # Etiquetas que la estrategia calcula con su config (p. ej. zona de RSI con su umbral)
    labels: Dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Utilidades de categorías (compartidas por todas las estrategias)
# --------------------------------------------------------------------------- #
def categorize(value: Optional[float], bins: "Bins") -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return SIN_DATOS
    return bins.labels[bisect_right(bins.edges, value)]


def side_label(bull: bool, bear: bool, si: str = "alcista", no: str = "bajista",
               none: str = "ninguno") -> str:
    if bull and bear:
        return "ambos"
    return si if bull else no if bear else none


def signal_category(sig: Optional[Dict]) -> str:
    return "compra" if sig and sig["direction"] == "LONG" else "venta" if sig else "ninguna"


# --------------------------------------------------------------------------- #
# Interfaz
# --------------------------------------------------------------------------- #
class Strategy(ABC):
    name: str = ""
    label: str = ""           # nombre legible para la tarjeta
    has_score: bool = True    # False: la señal no trae score (score = None)
    # Contexto para Jev y Muse: qué hace la estrategia y qué significa cada categoría propia.
    description: str = ""
    category_legend: Dict[str, str] = {}

    def model_context(self, categories: Dict[str, str]) -> Dict:
        """Descripción + significado de las categorías presentes (solo esas: menos tokens)."""
        legend = {**self.category_legend, **MICRO_LEGEND}
        return {"estrategia": self.description,
                "significado_categorias": {k: legend[k] for k in categories if k in legend}}

    # ---- Primitivas a implementar ----
    @abstractmethod
    def prepare(self, df_signal_raw: pd.DataFrame, df_trend_raw: pd.DataFrame,
                cfg: "BaseStrategyConfig") -> pd.DataFrame:
        """Indicadores causales. El valor en la fila t solo depende de velas <= t."""

    @abstractmethod
    def evaluate_at(self, prepared: pd.DataFrame, t: int, cfg: "BaseStrategyConfig",
                    stop_early: bool = True) -> Evaluation:
        """Evalúa la vela t. stop_early=False calcula todo el contexto aunque no haya señal."""

    @abstractmethod
    def categories(self, ev: Evaluation, fc: "FeaturesConfig") -> Dict[str, str]:
        """Categorías propias de la estrategia (sin libro ni funding: eso lo añade features)."""

    def ready(self, prepared: pd.DataFrame, t: int) -> bool:
        """True si en la fila t hay historial suficiente para evaluar (research)."""
        return True

    # ---- Texto para la tarjeta (se puede sobrescribir) ----
    def describe_signal(self, sig: Dict, categories: Dict[str, str]) -> str:
        side = "compra" if sig["direction"] == "LONG" else "venta"
        score = f", score {sig['score']}" if sig.get("score") is not None else ""
        return f"Estrategia {self.label}: {side}{score}, RR {sig['rr']:.2f}"

    # ---- Derivados ----
    def generate_signal(self, df_signal: pd.DataFrame, df_trend: pd.DataFrame,
                        cfg: "BaseStrategyConfig") -> Optional[Dict]:
        prepared = self.prepare(df_signal, df_trend, cfg)
        return self.evaluate_at(prepared, len(prepared) - 1, cfg, stop_early=True).signal

    def extract_categories(self, df_signal: pd.DataFrame, df_trend: pd.DataFrame,
                           cfg: "BaseStrategyConfig",
                           fc: Optional["FeaturesConfig"] = None) -> Dict[str, str]:
        from .config import FeaturesConfig
        prepared = self.prepare(df_signal, df_trend, cfg)
        ev = self.evaluate_at(prepared, len(prepared) - 1, cfg, stop_early=False)
        return self.categories(ev, fc or FeaturesConfig())

    def candidate_rows(self, prepared: pd.DataFrame, cfgs: Sequence["BaseStrategyConfig"]):
        """Filas t a evaluar en el backtest (las estrategias pueden pre-filtrar)."""
        start = max(c.signal_window for c in cfgs) - 1
        return range(start, len(prepared) - 1)   # la última no tiene t+1 para entrar

    def signals_for_variants(self, prepared: pd.DataFrame,
                             cfgs: Sequence["BaseStrategyConfig"]) -> List[Dict[int, Dict]]:
        out: List[Dict[int, Dict]] = [dict() for _ in cfgs]
        for t in self.candidate_rows(prepared, cfgs):
            for k, cfg in enumerate(cfgs):
                sig = self.evaluate_at(prepared, t, cfg, stop_early=True).signal
                if sig is not None:
                    out[k][int(t)] = sig
        return out
