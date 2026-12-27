"""Scanner por consola: mismo pipeline que el botón Escanear de la interfaz.

NO ejecuta órdenes; solo informa. Uso:
  python -m analizador.scanner --once
  python -m analizador.scanner --pairs BTCUSDT ETHUSDT --once
  python -m analizador.scanner            # repite al cierre de cada vela de la estrategia
                                          # (registra todas las señales: forward test)
"""
from __future__ import annotations

import argparse
import time
from typing import List

import pandas as pd

from . import paths, posicionamiento, respaldo
from .card import DISCLAIMER, SignalCard
from .config import load_config
from .notify import entries_message, notify, send_telegram, telegram_keys
from .data.binance import _INTERVAL_MS
from .pipeline import Analyzer


def print_cards(cards: List[SignalCard], elapsed_s: float) -> None:
    ts = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d %H:%M UTC")
    entries = [c for c in cards if c.direction != "esperar"]
    print(f"\n[{ts}] Entradas: {len(entries)}  (escaneo en {elapsed_s:.1f}s)")
    if not entries:
        print("  (ninguna)")
    for i, c in enumerate(entries[:10]):
        p = c.plan or {}
        mark = "★" if i < 3 else " "
        prob = f"{c.probability:.0%}" if c.probability is not None else "—"
        extra = (f"score={c.strategy_score} " if c.strategy_score is not None else "") + \
                (f"({c.probability_source}) " if c.probability_source else "")
        print(f" {mark} {c.symbol:<12} {c.direction:<6} prob={prob} {extra}"
              f"entrada={p.get('entry', 0):.6g} SL={p.get('sl', 0):.6g} TP1={p.get('tp1', 0):.6g} "
              f"qty={p.get('qty')}")
    dropped = [c for c in cards if c.direction == "esperar" and c.model_score is not None]
    if dropped:
        print(f"  Descartadas por el modelo local: {', '.join(c.symbol for c in dropped)}")
    if cards and cards[0].notice:
        print(f"  ⚠ {cards[0].notice}")
    print(f"  {DISCLAIMER}")


def next_scan_at(now_s: float, step_s: float, margin_s: float) -> float:
    """Momento (reloj de pared) del próximo escaneo: cierre de vela siguiente + margen."""
    return now_s - (now_s % step_s) + step_s + margin_s


def wait_until(target_s: float, chunk_s: float, clock=time.time, sleeper=time.sleep) -> None:
    """Espera hasta `target_s` en tramos cortos mirando el reloj de pared. Un sleep largo no
    sirve: en macOS no avanza mientras el Mac está en reposo y al despertar se pierden cierres."""
    while True:
        left = target_s - clock()
        if left <= 0:
            return
        sleeper(min(chunk_s, left))


def main():
    ap = argparse.ArgumentParser(description="Scanner bajo demanda (informativo)")
    ap.add_argument("--config", default=None, help="ruta del YAML (por defecto config.yaml)")
    ap.add_argument("--pairs", nargs="*", default=None)
    ap.add_argument("--profile", default=None)
    ap.add_argument("--strategy", default=None, help="sobrescribe estrategia_activa del YAML")
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()

    cfg = load_config(args.config)
    analyzer = Analyzer(cfg.with_strategy(args.strategy) if args.strategy else cfg)
    alerts = analyzer.cfg.avisos
    telegram = None
    if alerts.enabled and alerts.telegram:
        from .apikeys import MissingKeyError
        try:
            telegram = telegram_keys()
            print("Avisos de Telegram activos")
            if alerts.telegram_comandos:
                from .telegram_bot import start
                start(analyzer.cfg, **telegram)
                print("Consultas por Telegram activas")
        except MissingKeyError as e:
            print(f"Telegram desactivado: {e}")

    def alert(title: str, msg: str) -> None:
        notify(title, msg, alerts.sonido or None)
        if telegram and not send_telegram(**telegram, text=f"{title}\n{msg}",
                                          timeout_s=alerts.telegram_timeout_s):
            print("  Aviso de Telegram fallido", flush=True)

    shadow = None
    if analyzer.cfg.sombra.enabled:
        from .apikeys import MissingKeyError
        from .sombra import Shadow
        try:
            shadow = Shadow(analyzer.cfg, paths.ROOT)
            print(f"Modo sombra activo (Jev y Muse reales, no filtran) → {shadow.path}")
        except MissingKeyError as e:
            print(f"Modo sombra desactivado: {e}")
    d = analyzer.cfg.datos
    step_s = _INTERVAL_MS[analyzer.cfg.strategy.signal_tf] // 1000
    retries_left = d.scan_retry_max
    while True:
        t0 = time.perf_counter()
        try:
            cards = analyzer.scan(args.profile, args.pairs)
            print_cards(cards, time.perf_counter() - t0)
            msg = entries_message(cards)
            if msg and alerts.enabled:
                alert("Analizador · entradas", msg)
            if shadow is not None:
                try:
                    recs = shadow.review(cards, analyzer.strategy)
                    if recs:
                        cost = sum((r["muse"] or {}).get("coste_usd", 0.0) for r in recs)
                        errs = sum(bool(r["errores"]) for r in recs)
                        print(f"  Sombra: {len(recs)} señales revisadas por Jev/Muse "
                              f"(Muse ~${cost:.4f}" + (f", {errs} con error" if errs else "") + ")")
                except OSError as e:     # la sombra nunca para el forward test
                    print(f"  Sombra fallida: {e}")
            try:
                for path in respaldo.daily(paths.ROOT, analyzer.cfg.respaldo):
                    print(f"  Respaldo: {path}")
            except OSError as e:     # un respaldo fallido no debe parar el forward test
                print(f"  Respaldo fallido: {e}")
            try:
                r = posicionamiento.collect_if_due(analyzer.cfg, paths.ROOT)
                if r:
                    print(f"  Posicionamiento: {r['filas_nuevas']} filas nuevas de {r['pares']} pares"
                          + (f", {len(r['errores'])} con error" if r["errores"] else ""))
            except Exception as e:  # noqa: BLE001 - ni reintenta el escaneo ni para el forward test
                print(f"  Posicionamiento fallido: {e}")
            retries_left = d.scan_retry_max
        except Exception as e:  # un fallo puntual (red, Binance) no debe parar el forward test
            if args.once:
                raise
            ts = pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%d %H:%M UTC")
            if retries_left > 0:            # p. ej. la red aún no está lista al despertar
                retries_left -= 1
                print(f"\n[{ts}] ERROR en el escaneo: {e}. Reintento en {d.scan_retry_s:.0f} s "
                      f"(quedan {retries_left}).", flush=True)
                wait_until(time.time() + d.scan_retry_s, d.scan_wait_chunk_s)
                continue
            print(f"\n[{ts}] ERROR en el escaneo: {e}. Se reintenta en el próximo cierre.", flush=True)
            if alerts.enabled and alerts.avisar_errores:
                alert("Analizador · error del scanner", f"{e}"[:180])
            retries_left = d.scan_retry_max
        if args.once:
            return
        target = next_scan_at(time.time(), step_s, d.scan_close_margin_s)
        print(f"  Próximo escaneo en ~{int((target - time.time()) // 60)} min (cierre de vela de "
              f"{analyzer.cfg.strategy.signal_tf}).", flush=True)
        wait_until(target, d.scan_wait_chunk_s)
        late_s = time.time() - target
        if late_s > step_s:
            print(f"  El Mac estuvo en reposo: se perdieron {int(late_s // step_s)} cierre(s) de vela; "
                  f"se escanea ya.", flush=True)


if __name__ == "__main__":
    main()
