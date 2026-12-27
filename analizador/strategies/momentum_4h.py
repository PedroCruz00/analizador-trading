"""momentum_4h: continuación por RSI en 4h, tal como la define PREREGISTRATION.md.

Señal (sin parámetros libres añadidos):
  LONG  si RSI(rsi_period) >= rsi_threshold
  SHORT si RSI(rsi_period) <= 100 - rsi_threshold
  SL y TP simétricos a k_atr * ATR(atr_period); RR = 1; sin score.
El timeout (12 velas), la entrada en el open de t+1 y los costes los aplica el
backtester con la config de la estrategia. La tendencia (EMA en el TF de tendencia)
solo se usa para las categorías de Jev, nunca para la señal.
"""
from __future__ import annotations

import math
from typing import Dict

import pandas as pd

from ..config import FeaturesConfig, MomentumConfig
from ..data.snapshot import align_trend
from ..indicators import adx, atr, ema, rsi
from ..strategy_base import SIN_DATOS, Evaluation, Strategy, categorize, signal_category

# Categorías extra para los modelos: (nombre, columna preparada, campo de bins en la config)
_CONTEXT = (
    ("volatilidad", "atr_pct", "volatility_bins"),
    ("fuerza_tendencia", "adx", "adx_bins"),
    ("volumen", "vol_ratio", "volume_bins"),
    ("extension", "extension_atr", "extension_bins"),
    ("impulso_24h", "impulse_short_atr", "impulse_short_bins"),
    ("impulso_7d", "impulse_long_pct", "impulse_long_bins"),
)


def _rsi_zone(value: float, cfg: MomentumConfig) -> str:
    """Misma regla de umbral que la señal: categoría y señal coinciden por construcción."""
    if value is None or math.isnan(value):
        return SIN_DATOS
    if value >= cfg.rsi_threshold:
        return "sobrecompra"
    if value <= 100 - cfg.rsi_threshold:
        return "sobreventa"
    return "neutral"


class Momentum4h(Strategy):
    name = MomentumConfig.strategy_name
    label = "momentum RSI 4h"
    has_score = False
    description = (
        "Momentum en velas de 4 horas de futuros perpetuos de cripto. Entra A FAVOR del "
        "movimiento cuando el RSI de 14 velas está en zona extrema (sobrecompra: compra; "
        "sobreventa: venta), apostando a que el impulso continúa, no a que se gira. Stop y "
        "objetivo simétricos a 1,5 veces el ATR; la operación dura como máximo 2 días."
    )
    category_legend = {
        "senal_estrategia": "Dirección propuesta por la estrategia: compra, venta o ninguna.",
        "rsi": "Zona del RSI de 14 velas de 4h: sobrecompra (70 o más), sobreventa (30 o menos) "
               "o neutral. Las zonas extremas son las que activan la señal de continuación.",
        "tendencia": "Precio frente a su media exponencial de 21 velas de 4h: alcista = por encima, "
                     "bajista = por debajo.",
        "volatilidad": "ATR de 14 velas de 4h en % del precio: baja (<2 %), media, alta, extrema (>7 %).",
        "fuerza_tendencia": "ADX de 14 velas de 4h: débil (<20), moderada, fuerte, muy fuerte (>45).",
        "volumen": "Volumen de la última vela frente a su media de 20: bajo, normal, alto, muy alto.",
        "extension": "Distancia del precio a su media de 21 velas, en múltiplos de ATR: cerca, por "
                     "encima / por debajo, o muy lejos (más de 3 ATR: movimiento estirado).",
        "impulso_24h": "Variación de las últimas 24 h en múltiplos de ATR: caída fuerte, caída, plano, "
                       "subida, subida fuerte.",
        "impulso_7d": "Variación de los últimos 7 días: caída fuerte (<-20 %), caída, plano, subida, "
                      "subida fuerte (>20 %).",
    }

    def prepare(self, df_signal_raw: pd.DataFrame, df_trend_raw: pd.DataFrame,
                cfg: MomentumConfig) -> pd.DataFrame:
        out = df_signal_raw.copy()
        out["rsi"] = rsi(out["close"], cfg.rsi_period)
        out["atr"] = atr(out["high"], out["low"], out["close"], cfg.atr_period)
        trend = df_trend_raw.copy()
        trend["ema_trend"] = ema(trend["close"], cfg.trend_ema_period)
        aligned = align_trend(out, trend).rename(
            columns={"close_1h": "trend_close", "ema_trend_1h": "trend_ema"})
        out = out.join(aligned)
        # Contexto para los modelos (causal; no interviene en la señal)
        c, a = out["close"], out["atr"]
        out["atr_pct"] = a / c * 100
        out["adx"] = adx(out["high"], out["low"], c, cfg.adx_period)
        out["vol_ratio"] = out["volume"] / out["volume"].rolling(cfg.volume_avg_period).mean()
        out["extension_atr"] = (c - out["trend_ema"]) / a
        out["impulse_short_atr"] = (c - c.shift(cfg.impulse_short_bars)) / a
        out["impulse_long_pct"] = (c / c.shift(cfg.impulse_long_bars) - 1) * 100
        return out

    def ready(self, prepared: pd.DataFrame, t: int) -> bool:
        row = prepared.iloc[t]
        return not (pd.isna(row["rsi"]) or pd.isna(row["atr"]))

    def evaluate_at(self, prepared: pd.DataFrame, t: int, cfg: MomentumConfig,
                    stop_early: bool = True) -> Evaluation:
        row = prepared.iloc[t]
        price = float(row["close"])
        r, a = float(row["rsi"]), float(row["atr"])
        context = {col: float(row[col]) for _, col, _ in _CONTEXT}
        labels = {"rsi": _rsi_zone(r, cfg)}
        labels.update({name: categorize(context[col], getattr(cfg, bins))
                       for name, col, bins in _CONTEXT})
        ev = Evaluation(price=price, indicators={"rsi": r, "atr": a, **context},
                        strategy=self.name, labels=labels)
        if not (pd.isna(row["trend_close"]) or pd.isna(row["trend_ema"])):
            ev.trend_long = bool(row["trend_close"] > row["trend_ema"])

        if t < cfg.signal_window - 1 or math.isnan(r) or math.isnan(a) or not a > 0:
            ev.reject_reason = "historial insuficiente"
            return ev
        if r >= cfg.rsi_threshold:
            direction = "LONG"
        elif r <= 100 - cfg.rsi_threshold:
            direction = "SHORT"
        else:
            ev.reject_reason = (f"RSI {r:.1f} entre {100 - cfg.rsi_threshold:g} y "
                                f"{cfg.rsi_threshold:g}: sin momentum")
            return ev

        d = cfg.k_atr * a
        sign = 1.0 if direction == "LONG" else -1.0
        ev.signal = {
            "direction": direction,
            "price": price,
            "sl": price - sign * d,
            "tp1": price + sign * d,
            "tp2": price + sign * d,        # sin segundo objetivo: salida única
            "rr": 1.0,
            "score": None,                  # la hipótesis no puntúa
            "atr": a,
            "cost_r": 2 * cfg.fee_per_side() * price / d,
            "rsi": r,
        }
        return ev

    def categories(self, ev: Evaluation, fc: FeaturesConfig) -> Dict[str, str]:
        return {
            "senal_estrategia": signal_category(ev.signal),
            "rsi": ev.labels.get("rsi", SIN_DATOS),
            "tendencia": (SIN_DATOS if ev.trend_long is None
                          else "alcista" if ev.trend_long else "bajista"),
            **{name: ev.labels.get(name, SIN_DATOS) for name, _, _ in _CONTEXT},
        }
