"""Modo sombra (PREREG_SOMBRA.md): Jev y Muse REALES opinan sobre cada señal del scanner.

No tocan la tarjeta ni filtran: su opinión se guarda en `config.sombra.archivo` y al final del
forward test se mide si sus vetos / probabilidades habrían mejorado el resultado. Se revisan
también las señales que el modelo local descarta (si no, no se podría medir nada).

- Una sola revisión por (par, vela): el scanner puede pasar varias veces por la misma vela.
- A Muse no se le pasa la probabilidad del modelo (p=n/d): se mide su juicio, no un eco.
- Cadena (PREREG_SOMBRA, H5): Muse razona y devuelve factores de vocabulario cerrado; Jev
  responde con ellos UNA pregunta sí/no ligada a la dirección (¿objetivo antes que stop?).
- Todas las señales nuevas guardan su posicionamiento, también las que superan el tope de
  revisiones: es gratis y será la base de un futuro modelo local v2.
- Muse (prompt >= 4) recibe además posicionamiento que el modelo local no tiene: interés abierto,
  cuentas largas / cortas, presión agresiva y cuántos pares dan señal a la vez. Jev no (su
  hipótesis, H3, fija sus entradas).
- A Jev solo le llegan categorías con nombre (principio 3, `validate_categories`).
- Un fallo de un modelo se registra y no para el scanner (el forward test sigue).
"""
from __future__ import annotations

import dataclasses
import json
import threading
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import pandas as pd

from .card import SignalCard
from .config import AppConfig
from .data import binance
from .features import positioning_categories
from .jev import JevClient, make_jev
from .muse import MuseClient, MuseRequest, make_muse

SIDE = {"LONG": "compra", "SHORT": "venta"}


class Shadow:
    def __init__(self, cfg: AppConfig, root: Path, jev: Optional[JevClient] = None,
                 muse: Optional[MuseClient] = None, positioning=None):
        sc = cfg.sombra
        self.cfg, self.path = cfg, root / sc.archivo
        real = dict(mode="real", enabled=True)
        self.jev = jev if jev is not None else (make_jev(dataclasses.replace(cfg.jev, **real))
                                                if sc.jev else None)
        self.muse = muse if muse is not None else (make_muse(dataclasses.replace(cfg.muse, **real))
                                                   if sc.muse else None)
        self._positioning = positioning or (lambda sym: binance.fetch_positioning(
            sym, sc.contexto_periodo, sc.oi_horizonte_h, sc.taker_horizonte_h,
            timeout=cfg.datos.timeout_s, retries=cfg.datos.retries))
        self._lock = threading.Lock()
        self._seen: Set[Tuple[str, str]] = self._load_seen()

    def _load_seen(self) -> Set[Tuple[str, str]]:
        if not self.path.exists():
            return set()
        seen = set()
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                seen.add((r["symbol"], r["candle_time"]))
            except (ValueError, KeyError):
                continue
        return seen

    def review(self, cards: List[SignalCard], strategy) -> List[Dict]:
        """Revisa las señales nuevas (máx. `max_senales_por_escaneo`). Devuelve lo registrado."""
        todo: Dict[Tuple[str, str], SignalCard] = {}
        for c in cards:
            key = (c.symbol, c.candle_time)
            if c.strategy_signal and key not in self._seen:
                todo.setdefault(key, c)
        # Racimo: cuántas señales del escaneo van en cada dirección (también las descartadas)
        same: Dict[str, int] = {}
        for d in {(c.symbol, c.candle_time): c.strategy_signal["direction"]
                  for c in cards if c.strategy_signal}.values():
            same[d] = same.get(d, 0) + 1
        out = []
        cap = self.cfg.sombra.max_senales_por_escaneo
        # TODAS las señales nuevas guardan su posicionamiento (gratis: base de un futuro modelo
        # local v2); los modelos (de pago) solo revisan las `cap` primeras
        for i, c in enumerate(todo.values()):
            rec = self._one(c, strategy, same.get(c.strategy_signal["direction"], 1), models=i < cap)
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
                self._seen.add((c.symbol, c.candle_time))
            out.append(rec)
        return out

    def _one(self, c: SignalCard, strategy, same_direction: int, models: bool = True) -> Dict:
        side = SIDE[c.strategy_signal["direction"]]
        rec: Dict = {"symbol": c.symbol, "candle_time": c.candle_time, "direction": side,
                     "model_score": c.model_score, "shown": c.direction != "esperar",
                     "generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
                     "revisada": models, "jev": None, "muse": None, "cadena": None, "errores": []}
        raw = None
        try:
            raw = self._positioning(c.symbol)
        except Exception as e:  # noqa: BLE001 - sin posicionamiento, los modelos revisan igual
            rec["errores"].append(f"posicionamiento: {e}"[:200])
        extra = positioning_categories(raw, same_direction, self.cfg.features)
        rec["posicionamiento"] = {"categorias": extra, "crudo": raw}
        if not models:
            return rec
        if self.jev is not None:
            try:
                d = self.jev.decide(c.categories, strategy.model_context(c.categories))
                rec["jev"] = {"probs": d.probs, "p_lado": d.prob(side), "extras": d.extras,
                              "version": d.model_version, "uso": d.usage}
            except Exception as e:  # noqa: BLE001 - registrar y seguir
                rec["errores"].append(f"jev: {e}"[:200])
        m = None
        if self.muse is not None:
            try:
                m = self.muse.review(MuseRequest(
                    symbol=c.symbol, timeframe=c.timeframe, direction=side, probability=None,
                    candle_time=c.candle_time, categories={**c.categories, **extra},
                    strategy_note=strategy.description))
                rec["muse"] = {"veredicto": m.verdict, "p": m.prob, "regimen": m.regime, "nota": m.note,
                               "riesgos": list(m.risks), "version": m.model_version,
                               "prompt": m.prompt_version, "tokens_in": m.input_tokens,
                               "tokens_out": m.output_tokens, "coste_usd": round(m.cost_usd, 6),
                               "factores": dict(m.factors)}
            except Exception as e:  # noqa: BLE001
                rec["errores"].append(f"muse: {e}"[:200])
                m = None
        # Cadena Muse -> Jev: Muse razona (factores), Jev juzga y calibra una sola pregunta sí/no
        if self.cfg.sombra.cadena and m is not None and m.factors and hasattr(self.jev, "outcome"):
            cats = {**c.categories, **extra}
            try:
                o = self.jev.outcome(side, cats, m.factors, strategy.model_context(cats))
                rec["cadena"] = {"p": o.p, "confianza": round(o.confidence, 4),
                                 "version": o.model_version, "uso": o.usage}
            except Exception as e:  # noqa: BLE001
                rec["errores"].append(f"cadena: {e}"[:200])
        return rec
