"""Números de mercado -> categorías con nombre (lo único que ve Jev).

Las categorías propias de cada estrategia las define la estrategia
(`Strategy.categories`); aquí se añade la microestructura común a todas (libro
y funding). Vocabulario cerrado, snake_case, en español. Si falta un dato:
"sin_datos". Los valores crudos se devuelven aparte, solo para logs y la tarjeta.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional

from .config import FeaturesConfig
from .data.snapshot import MarketSnapshot
from .strategies import get_strategy
from .strategy_base import SIN_DATOS, Evaluation, categorize  # noqa: F401  (API pública)


@dataclass(frozen=True)
class FeatureSet:
    categories: Dict[str, str]   # -> Jev / Muse
    raw: Dict[str, float]        # -> solo logs y tarjeta


def build_features(ev: Evaluation, snap: MarketSnapshot, fc: FeaturesConfig) -> FeatureSet:
    ind, price = ev.indicators, ev.price
    raw: Dict[str, float] = {k: float(v) for k, v in ind.items()}
    atr_pct = ind["atr"] / price * 100 if "atr" in ind and price else None
    raw["atr_pct"] = atr_pct if atr_pct is not None else float("nan")

    # --- Categorías de la estrategia que evaluó ---
    cats: Dict[str, str] = get_strategy(ev.strategy).categories(ev, fc)

    # --- Microestructura (libro y funding), común a todas las estrategias ---
    if snap.book is not None:
        raw["spread_bps"] = snap.book.spread_bps
        raw["presion_libro"] = snap.book.imbalance
        cats["spread"] = categorize(snap.book.spread_bps, fc.spread_bps)
        cats["presion_libro"] = categorize(snap.book.imbalance, fc.presion_libro)
    else:
        cats["spread"] = cats["presion_libro"] = SIN_DATOS
    if snap.funding is not None:
        funding_pct = snap.funding["funding_rate"] * 100
        raw["funding_pct"] = funding_pct
        cats["funding"] = categorize(funding_pct, fc.funding_pct)
    else:
        cats["funding"] = SIN_DATOS

    return FeatureSet(categories=cats, raw=raw)


def positioning_categories(raw: Optional[Dict[str, float]], same_direction: int,
                           fc: FeaturesConfig) -> Dict[str, str]:
    """Posicionamiento + racimo de señales -> categorías (solo contexto de Muse, prompt v4).
    raw = binance.fetch_positioning (None si falló: todo "sin_datos" salvo el racimo)."""
    raw = raw or {}
    return {"oi_24h": categorize(raw.get("oi_cambio_pct"), fc.oi_24h_pct),
            "largos_cortos": categorize(raw.get("largos_cortos"), fc.largos_cortos),
            "presion_taker": categorize(raw.get("taker_compra_venta"), fc.presion_taker),
            "senales_misma_direccion": categorize(float(same_direction), fc.senales_misma_direccion)}
