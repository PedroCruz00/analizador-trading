"""Muse: contexto (régimen, riesgos) y revisión de la señal de Jev.

Muse NO calcula niveles ni tamaños y NO sube la probabilidad: solo confirma,
rebaja o veta. `mode: real` usa la Meta Model API (`muse/real.py`); la clave sale de
MODEL_API_KEY (entorno o .env).

Optimización de tokens (aplica igual al cliente real):
  - SYSTEM_PROMPT es fijo y va primero -> cacheable del lado del proveedor.
  - El mensaje de usuario es una sola línea k=v, sin valores neutros.
  - La respuesta es JSON con claves de 1 letra y un tope de tokens de salida.
  - El pipeline solo llama a Muse si hay señal, y cachea por (par, vela, dirección).
"""
from __future__ import annotations

import json
import math
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from typing import Dict, List, Mapping, Optional, Protocol, Tuple

from ..config import MuseConfig

VERDICTS = ("confirma", "rebaja", "veta")
# Factores de vocabulario cerrado (prompt >= 5): lo que Muse razona, en el formato que Jev juzga
FACTORS = {
    "saturacion": ("no", "leve", "alta"),          # posicionamiento cargado en la dirección
    "agotamiento": ("no", "posible", "claro"),     # movimiento extendido que se queda sin fuerza
    "btc": ("a_favor", "neutral", "en_contra"),    # régimen de BTC frente a la dirección
    "flujo": ("a_favor", "neutral", "en_contra"),  # dinero nuevo y presión agresiva
}

# Valores que no aportan información: se omiten del prompt.
_OMIT = {"ninguno", "ninguna", "sin_datos", "dentro", "neutral", "equilibrio", "normal"}

SYSTEM_PROMPT = (
    "Eres un analista de riesgo que revisa señales de trading en futuros perpetuos de cripto ya "
    "calculadas por un sistema de reglas. No calculas niveles ni tamaños: stop y objetivo están a "
    "la misma distancia de la entrada, así que sin ventaja la probabilidad de tocar antes el "
    "objetivo es 0,5 (menos, con costes). Recibes la señal y su contexto en categorías "
    "(omitidas = neutras). Además de la tendencia y el momentum del par: oi_24h = cambio del "
    "interés abierto en 24 h (sube = entra dinero nuevo; cae = se cierran posiciones); "
    "largos_cortos = proporción de cuentas largas / cortas; presion_taker = compras / ventas "
    "agresivas de las últimas 4 h; senales_misma_direccion = cuántos pares dan señal en la misma "
    "dirección a la vez (masiva = es una apuesta de mercado, no del par); btc_* = régimen de BTC. "
    "Criterio. Confirma si el contexto apoya que el movimiento continúe: entra dinero nuevo a "
    "favor, presión agresiva a favor, posicionamiento no saturado. Rebaja si hay riesgos que "
    "restan calidad sin anularla. Veta solo con un motivo claro, por ejemplo: posicionamiento ya "
    "saturado en la dirección de la señal (largos_extremos o funding extremo en una compra; "
    "cortos_dominan o funding negativo en una venta) con el interés abierto cayendo; agotamiento "
    "(movimiento muy extendido con volumen extremo y presión agresiva en contra); o la señal "
    "va contra un BTC en impulso fuerte. Pesa más la combinación de factores que uno aislado. "
    "p = tu probabilidad (0 a 1) de que toque el objetivo antes que el stop; sé conservador: "
    "casi todas las señales están entre 0,45 y 0,55. f = tu diagnóstico, siempre respecto a la "
    "dirección de la señal: saturacion (no|leve|alta) del posicionamiento; agotamiento "
    "(no|posible|claro) del movimiento; btc (a_favor|neutral|en_contra); flujo (a_favor|neutral|"
    "en_contra) de dinero nuevo y presión agresiva. No inventes noticias ni datos que no tengas. "
    "Responde SOLO con JSON: "
    '{"v":"confirma|rebaja|veta","p":<0-1>,"f":{"saturacion":"..","agotamiento":"..",'
    '"btc":"..","flujo":".."},"r":"<régimen, 1-3 palabras>",'
    '"n":"<motivo, máx 140 caracteres>","k":["<riesgo breve>"]} con máx 3 riesgos.'
)


def build_system_prompt(strategy_note: str = "") -> str:
    """Prompt de sistema fijo por estrategia (prefijo estable -> caché del proveedor).

    Incluir qué hace la estrategia evita, p. ej., que un RSI en sobrecompra se lea como
    señal de giro cuando la estrategia apuesta por la continuación.
    """
    if not strategy_note:
        return SYSTEM_PROMPT
    return (SYSTEM_PROMPT + " Estrategia que generó la señal (evalúa el contexto según su lógica, "
            "no según otra): " + strategy_note)


