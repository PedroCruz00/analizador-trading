"""Jev: probabilidad de entrada (compra / venta / esperar) a partir de categorías.

El resto del código solo conoce `JevClient` y `make_jev`. `mode: real` usa la API
de TypeSafe (`jev/real.py`); la clave sale de TYPESAFE_API_KEY (entorno o .env).
"""
from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from typing import Dict, Mapping, Optional, Protocol, Tuple

from ..config import JevConfig

CLASSES = ("compra", "venta", "esperar")


@dataclass(frozen=True)
class JevDecision:
    probs: Dict[str, float]     # suman 1
    model_version: str
    latency_ms: float = 0.0
    cached: bool = False
    usage: Dict[str, int] = field(default_factory=dict)   # tokens facturados (vacío si caché)
    # Preguntas pequeñas sí/no (probabilidad de "sí"); informativas, no deciden nada
    extras: Dict[str, float] = field(default_factory=dict)

    def prob(self, side: str) -> float:
        return self.probs.get(side, 0.0)


@dataclass(frozen=True)
class JevOutcome:
    """Cadena Muse -> Jev: probabilidad de que la operación toque el objetivo antes que el stop."""
    p: float
    model_version: str
    cached: bool = False
    usage: Dict[str, int] = field(default_factory=dict)

    @property
    def confidence(self) -> float:
        """Como recomienda TypeSafe para preguntas sí/no: |2p − 1| (0 = duda total)."""
        return abs(2 * self.p - 1)


class JevClient(Protocol):
    def decide(self, categories: Mapping[str, str],
               context: Optional[Mapping] = None) -> JevDecision: ...


def validate_categories(categories: Mapping[str, str]) -> None:
    """Principio 3: a Jev solo le llegan categorías con nombre, nunca números."""
    for k, v in categories.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise TypeError(f"Jev solo acepta categorías de texto: {k}={v!r}")
        try:
            float(v)
        except ValueError:
            continue
        raise TypeError(f"Jev recibió un número disfrazado de texto: {k}={v!r}")


class CachedJev:
    """Envuelve cualquier JevClient con una caché LRU por conjunto de categorías.

    Las categorías son discretas, así que en un escaneo o en análisis repetidos
    de la misma vela se repiten mucho: cada acierto es una llamada que no se paga.
    """

    def __init__(self, inner: JevClient, size: int):
        self.inner, self.size = inner, size
        self._cache: "OrderedDict[Tuple, JevDecision]" = OrderedDict()
        self._lock = threading.Lock()

    def decide(self, categories: Mapping[str, str],
               context: Optional[Mapping] = None) -> JevDecision:
        validate_categories(categories)
        key = (tuple(sorted(categories.items())), json.dumps(context, sort_keys=True))
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return replace(hit, cached=True, latency_ms=0.0, usage={})
        t0 = time.perf_counter()
        out = self.inner.decide(categories, context)
        out = replace(out, latency_ms=(time.perf_counter() - t0) * 1000)
        with self._lock:
            self._cache[key] = out
            if len(self._cache) > self.size:
                self._cache.popitem(last=False)
        return out

    def outcome(self, side: str, categories: Mapping[str, str], factors: Mapping[str, str],
                context: Optional[Mapping] = None) -> JevOutcome:
        """Cadena Muse -> Jev (modo sombra). Mismas garantías: solo categorías con nombre."""
        validate_categories(categories)
        validate_categories(factors)
        key = ("outcome", side, tuple(sorted(categories.items())), tuple(sorted(factors.items())),
               json.dumps(context, sort_keys=True))
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None:
                return replace(hit, cached=True, usage={})
        out = self.inner.outcome(side, categories, factors, context)
        with self._lock:
            self._cache[key] = out
            if len(self._cache) > self.size:
                self._cache.popitem(last=False)
        return out


def make_jev(cfg: JevConfig) -> Optional[JevClient]:
    if not cfg.enabled:
        return None
    if cfg.mode == "stub":
        from .stub import StubJev
        return CachedJev(StubJev(), cfg.cache_size)
    from ..apikeys import require_key
    from .real import RealJev
    return CachedJev(RealJev(cfg, require_key("TYPESAFE_API_KEY", "Jev (TypeSafe)")),
                     cfg.cache_size)
