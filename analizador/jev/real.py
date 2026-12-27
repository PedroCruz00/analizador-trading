"""Jev real: TypeSafe System One (https://docs.typesafe.ai).

Estado = categorías (palabras, sin datos numéricos: principio 3) + contexto de la
estrategia (qué hace y qué significa cada categoría), para que Jev interprete bien
las etiquetas. Preguntas:
  - Choice "entrada" (compra / venta / esperar): las probabilidades de la tarjeta.
  - Si hay señal, tres Noul pequeñas (continuación, agotamiento, condiciones
    normales): informativas y registradas para medirlas; no deciden nada.

  POST {base_url}/v1/systemone   Authorization: Bearer $TYPESAFE_API_KEY
"""
from __future__ import annotations

from typing import Mapping, Optional

from ..config import JevConfig
from ..model_http import ModelAPIError, post_json
from . import CLASSES, JevDecision, JevOutcome

INSTRUCTIONS = (
    "El estado describe con categorías el contexto de mercado de un par de futuros "
    "perpetuos de cripto en el momento de una posible entrada, junto con la estrategia que "
    "lo evalúa y el significado de cada categoría. ¿Qué acción es más probable que resulte "
    "rentable en el horizonte de la estrategia?"
)
SIGNAL_QUESTIONS = {
    "continuacion": "El impulso actual probablemente continúe en la dirección propuesta por "
                    "la estrategia durante el horizonte de la operación.",
    "agotamiento": "Hay indicios de agotamiento o de giro brusco en contra de la dirección "
                   "propuesta por la estrategia.",
    "condiciones_normales": "La liquidez, el spread y el funding son normales y no añaden "
                            "riesgo a la operación.",
}
CRITERIA = {
    "compra": "Abrir una posición larga ahora",
    "venta": "Abrir una posición corta ahora",
    "esperar": "No abrir posición: el contexto no favorece claramente ninguna dirección",
}


def outcome_question(side: str) -> dict:
    """Una sola pregunta sí/no ligada a la dirección (sin el sesgo de orden de un choice) sobre
    un estado que ya trae el diagnóstico de Muse en vocabulario cerrado (`factores_muse`)."""
    return {"type": "noul",
            "instructions": {
                "pregunta": f"La operación de {side} propuesta por la estrategia alcanza su objetivo "
                            f"antes que su stop.",
                "como_juzgar": "Usa las categorías del par y el diagnóstico del analista "
                               "(factores_muse). Objetivo y stop están a la misma distancia de la "
                               "entrada: sin ventaja la respuesta es 0,5 y, con costes, algo menos. "
                               "Aléjate de 0,5 solo si el contexto es claramente favorable o "
                               "desfavorable para esta dirección."},
            "criteria": {
                "true": "El contexto apoya que el movimiento siga en la dirección de la operación: "
                        "flujo a favor, sin saturación ni agotamiento, BTC a favor o neutral.",
                "false": "El contexto juega en contra de la dirección: posicionamiento saturado, "
                         "agotamiento, BTC o flujo en contra."}}


class RealJev:
    def __init__(self, cfg: JevConfig, api_key: str):
        self.cfg, self._key = cfg, api_key

    def build_body(self, categories: Mapping[str, str],
                   context: Optional[Mapping] = None) -> dict:
        state = {**(dict(context) if context else {}), "categorias": dict(categories)}
        questions = {"entrada": {"type": "choice", "instructions": INSTRUCTIONS,
                                 "criteria": CRITERIA}}
        if categories.get("senal_estrategia") in ("compra", "venta"):
            questions.update({k: {"type": "noul", "instructions": v}
                              for k, v in SIGNAL_QUESTIONS.items()})
        return {"model": self.cfg.model, "state": state, "questions": questions}

    def decide(self, categories: Mapping[str, str],
               context: Optional[Mapping] = None) -> JevDecision:
        data = post_json(f"{self.cfg.base_url.rstrip('/')}/v1/systemone", self._key,
                         self.build_body(categories, context), self.cfg.timeout_s,
                         self.cfg.retries, "Jev")
        try:
            raw = data["answers"]["entrada"]["probabilities"]
        except (KeyError, TypeError):
            raise ModelAPIError("Jev: la respuesta no trae answers.entrada.probabilities") from None
        probs = {k: max(float(raw.get(k, 0.0)), 0.0) for k in CLASSES}
        total = sum(probs.values())
        if total <= 0:
            raise ModelAPIError("Jev: probabilidades vacías")
        usage = data.get("usage") or {}
        answers = data.get("answers") or {}
        extras = {k: float(answers[k]["noul"]) for k in SIGNAL_QUESTIONS
                  if isinstance(answers.get(k), dict) and "noul" in answers[k]}
        return JevDecision(
            extras=extras,
            probs={k: v / total for k, v in probs.items()},
            model_version=str(data.get("model", self.cfg.model)),
            usage={"input_tokens": int(usage.get("input_tokens", 0)),
                   "output_tokens": int(usage.get("output_tokens", 0))},
        )

    def outcome(self, side: str, categories: Mapping[str, str], factors: Mapping[str, str],
                context: Optional[Mapping] = None) -> JevOutcome:
        state = {**(dict(context) if context else {}), "categorias": dict(categories),
                 "factores_muse": dict(factors)}
        body = {"model": self.cfg.model, "state": state, "questions": {"alcanza": outcome_question(side)}}
        data = post_json(f"{self.cfg.base_url.rstrip('/')}/v1/systemone", self._key, body,
                         self.cfg.timeout_s, self.cfg.retries, "Jev")
        try:
            p = float(data["answers"]["alcanza"]["noul"])
        except (KeyError, TypeError, ValueError):
            raise ModelAPIError("Jev: la respuesta no trae answers.alcanza.noul") from None
        usage = data.get("usage") or {}
        return JevOutcome(p=min(max(p, 0.0), 1.0), model_version=str(data.get("model", self.cfg.model)),
                          usage={"input_tokens": int(usage.get("input_tokens", 0)),
                                 "output_tokens": int(usage.get("output_tokens", 0))})
