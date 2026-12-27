"""Muse de mentira, determinista. Recorre el mismo camino que el cliente real
(construye el prompt, genera JSON y lo valida con parse_review) para que el
pipeline y la medición de tokens se prueben de verdad, sin gastar nada.
"""
from __future__ import annotations

import json
from dataclasses import replace

from . import (MuseRequest, MuseReview, build_system_prompt, build_user_prompt, estimate_tokens,
               parse_review)


class StubMuse:
    model_version = "stub-1"

    def __init__(self, prompt_version: str):
        self.prompt_version = prompt_version

    def review(self, req: MuseRequest) -> MuseReview:
        prompt = build_user_prompt(req)
        c, buy = req.categories, req.direction == "compra"
        favor, contra = ("alcista", "bajista") if buy else ("bajista", "alcista")

        risks = []
        if c.get("volatilidad") == "extrema":
            risks.append("volatilidad extrema")
        if c.get("spread") == "amplio":
            risks.append("spread amplio")
        if c.get("funding") == ("extremo" if buy else "negativo"):
            risks.append("funding en contra (mercado cargado)")
        if c.get("presion_libro") == ("venta_fuerte" if buy else "compra_fuerte"):
            risks.append("libro presiona en contra")

        against_trend = c.get("tendencia_1h", c.get("tendencia")) == contra
        no_support = c.get("barrido") != favor and c.get("estructura") != favor
        if against_trend and no_support:
            verdict, note = "veta", "contra la tendencia de 1h sin barrido ni estructura a favor"
        elif risks:
            verdict, note = "rebaja", "contexto con riesgos añadidos"
        else:
            verdict, note = "confirma", "contexto coherente con la señal"

        adx = c.get("adx", "")
        regime = ("rango" if adx in ("sin_tendencia", "debil") or c.get("estructura") == "rango"
                  else f"tendencia {c.get('estructura', '')}".strip())
        p = {"confirma": 0.52, "rebaja": 0.48, "veta": 0.42}[verdict]
        f = {"saturacion": "alta" if c.get("funding") == "extremo" else "no",
             "agotamiento": "posible" if c.get("volatilidad") == "extrema" else "no",
             "btc": "en_contra" if against_trend else "neutral", "flujo": "neutral"}
        text = json.dumps({"v": verdict, "p": p, "f": f, "r": regime, "n": note, "k": risks[:3]},
                          ensure_ascii=False)
        out = parse_review(text, self.model_version, self.prompt_version)
        return replace(out, input_tokens=estimate_tokens(build_system_prompt(req.strategy_note) + prompt),
                       output_tokens=estimate_tokens(text))
