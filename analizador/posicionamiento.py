"""Archivo local de posicionamiento para un futuro modelo local v2.

Binance solo sirve ~30 días de estas series (endpoints públicos /futures/data): lo que no se guarda
a tiempo se pierde. El scanner llama a `collect_if_due` tras cada escaneo y, cada `cada_horas`,
añade lo nuevo de todo el universo a un único parquet. No toca señales, forward ni sombra.

Cada fila (symbol, time) contiene solo lo que se sabía en `time` (sin mirar el futuro):
  oi, oi_usdt                     interés abierto en `time`
  cuentas_ls, cuentas_largos      largos / cortos de todas las cuentas en `time`
  top_ls, top_largos              largos / cortos de posiciones de los top traders en `time`
  taker_compra, taker_venta       volumen agresivo del periodo que TERMINA en `time`
                                  (Binance lo fecha al inicio del periodo: se desplaza +1 periodo)

  python -m analizador.posicionamiento     # actualiza ahora (la primera vez, ~30 días atrás)
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

import pandas as pd

from . import paths
from .config import AppConfig, PositioningConfig, load_config
from .data import binance
from .data.binance import _INTERVAL_MS

# endpoint -> ({campo de Binance: columna}, ¿fechado al inicio del periodo?)
SERIES: Dict[str, tuple] = {
    "openInterestHist": ({"sumOpenInterest": "oi", "sumOpenInterestValue": "oi_usdt"}, False),
    "globalLongShortAccountRatio": ({"longShortRatio": "cuentas_ls",
                                     "longAccount": "cuentas_largos"}, False),
    "topLongShortPositionRatio": ({"longShortRatio": "top_ls", "longAccount": "top_largos"}, False),
    "takerlongshortRatio": ({"buyVol": "taker_compra", "sellVol": "taker_venta"}, True),
}
COLUMNS = [c for fields, _ in SERIES.values() for c in fields.values()]

Fetch = Callable[[str, str, str, int], List[dict]]


def file_path(root: Path, pcfg: PositioningConfig) -> Path:
    p = Path(pcfg.archivo)
    return p if p.is_absolute() else root / p


def load(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=["symbol", "time"] + COLUMNS)
    return pd.read_parquet(path)


def _to_frame(symbol: str, rows: List[dict], fields: Dict[str, str], shift_ms: int) -> pd.DataFrame:
    df = pd.DataFrame([{**{col: float(r[k]) for k, col in fields.items()},
                        "time": int(r["timestamp"]) + shift_ms} for r in rows])
    df["time"] = pd.to_datetime(df["time"], unit="ms", utc=True)
    df["symbol"] = symbol
    return df


def update_symbol(old: pd.DataFrame, symbol: str, fetch: Fetch, now_ms: int,
                  pcfg: PositioningConfig) -> pd.DataFrame:
    """Filas nuevas de `symbol`: cada serie desde su último dato guardado (o `max_dias_atras`)."""
    step = _INTERVAL_MS[pcfg.periodo]
    oldest = now_ms - int(pcfg.max_dias_atras * 86_400_000)
    mine = old[old["symbol"] == symbol]
    parts = []
    for endpoint, (fields, at_start) in SERIES.items():
        shift = step if at_start else 0
        cols = list(fields.values())
        have = mine.dropna(subset=cols, how="all")["time"]
        start = oldest if have.empty else max(oldest, int(have.max().value // 1_000_000) - shift + step)
        rows = fetch(symbol, endpoint, pcfg.periodo, start)
        if rows:
            parts.append(_to_frame(symbol, rows, fields, shift))
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def merge(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Une por (symbol, time); las series de cada endpoint llegan en filas separadas."""
    if new.empty:
        return old
    both = pd.concat([old, new], ignore_index=True)
    out = both.groupby(["symbol", "time"], as_index=False)[COLUMNS].last()
    return out.sort_values(["symbol", "time"]).reset_index(drop=True)


def save(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    df.to_parquet(tmp, index=False)
    tmp.replace(path)               # el archivo solo cambia completo


def collect(cfg: AppConfig, root: Path, fetch: Optional[Fetch] = None,
            universe: Optional[List[str]] = None, now_ms: Optional[int] = None) -> Dict:
    pcfg = cfg.posicionamiento
    fetch = fetch or (lambda s, e, p, start: binance.fetch_positioning_history(
        s, e, p, start, pause_s=pcfg.pausa_s))
    universe = universe or binance.get_universe(cfg.strategy, limit=pcfg.max_pares or None)
    now_ms = now_ms or int(time.time() * 1000)
    path = file_path(root, pcfg)
    df = load(path)
    before, errors = len(df), []
    for sym in universe:
        try:
            df = merge(df, update_symbol(df, sym, fetch, now_ms, pcfg))
        except binance.DataError as e:   # un par sin datos no para el resto
            errors.append(f"{sym}: {e}"[:200])
    save(df, path)
    return {"archivo": str(path), "pares": len(universe), "filas_nuevas": len(df) - before,
            "filas": len(df), "errores": errors}


def collect_if_due(cfg: AppConfig, root: Path, now_s: Optional[float] = None) -> Optional[Dict]:
    """Actualiza si está activado y la última actualización tiene más de `cada_horas`."""
    pcfg = cfg.posicionamiento
    if not pcfg.enabled:
        return None
    path = file_path(root, pcfg)
    now_s = now_s or time.time()
    if path.exists() and now_s - path.stat().st_mtime < pcfg.cada_horas * 3600:
        return None
    return collect(cfg, root)


def main() -> int:
    ap = argparse.ArgumentParser(description="Archivo de posicionamiento (Binance, público)")
    ap.add_argument("--config", default=None)
    args = ap.parse_args()
    t0 = time.perf_counter()
    r = collect(load_config(args.config), paths.ROOT)
    print(f"{r['pares']} pares · {r['filas_nuevas']} filas nuevas · {r['filas']} en total "
          f"→ {r['archivo']} ({time.perf_counter() - t0:.0f} s)")
    for e in r["errores"]:
        print(f"  ! {e}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
