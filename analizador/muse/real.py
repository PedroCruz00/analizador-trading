"""Muse real: Meta Model API, Chat Completions (https://dev.meta.ai/docs).

- Salida estructurada con esquema JSON estricto (mismas claves cortas que el stub).
- Prompt de sistema fijo primero + `prompt_cache_key` estable: caché de prefijo.
- `reasoning_effort` mínimo: Muse Spark razona siempre y se factura como salida.
- Respuesta cortada (finish_reason = "length") o inválida -> MuseError: la tarjeta
  sale igual con el aviso "sin revisión de contexto".

  POST {base_url}/chat/completions   Authorization: Bearer $MODEL_API_KEY
"""
from __future__ import annotations

import hashlib
from dataclasses import replace

from ..config import MuseConfig
from ..model_http import post_json
from . import (FACTORS, VERDICTS, MuseError, MuseRequest, MuseReview, build_system_prompt,
               build_user_prompt, parse_review)

SCHEMA = {
    "type": "object",
    "properties": {
        "v": {"type": "string", "enum": list(VERDICTS)},
        "p": {"type": "number"},
        "f": {"type": "object",
              "properties": {k: {"type": "string", "enum": list(v)} for k, v in FACTORS.items()},
              "required": list(FACTORS), "additionalProperties": False},
        "r": {"type": "string"},
        "n": {"type": "string"},
        "k": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["v", "p", "f", "r", "n", "k"],
    "additionalProperties": False,
}


class RealMuse:
    def __init__(self, cfg: MuseConfig, api_key: str):
        self.cfg, self._key = cfg, api_key

    def build_body(self, req: MuseRequest) -> dict:
        return {
            "model": self.cfg.model,
            "messages": [{"role": "system", "content": build_system_prompt(req.strategy_note)},
                         {"role": "user", "content": build_user_prompt(req)}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "revision", "strict": True, "schema": SCHEMA}},
            "reasoning_effort": self.cfg.reasoning_effort,
            "max_completion_tokens": self.cfg.max_output_tokens,
            # Un prefijo por (versión de prompt, estrategia): agrupa las peticiones que lo comparten
            "prompt_cache_key": (f"analizador-muse-v{self.cfg.prompt_version}-"
                                 f"{hashlib.sha256(req.strategy_note.encode()).hexdigest()[:8]}"),
        }

    def review(self, req: MuseRequest) -> MuseReview:
        data = post_json(f"{self.cfg.base_url.rstrip('/')}/chat/completions", self._key,
                         self.build_body(req), self.cfg.timeout_s, self.cfg.retries, "Muse")
        try:
            choice = data["choices"][0]
            content = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise MuseError("Muse: respuesta sin contenido") from None
        if choice.get("finish_reason") == "length":
            raise MuseError("Muse: respuesta cortada por max_output_tokens (súbelo en config)")
        review = parse_review(content, str(data.get("model", self.cfg.model)), self.cfg.prompt_version)

        u = data.get("usage") or {}
        inp, out = int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0))
        cached = int((u.get("prompt_tokens_details") or {}).get("cached_tokens", 0))
        reasoning = int((u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0))
        c = self.cfg
        cost = ((inp - cached) * c.price_input_per_m + cached * c.price_cached_input_per_m
                + out * c.price_output_per_m) / 1_000_000
        return replace(review, input_tokens=inp, output_tokens=out, cached_tokens=cached,
                       reasoning_tokens=reasoning, cost_usd=cost)
