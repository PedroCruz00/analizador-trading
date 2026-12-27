"""Jev de mentira, determinista: misma entrada -> misma salida.

Reglas simples sobre las categorías para que la tarjeta y los tests sean
reproducibles. NO es un modelo: sus probabilidades no significan nada y la
tarjeta lo deja claro con model_version "stub-1".
"""
from __future__ import annotations

from typing import Mapping, Optional

from . import JevDecision, JevOutcome

_SCORE_BOOST = {"medio": 0.10, "alto": 0.18, "muy_alto": 0.25}


class StubJev:
    model_version = "stub-1"

    def decide(self, c: Mapping[str, str], context: Optional[Mapping] = None) -> JevDecision:
        w = {"compra": 0.15, "venta": 0.15, "esperar": 0.70}
        side = c.get("senal_estrategia")
        if side in ("compra", "venta"):
            boost = 0.45 + _SCORE_BOOST.get(c.get("score_estrategia", ""), 0.0)
            w[side] += boost
            w["esperar"] -= boost * 0.8
            trend = c.get("tendencia")
            with_trend = (trend == "alcista") == (side == "compra")
            w[side] += 0.05 if with_trend else -0.10
            book_fav = "compra" if side == "compra" else "venta"
            if c.get("presion_libro", "").startswith(book_fav):
                w[side] += 0.05
        total = sum(max(v, 0.01) for v in w.values())
        probs = {k: round(max(v, 0.01) / total, 4) for k, v in w.items()}
        return JevDecision(probs=probs, model_version=self.model_version)

    def outcome(self, side: str, c: Mapping[str, str], factors: Mapping[str, str],
                context: Optional[Mapping] = None) -> JevOutcome:
        bad = sum(factors.get(k) in ("alta", "claro", "en_contra") for k in factors)
        good = sum(factors.get(k) == "a_favor" for k in factors)
        return JevOutcome(p=round(0.5 + 0.02 * good - 0.03 * bad, 4), model_version=self.model_version)