@dataclass(frozen=True)
class MuseRequest:
    symbol: str
    timeframe: str
    direction: str              # compra | venta
    probability: float          # de Jev
    candle_time: str            # ISO de la vela analizada (clave de caché)
    categories: Mapping[str, str] = field(default_factory=dict)
    strategy_note: str = ""     # descripción de la estrategia (va al prompt de sistema)


@dataclass(frozen=True)
class MuseReview:
    verdict: str                # confirma | rebaja | veta
    regime: str
    note: str
    risks: Tuple[str, ...]
    model_version: str
    prompt_version: str
    input_tokens: int = 0
    output_tokens: int = 0          # incluye el razonamiento (se factura como salida)
    latency_ms: float = 0.0
    cached: bool = False
    cached_tokens: int = 0          # parte de input_tokens servida desde la caché del proveedor
    reasoning_tokens: int = 0
    cost_usd: float = 0.0           # estimado con los precios de config
    prob: Optional[float] = None    # p de Muse (prompt >= 4): solo se registra, no decide nada
    factors: Mapping[str, str] = field(default_factory=dict)   # FACTORS (prompt >= 5)


class MuseClient(Protocol):
    def review(self, req: MuseRequest) -> MuseReview: ...


class MuseError(RuntimeError):
    pass


def build_user_prompt(req: MuseRequest) -> str:
    ctx = " ".join(f"{k}={v}" for k, v in req.categories.items() if v not in _OMIT)
    p = f"{req.probability:.2f}" if req.probability is not None else "n/d"
    return f"{req.symbol} {req.timeframe} {req.direction} p={p} | {ctx}"


def estimate_tokens(text: str) -> int:
    """Estimación barata (~3.5 caracteres por token en español)."""
    return math.ceil(len(text) / 3.5)


def parse_review(text: str, model_version: str, prompt_version: str) -> MuseReview:
    """Valida la respuesta JSON del modelo. Si no valida -> MuseError (se trata como fallo)."""
    try:
        start, end = text.index("{"), text.rindex("}") + 1
        d = json.loads(text[start:end])
    except ValueError as e:
        raise MuseError(f"respuesta de Muse no es JSON: {text[:120]!r}") from e
    verdict = d.get("v")
    if verdict not in VERDICTS:
        raise MuseError(f"veredicto inválido: {verdict!r}")
    risks = d.get("k") or []
    if not isinstance(risks, list):
        raise MuseError("'k' debe ser una lista")
    prob = d.get("p")
    if prob is not None:
        try:
            prob = min(max(float(prob), 0.0), 1.0)
        except (TypeError, ValueError):
            raise MuseError(f"'p' debe ser un número entre 0 y 1: {prob!r}") from None
    factors = d.get("f")
    if factors is not None:
        if not isinstance(factors, dict) or any(factors.get(k) not in v for k, v in FACTORS.items()):
            raise MuseError(f"'f' debe traer {sorted(FACTORS)} con su vocabulario: {factors!r}"[:200])
        factors = {k: str(factors[k]) for k in FACTORS}
    return MuseReview(
        verdict=verdict, regime=str(d.get("r", ""))[:40], note=str(d.get("n", ""))[:200],
        risks=tuple(str(r)[:80] for r in risks[:3]),
        model_version=model_version, prompt_version=prompt_version, prob=prob,
        factors=factors or {},
    )


class CachedMuse:
    """Caché LRU por (par, vela, dirección, categorías): re-analizar la misma vela es gratis."""

    def __init__(self, inner: MuseClient, size: int):
        self.inner, self.size = inner, size
        self._cache: "OrderedDict[Tuple, MuseReview]" = OrderedDict()
        self._lock = threading.Lock()

    def review(self, req: MuseRequest) -> MuseReview:
        key = (req.symbol, req.candle_time, req.direction, tuple(sorted(req.categories.items())))
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return replace(hit, cached=True, latency_ms=0.0, input_tokens=0, output_tokens=0,
                               cached_tokens=0, reasoning_tokens=0, cost_usd=0.0)
        t0 = time.perf_counter()
        out = self.inner.review(req)
        out = replace(out, latency_ms=(time.perf_counter() - t0) * 1000)
        with self._lock:
            self._cache[key] = out
            if len(self._cache) > self.size:
                self._cache.popitem(last=False)
        return out


def make_muse(cfg: MuseConfig) -> Optional[MuseClient]:
    if not cfg.enabled:
        return None
    if cfg.mode == "stub":
        from .stub import StubMuse
        return CachedMuse(StubMuse(cfg.prompt_version), cfg.cache_size)
    from ..apikeys import require_key
    from .real import RealMuse
    return CachedMuse(RealMuse(cfg, require_key("MODEL_API_KEY", "Muse (Meta Model API)")),
                      cfg.cache_size)
