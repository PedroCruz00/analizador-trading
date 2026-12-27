"""Pipeline de análisis bajo demanda: datos -> estrategia -> features -> Jev -> Muse -> riesgo -> tarjeta.

Independiente de la UI: la interfaz, el scanner y los tests llaman a Analyzer.
Reglas de combinación (aquí, no en los clientes):
  - La estrategia decide si hay setup y sus niveles (reglas deterministas).
  - Jev da la probabilidad; la entrada solo se muestra si la de esa dirección >= jev.min_prob.
  - Muse solo revisa si hay entrada: confirma, rebaja (prob x downgrade_factor) o veta.
    Nunca sube la probabilidad ni toca niveles. Si falla, la tarjeta sale con aviso.
  - risk/ calcula tamaño y redondeos. Ningún modelo toca números de la posición.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Callable, Dict, List, Optional

import pandas as pd

from . import __version__
from .card import SignalCard
from .config import AppConfig
from .data import binance
from .data.snapshot import MarketSnapshot, fetch_snapshot
from .features import build_features
from .jev import JevClient, JevDecision, make_jev
from . import execution
from . import limits as loss_limits
from .journal import Journal
from .metrics import AnalysisLog
from .portfolio import check as portfolio_check
from .muse import MuseClient, MuseRequest, MuseReview, make_muse
from .backtest import open_trade_signal
from .risk import Levels, plan_position
from .ranker import LocalRanker, btc_regime_frame, live_features
from .strategies import get_strategy
from .strategy_base import Evaluation

SIDE = {"LONG": "compra", "SHORT": "venta"}
# Resumen de cada tarjeta que se guarda del último escaneo
SCAN_CARD_KEYS = ("symbol", "direction", "probability", "probability_source", "model_score",
                  "candle_time", "reasons", "warnings", "senal_repetida", "strategy_signal")
JEV_EXTRA_LABELS = {"continuacion": "continuación", "agotamiento": "agotamiento",
                    "condiciones_normales": "condiciones normales"}


class _Timer:
    def __init__(self):
        self.ms: Dict[str, float] = {}

    @contextmanager
    def __call__(self, stage: str):
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.ms[stage] = round(self.ms.get(stage, 0.0) + (time.perf_counter() - t0) * 1000, 1)


def _hash(obj) -> str:
    blob = json.dumps(dataclasses.asdict(obj), sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:10]


class Analyzer:
    def __init__(self, cfg: AppConfig, jev: Optional[JevClient] = None,
                 muse: Optional[MuseClient] = None,
                 fetch: Callable[..., MarketSnapshot] = fetch_snapshot,
                 log=None, ranker: Optional[LocalRanker] = None,
                 btc_fetch: Optional[Callable] = None, journal: Optional[Journal] = None):
        self.cfg = cfg
        # Cartera: lee el diario de posiciones abiertas (solo si está activada)
        self.journal = journal
        if self.journal is None and cfg.cartera.enabled:
            from . import paths as _paths
            self.journal = Journal(_paths.ROOT / cfg.cartera.diario, cfg.strategy.fee_per_side())
        self.jev = jev if jev is not None else make_jev(cfg.jev)
        self.muse = muse if muse is not None else make_muse(cfg.muse)
        self.fetch = fetch
        self.log = log if log is not None else AnalysisLog()
        self.strategy = get_strategy(cfg.estrategia_activa)
        # Nivel 1: modelo local, solo para la estrategia para la que se validó
        m = cfg.modelo_local
        self.ranker = ranker
        if self.ranker is None and m.enabled and m.strategy == self.strategy.name:
            from . import paths
            self.ranker = LocalRanker.load(paths.ROOT / m.path)
        self._btc_fetch = btc_fetch or (lambda sym, tf, n: binance.fetch_recent(
            sym, tf, n, timeout=cfg.datos.timeout_s, retries=cfg.datos.retries))
        self._btc_cache: Dict = {}
        self._versions = {
            "app": __version__,
            "features": cfg.features.version,
            "estrategia": f"{self.strategy.name}@{_hash(cfg.strategy)}",
            "config": cfg.fingerprint(),
        }
        if self.ranker is not None:
            self._versions["modelo_local"] = self.ranker.version

    def _btc_row(self, candle_close: pd.Timestamp) -> Optional[Dict[str, str]]:
        """Régimen de BTC en la vela que cierra con la de la señal (caché por vela)."""
        if candle_close in self._btc_cache:
            return self._btc_cache[candle_close]
        p, s = self.ranker.payload, self.cfg.strategy
        df = self._btc_fetch(p.get("btc_symbol", "BTCUSDT"), s.signal_tf, self.cfg.datos.live_signal_candles)
        df = df[df["close_time"] <= candle_close]
        if df.empty:
            return None
        frame = btc_regime_frame(df, p.get("btc_ema_period", 50), s.impulse_long_bars, s.impulse_long_bins)
        row = frame.iloc[-1].to_dict()
        self._btc_cache = {candle_close: row}
        return row

    # ------------------------------------------------------------------ #
    # API pública
    # ------------------------------------------------------------------ #
    def analyze(self, symbol: str, profile: Optional[str] = None) -> SignalCard:
        """Análisis completo de un par (lo que dispara el botón Analizar)."""
        symbol = symbol.strip().upper()
        timer = _Timer()
        with timer("datos"):
            snap = self.fetch(symbol, self.cfg)
        card = self.analyze_snapshot(snap, profile, timer=timer)
        self.log.append(card.to_dict())
        return card

    def scan(self, profile: Optional[str] = None,
             symbols: Optional[List[str]] = None) -> List[SignalCard]:
        """Escanea el universo bajo demanda. Devuelve solo pares con entrada, mejores primero.

        Ahorro: 1) velas solas para todos (sin libro/funding); 2) libro + funding +
        Jev solo para los que tienen setup; 3) Muse solo para los `scan_top_n` mejores.
        """
        s, d = self.cfg.strategy, self.cfg.datos
        symbols = symbols or binance.get_universe(s, limit=d.scan_universe_limit)

        def light(sym):
            try:
                snap = self.fetch(sym, self.cfg, with_book=False)
                return sym, ("senal" if self._evaluate(snap).signal else "sin_senal")
            except binance.DataError:
                return sym, "error"

        with ThreadPoolExecutor(max_workers=d.scan_workers) as pool:
            light_results = list(pool.map(light, symbols))
            candidates = [sym for sym, st in light_results if st == "senal"]

            def full(sym):
                try:
                    snap = self.fetch(sym, self.cfg)
                    return snap, self.analyze_snapshot(snap, profile, use_muse=False)
                except binance.DataError:
                    return None

            results = [r for r in pool.map(full, candidates) if r]

        def rank(card):
            return (card.direction != "esperar", card.strategy_score or 0, card.probability or 0)

        results.sort(key=lambda r: rank(r[1]), reverse=True)
        # Reparto de huecos de la cartera por orden de calidad: cada entrada se re-evalúa
        # contando las mejores ya asignadas en este escaneo. Muse solo para las N primeras.
        cards: List[SignalCard] = []
        accepted: List[Dict] = []
        muse_left = self.cfg.muse.scan_top_n
        for snap, card in results:
            if card.direction != "esperar":
                use_muse = muse_left > 0
                card = self.analyze_snapshot(snap, profile, use_muse=use_muse, extra_open=accepted)
                muse_left -= int(use_muse)
                if card.direction != "esperar" and card.plan:
                    accepted.append({"symbol": card.symbol, "direction": card.direction,
                                     "risk_usdt": float(card.plan["loss_at_sl"])})
            cards.append(card)
            self.log.append(card.to_dict())
        # Resumen para la interfaz: qué se analizó y por qué hay (o no) entradas
        self.last_scan_stats = {
            "analizados": len(symbols),
            "con_senal": len(candidates),
            "errores": sum(st == "error" for _, st in light_results),
            "entradas": sum(c.direction != "esperar" for c in cards),
            "descartadas_modelo": sum(c.direction == "esperar" and c.model_score is not None
                                      for c in cards),
        }
        # Reordenar: la revisión de Muse puede haber rebajado o vetado alguna
        cards = sorted(cards, key=rank, reverse=True)
        # Último escaneo (lo muestra la interfaz aunque lo haya hecho el scanner en segundo plano)
        self.log.save_scan({
            "generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
            "strategy": self.strategy.name, "profile": profile or self.cfg.riesgo.default_profile,
            "stats": self.last_scan_stats,
            "cards": [{k: c.to_dict()[k] for k in SCAN_CARD_KEYS} for c in cards]})
        return cards

    # ------------------------------------------------------------------ #
    # Núcleo
    # ------------------------------------------------------------------ #
    def _evaluate(self, snap: MarketSnapshot) -> Evaluation:
        """Evalúa la última vela cerrada con la estrategia activa (contexto completo)."""
        return self._prepare_and_evaluate(snap)[1]

    def _prepare_and_evaluate(self, snap: MarketSnapshot):
        s = self.cfg.strategy
        prepared = self.strategy.prepare(snap.df_signal, snap.df_trend, s)
        return prepared, self.strategy.evaluate_at(prepared, len(prepared) - 1, s, stop_early=False)

    def _open_positions(self, extra: Optional[List[Dict]] = None) -> List[Dict]:
        base = self.journal.open_positions() if self.journal is not None else []
        return base + list(extra or [])

    def analyze_snapshot(self, snap: MarketSnapshot, profile: Optional[str] = None,
                         use_muse: bool = True, timer: Optional[_Timer] = None,
                         extra_open: Optional[List[Dict]] = None) -> SignalCard:
        """extra_open: posiciones hipotéticas ya asignadas en este escaneo (reparto de huecos)."""
        cfg = self.cfg
        timer = timer or _Timer()
        profile = profile or cfg.riesgo.default_profile
        if profile not in cfg.riesgo.profiles:
            raise ValueError(f"Perfil de riesgo desconocido: {profile}")
        t_total = time.perf_counter()
        warnings: List[str] = []
        reasons: List[str] = []
        usage = {"jev_calls": 0, "jev_input_tokens": 0, "jev_output_tokens": 0,
                 "muse_calls": 0, "muse_input_tokens": 0, "muse_output_tokens": 0,
                 "muse_cached_tokens": 0, "muse_reasoning_tokens": 0, "muse_cost_usd": 0.0}

        with timer("estrategia"):
            prepared, ev = self._prepare_and_evaluate(snap)
        with timer("features"):
            fs = build_features(ev, snap, cfg.features)
        if snap.book is None:
            warnings.append("Sin order book: presión del libro y spread no disponibles")
        if snap.funding is None:
            warnings.append("Sin funding: dato no disponible")

        sig = ev.signal
        side = SIDE[sig["direction"]] if sig else None
        repeated: Optional[str] = None
        if sig:
            reasons.append(self.strategy.describe_signal(sig, fs.categories))
            # ¿El backtest validado ya tendría abierta una operación de este par?
            origin = open_trade_signal(self.strategy, prepared, len(prepared) - 1, cfg.strategy,
                                       cfg.ejecucion.repetida_lookback_x_timeout)
            if origin is not None:
                repeated = snap.df_signal["close_time"].iloc[origin].isoformat()
        else:
            reasons.append(f"Estrategia sin entrada: {ev.reject_reason}")

        # --- Jev ---
        # Sin Jev (desactivado) se comporta como informativo: la estrategia decide sola
        informative = cfg.jev.role == "informativo" or self.jev is None
        decision: Optional[JevDecision] = None
        if self.jev is not None and (sig or not cfg.jev.skip_without_signal):
            try:
                with timer("jev"):
                    decision = self.jev.decide(fs.categories,
                                               self.strategy.model_context(fs.categories))
            except TypeError:
                raise                       # categorías con números: error de programación
            except Exception as e:  # sin Jev no hay probabilidad
                warnings.append(f"Jev no disponible ({e}): " + (
                    "la entrada se muestra sin probabilidad" if informative
                    else "no se muestra la entrada"))
            if decision is not None and not decision.cached:
                usage.update(jev_calls=1,
                             jev_input_tokens=decision.usage.get("input_tokens", 0),
                             jev_output_tokens=decision.usage.get("output_tokens", 0))

        direction, probability = "esperar", None
        if decision is not None:
            probability = decision.prob("esperar")
        if sig and decision is not None:
            p = decision.prob(side)
            tag = " (caché)" if decision.cached else ""
            if informative:
                direction, probability = side, p
                reasons.append(f"Jev (informativo, no filtra): {side} {p:.0%}{tag}")
            else:
                reasons.append(f"Jev: {side} {p:.0%}{tag}")
                if p >= cfg.jev.min_prob:
                    direction, probability = side, p
                else:
                    reasons.append(f"Jev no confirma: {p:.0%} < mínimo {cfg.jev.min_prob:.0%}")
        elif sig and informative:
            direction = side                # Jev caído: en modo informativo no bloquea
        prob_source = "jev" if decision is not None else ""
        # --- Nivel 1: modelo local validado (manda sobre Jev, que no está validado) ---
        model_score: Optional[float] = None
        if sig and self.ranker is not None:
            try:
                btc = self._btc_row(snap.last_candle_close)
                feats = live_features(fs.categories, btc)
                for k in ("btc_tendencia", "btc_impulso_7d", "alineacion_btc"):
                    fs.categories[k] = feats[k]
                model_score = self.ranker.score(feats)
            except Exception as e:  # sin modelo, la tarjeta sigue con el acierto histórico
                warnings.append(f"Modelo local no disponible ({e})")
        if model_score is not None:
            if model_score < self.ranker.cut:
                reasons.append(f"Modelo local: {model_score:.0%} de acierto, bajo el corte "
                               f"{self.ranker.cut:.0%} (tercio bajo en backtest): se descarta")
                direction, probability, prob_source = "esperar", None, ""
            elif direction == side or informative:
                direction, probability, prob_source = side, model_score, "modelo"
                reasons.append(f"Modelo local: {model_score:.0%} de acierto (calibrado en backtest; "
                               f"supera el corte {self.ranker.cut:.0%})")
        # Sin probabilidad de un modelo: titular = acierto histórico medido de la estrategia
        hist = cfg.ui.historical_win_rate.get(self.strategy.name)
        if sig and direction == side and decision is None and model_score is None and hist is not None:
            probability, prob_source = hist, "historica"
            note = cfg.ui.historical_note.get(self.strategy.name, "")
            reasons.append(f"Acierto histórico de la estrategia: {hist:.0%}" + (f" ({note})" if note else ""))
        if decision is not None and decision.extras:
            reasons.append("Jev, preguntas (informativas): " + " · ".join(
                f"{JEV_EXTRA_LABELS.get(k, k)} {v:.0%}" for k, v in decision.extras.items()))

        # --- Límites de pérdida (operaciones reales del diario): capital actual y tamaño ---
        limites = None
        capital = cfg.riesgo.capital_usdt
        size_factor = 1.0
        if cfg.limites.enabled and self.journal is not None:
            limites = loss_limits.compute(self.journal.closed_positions(), capital, cfg.limites,
                                          snap.fetched_at)
            if cfg.limites.usar_capital_actual:
                capital = limites["capital_actual"]
            size_factor = limites["factor"] if not limites["pausa"] else 1.0
            if limites["pausa"] and direction != "esperar":
                reasons.extend(f"Límite de pérdidas: {m} → no abrir" for m in limites["motivos"])
                direction, probability, prob_source = "esperar", None, ""
            elif limites["motivos"] and direction != "esperar":
                warnings.extend(f"Límite de pérdidas: {m}" for m in limites["motivos"])

        # --- Cartera, paso 1 (antes de Muse, para no gastar revisiones en lo que no cabe) ---
        cartera = None
        portfolio_on = self.journal is not None
        open_pos = self._open_positions(extra_open) if portfolio_on else []
        if direction != "esperar" and portfolio_on:
            pre = portfolio_check(snap.symbol, direction, 0.0, open_pos, cfg.cartera, capital)
            if not pre["permitido"]:
                cartera = pre
                reasons.append(f"Cartera: {pre['motivo']} → no abrir")
                direction, probability, prob_source = "esperar", None, ""

        # --- Guardas de ejecución, paso 1 (sin tamaño; antes de Muse) ---
        ejecucion = None
        exec_on = cfg.ejecucion.enabled
        if direction != "esperar" and exec_on and sig:
            ejecucion = execution.pre_check(
                sig["price"], sig["atr"], snap.live_price, snap.last_candle_close, snap.fetched_at,
                snap.book.spread_bps if snap.book is not None else None, cfg.ejecucion)
            warnings.extend(f"Ejecución: {a}" for a in ejecucion["avisos"])
            if ejecucion["bloquear"]:
                reasons.extend(f"Ejecución: {m} → no entrar" for m in ejecucion["motivos"])
                direction, probability, prob_source = "esperar", None, ""

        # --- Muse (solo si hay entrada) ---
        review: Optional[MuseReview] = None
        if direction != "esperar" and use_muse and self.muse is not None:
            req = MuseRequest(symbol=snap.symbol, timeframe=cfg.strategy.signal_tf,
                              direction=direction, probability=probability,
                              candle_time=snap.last_candle_close.isoformat(),
                              categories=fs.categories,
                              strategy_note=self.strategy.description)
            try:
                with timer("muse"):
                    review = self.muse.review(req)
                if not review.cached:
                    usage.update(muse_calls=1, muse_input_tokens=review.input_tokens,
                                 muse_output_tokens=review.output_tokens,
                                 muse_cached_tokens=review.cached_tokens,
                                 muse_reasoning_tokens=review.reasoning_tokens,
                                 muse_cost_usd=round(review.cost_usd, 6))
            except Exception as e:  # el contexto nunca debe tumbar la tarjeta
                warnings.append(f"Sin revisión de contexto (Muse falló: {e})")
        elif direction != "esperar" and use_muse:
            warnings.append("Sin revisión de contexto (Muse desactivado)")

        if review is not None:
            reasons.append(f"Muse: {review.verdict} — {review.note}")
            if review.verdict == "veta":
                direction = "esperar"
                probability = decision.prob("esperar") if decision else None
            elif review.verdict == "rebaja" and prob_source in ("historica", "modelo"):
                reasons.append("Muse rebaja: la probabilidad medida no se modifica; tenlo en cuenta")
            elif review.verdict == "rebaja" and probability is not None:
                probability *= cfg.muse.downgrade_factor
                if not informative and probability < cfg.jev.min_prob:
                    reasons.append(f"Tras la rebaja, {probability:.0%} < mínimo; se espera")
                    direction = "esperar"
                    probability = decision.prob("esperar")

        # --- Riesgo (solo si hay entrada) ---
        plan = discarded = None
        perfiles: Dict[str, Dict] = {}
        if sig:
            with timer("riesgo"):
                levels = self._anchor_levels(sig, snap.live_price)
                pp = plan_position(levels, capital, cfg.riesgo.profiles[profile], snap.filters,
                                   cfg.strategy.fee_per_side(), budget_factor=size_factor)
                # Presupuesto nominal (sin reducciones): base para traducir objetivos de pérdida
                nominal_budget = capital * cfg.riesgo.profiles[profile].risk_pct / 100
                perfiles = self._profiles_table(levels, capital, snap, size_factor)
            plan_dict = dataclasses.asdict(pp)
            drift = abs(snap.live_price - sig["price"])
            if not exec_on and drift > cfg.riesgo.max_drift_atr * sig["atr"]:
                warnings.append(f"El precio se ha movido {drift / sig['atr']:.1f} ATR desde el "
                                f"cierre analizado: niveles desplazados")
            # --- Cartera, paso 2: con el riesgo exacto, ajustar tamaño al presupuesto ---
            if direction != "esperar" and pp.operable and portfolio_on:
                cartera = portfolio_check(snap.symbol, direction, float(pp.loss_at_sl), open_pos,
                                          cfg.cartera, capital)
                if not cartera["permitido"]:
                    reasons.append(f"Cartera: {cartera['motivo']} → no abrir")
                    direction, probability, prob_source = "esperar", None, ""
                elif cartera["escala"] < 1:
                    # La escala es sobre la pérdida REAL de la operación (puede ser menor que el
                    # presupuesto nominal si el apalancamiento máximo ya la limitaba): se traduce a
                    # un objetivo de pérdida exacto = lo que queda del presupuesto de la cartera.
                    target_loss = cartera["escala"] * float(pp.loss_at_sl)
                    pp = plan_position(levels, capital, cfg.riesgo.profiles[profile],
                                       snap.filters, cfg.strategy.fee_per_side(),
                                       budget_factor=target_loss / nominal_budget)
                    plan_dict = dataclasses.asdict(pp)
                    warnings.append(f"Cartera: {cartera['motivo']}")
            # --- Guardas de ejecución, paso 2: liquidez del libro y liquidación antes del stop ---
            if direction != "esperar" and pp.operable and exec_on:
                ejecucion = ejecucion or {}
                safe_lev = execution.safe_leverage(float(pp.entry), float(pp.sl), cfg.ejecucion)
                ejecucion["apalancamiento_max_seguro"] = safe_lev
                depth = None
                if snap.book is not None:
                    side_qty = snap.book.ask_qty if direction == "compra" else snap.book.bid_qty
                    depth = side_qty * snap.book.mid
                    ejecucion["profundidad_x"] = round(depth / float(pp.notional), 1) if pp.notional else None
                s_depth = execution.depth_scale(float(pp.notional), depth, cfg.ejecucion)
                s_lev = min(1.0, safe_lev / float(pp.leverage)) if pp.leverage > 0 else 1.0
                scale = min(s_depth, s_lev)
                if scale < 1:
                    why = ("la profundidad del libro" if s_depth <= s_lev else
                           f"el apalancamiento máximo seguro ({safe_lev}x: si no, la liquidación "
                           f"llegaría antes que el stop)")
                    pp = plan_position(levels, capital, cfg.riesgo.profiles[profile],
                                       snap.filters, cfg.strategy.fee_per_side(),
                                       budget_factor=scale * float(pp.loss_at_sl) / nominal_budget)
                    plan_dict = dataclasses.asdict(pp)
                    pct_txt = f"{scale:.0%}" if scale >= 0.01 else "menos del 1 %"
                    warnings.append(f"Ejecución: tamaño reducido al {pct_txt} por {why}")
            if direction != "esperar" and repeated:
                warnings.append(
                    f"Continuación de la señal de la vela que cerró a las "
                    f"{pd.Timestamp(repeated):%H:%M} UTC: esa operación seguiría abierta (ni SL, ni "
                    f"objetivo, ni tiempo agotado). Si ya entraste, no dupliques")
            if direction != "esperar":
                if pp.operable:
                    plan = plan_dict
                    if pp.capped_by_leverage:
                        warnings.append("Tamaño limitado por el apalancamiento máximo del perfil")
                    if pp.reason:
                        warnings.append(pp.reason)
                else:
                    reasons.append(f"Riesgo: no operable — {pp.reason}")
                    direction = "esperar"
                    discarded = plan_dict
            else:
                discarded = plan_dict

        # total = descarga (si la hubo) + todo lo demás
        timer.ms["total"] = round(timer.ms.get("datos", 0.0)
                                  + (time.perf_counter() - t_total) * 1000, 1)

        versions = dict(self._versions)
        if decision is not None:
            versions["jev"] = decision.model_version
        if review is not None:
            versions["muse"] = review.model_version
            versions["muse_prompt"] = review.prompt_version

        return SignalCard(
            symbol=snap.symbol, timeframe=cfg.strategy.signal_tf, profile=profile,
            direction=direction, probability=probability,
            probs=dict(decision.probs) if decision else {},
            strategy_score=sig["score"] if sig else None,
            reference_price=ev.price, live_price=snap.live_price,
            plan=plan, discarded_setup=discarded, reasons=reasons,
            categories=fs.categories,
            context=(dataclasses.asdict(review) if review else None),
            warnings=warnings,
            candle_time=snap.last_candle_close.isoformat(),
            generated_at=pd.Timestamp.now(tz="UTC").isoformat(),
            versions=versions, timings_ms=dict(timer.ms), usage=usage,
            notice=cfg.ui.strategy_notice.get(self.strategy.name, ""),
            jev_signals=dict(decision.extras) if decision else {},
            probability_source=prob_source if direction != "esperar" else ("jev" if decision else ""),
            model_score=model_score,
            cartera=cartera,
            ejecucion=ejecucion,
            limites=limites,
            perfiles=perfiles,
            senal_repetida=repeated,
            strategy_signal=({k: sig[k] for k in ("direction", "price", "sl", "tp1", "tp2", "atr")}
                             if sig else None),
        )

    def _profiles_table(self, levels: Levels, capital: float, snap: MarketSnapshot,
                        size_factor: float) -> Dict[str, Dict]:
        """Tamaño nominal de la misma operación con cada perfil (antes de cartera y liquidez):
        la dirección y los niveles no dependen del perfil; el tamaño y el riesgo, sí."""
        out = {}
        for name, prof in self.cfg.riesgo.profiles.items():
            pp = plan_position(levels, capital, prof, snap.filters, self.cfg.strategy.fee_per_side(),
                               budget_factor=size_factor)
            out[name] = {"risk_pct": prof.risk_pct, "operable": pp.operable, "qty": pp.qty,
                         "notional": pp.notional, "loss_at_sl": pp.loss_at_sl,
                         "gain_at_tp1": pp.gain_at_tp1, "capped_by_leverage": pp.capped_by_leverage}
        return out

    @staticmethod
    def _anchor_levels(sig: Dict, live_price: float) -> Levels:
        """Mantiene las distancias de la estrategia re-ancladas al precio actual
        (mismo criterio que el backtest al entrar en el open de t+1)."""
        ref = sig["price"]
        return Levels(direction=sig["direction"], entry=live_price,
                      sl=live_price + (sig["sl"] - ref),
                      tp1=live_price + (sig["tp1"] - ref),
                      tp2=live_price + (sig["tp2"] - ref))
