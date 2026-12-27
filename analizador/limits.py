"""Tamaño dinámico y límites de pérdida a partir de tus operaciones REALES (diario). Función pura.

- Capital actual = capital inicial + PnL realizado: si pierdes, arriesgas menos en dinero.
- Medio tamaño tras una racha de pérdidas o un drawdown moderado.
- Pausa de entradas nuevas con un drawdown grande o una mala semana.
Reglas en config.limites, fijadas por principio (no optimizadas).
"""
from __future__ import annotations

from typing import Dict, List

import pandas as pd

from .config import LossLimitsConfig


def compute(closed: List[Dict], capital: float, lcfg: LossLimitsConfig, now: pd.Timestamp) -> Dict:
    events = sorted(closed, key=lambda p: p["closed_at"])
    equity, peak = capital, capital
    for p in events:
        equity += float(p["pnl_usdt"])
        peak = max(peak, equity)
    dd_pct = (peak - equity) / peak * 100 if peak > 0 else 0.0

    streak = 0
    for p in reversed(events):
        if float(p["R"]) > 0:
            break
        streak += 1

    week_ago = now - pd.Timedelta(days=7)
    week_pnl = sum(float(p["pnl_usdt"]) for p in events if pd.Timestamp(p["closed_at"]) >= week_ago)
    week_loss_pct = max(0.0, -week_pnl / capital * 100)

    reasons, factor, pause = [], 1.0, False
    if dd_pct >= lcfg.drawdown_pausa_pct:
        pause = True
        reasons.append(f"drawdown del {dd_pct:.1f} % desde el máximo (pausa al {lcfg.drawdown_pausa_pct:g} %)")
    if week_loss_pct >= lcfg.perdida_semanal_pausa_pct:
        pause = True
        reasons.append(f"pérdidas de {week_loss_pct:.1f} % en 7 días (pausa al {lcfg.perdida_semanal_pausa_pct:g} %)")
    if not pause:
        if streak >= lcfg.racha_perdedora_reducir:
            factor = lcfg.factor_reduccion
            reasons.append(f"{streak} pérdidas seguidas: medio tamaño hasta la próxima ganadora")
        if dd_pct >= lcfg.drawdown_reducir_pct:
            factor = lcfg.factor_reduccion
            reasons.append(f"drawdown del {dd_pct:.1f} %: medio tamaño hasta bajar del "
                           f"{lcfg.drawdown_reducir_pct:g} %")
    return {"pausa": pause, "factor": 0.0 if pause else factor, "motivos": reasons,
            "capital_actual": round(equity, 2), "drawdown_pct": round(dd_pct, 2),
            "racha_perdedora": streak, "perdida_7d_pct": round(week_loss_pct, 2),
            "operaciones_cerradas": len(events)}
