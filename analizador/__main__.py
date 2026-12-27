"""Punto de entrada: python -m analizador [--strategy nombre] [--real] [--config ruta.yaml] [--no-browser]"""
from __future__ import annotations

import argparse
import dataclasses
import sys

from .apikeys import MissingKeyError
from .config import load_config
from .pipeline import Analyzer
from .ui.server import serve


def main():
    ap = argparse.ArgumentParser(description="Analizador de probabilidad de entrada (solo análisis)")
    ap.add_argument("--config", default=None, help="ruta del YAML (por defecto config.yaml)")
    ap.add_argument("--strategy", default=None, help="sobrescribe estrategia_activa del YAML")
    ap.add_argument("--real", action="store_true",
                    help="usa Jev y Muse reales en esta sesión (claves en .env); gasta dinero")
    ap.add_argument("--no-browser", action="store_true", help="no abrir el navegador")
    args = ap.parse_args()
    cfg = load_config(args.config)
    if args.strategy:
        cfg = cfg.with_strategy(args.strategy)
    if args.real:
        # Jev entra en modo informativo (lo fija config: role); no filtra la entrada
        cfg = dataclasses.replace(cfg, jev=dataclasses.replace(cfg.jev, mode="real", enabled=True),
                                  muse=dataclasses.replace(cfg.muse, mode="real", enabled=True))
    try:
        analyzer = Analyzer(cfg)
    except MissingKeyError as e:
        sys.exit(f"No se puede arrancar con modelos reales: {e}")
    print(f"Estrategia: {cfg.estrategia_activa} · "
          f"Jev: {f'{cfg.jev.mode} ({cfg.jev.role})' if cfg.jev.enabled else 'desactivado'} · "
          f"Muse: {cfg.muse.mode if cfg.muse.enabled else 'desactivado'}")
    if args.real:
        print("Modelos reales en la tarjeta (gastan dinero): Jev en cada análisis; Muse solo cuando "
              "la tarjeta tiene entrada. No filtran nada que no esté validado.")
    serve(analyzer, open_browser=False if args.no_browser else None)


if __name__ == "__main__":
    main()
