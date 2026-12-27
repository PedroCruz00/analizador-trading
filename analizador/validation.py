"""Validación pre-registrada de momentum_4h (Preregistration.md). Una sola pasada.

  python -m analizador.validation --ensayo [--pairs ...]   # prueba del script en pares que
                                                          # NO son de validación; sin veredicto
  python -m analizador.validation --ejecutar              # LA validación: exige sello válido,
                                                          # corre una vez y emite GO / NO-GO

Todo lo que decide el resultado está en las constantes de este módulo y en el
pre-registro sellado; nada se ajusta durante la ejecución. `--ejecutar` se niega a
correr si el pre-registro cambió desde el sello, si la config de momentum no
coincide con la hipótesis o si ya existe un resultado (una sola pasada).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from . import paths, prereg
from .backtest import load_data, run_variants
from .config import MomentumConfig, load_config
from .data.binance import _get, exchange_info

# --------------------------------------------------------------------------- #
# Hipótesis y criterios (copiados del pre-registro: deben coincidir)
# --------------------------------------------------------------------------- #
PREREG_PARAMS = {
    "signal_tf": "4h", "rsi_period": 14, "rsi_threshold": 70.0, "atr_period": 14,
    "k_atr": 1.5, "timeout_bars": 12, "exit_mode": "tp1",
    "commission_per_side": 0.0005, "slippage_per_side": 0.0002,
}
MIN_MEAN_R = 0.05          # media de R neto >= 0,05
CI_LEVEL = 0.95            # 1 combinación: sin corrección por pruebas múltiples
MIN_TRADES = 400           # piso de potencia
MIN_PAIRS_POSITIVE = 0.60  # >= 60 % de pares con media positiva
TARGET_EDGE = 0.05         # para recalcular la n necesaria con el sigma observado

# --------------------------------------------------------------------------- #
# Detalles de ejecución (a fijar en el pre-registro antes de sellar)
# --------------------------------------------------------------------------- #
N_PAIRS = 40               # los 40 de mayor volumen 24h elegibles el día de la ejecución
MIN_HISTORY_DAYS = 365     # con al menos 1 año de historial
HISTORY_MONTHS = 72        # "todo el disponible": hasta 6 años hacia atrás
ALREADY_SEEN = ("ZILUSDT", "MANAUSDT", "GRTUSDT")  # mirados en la prueba del refactor
N_BOOT = 10_000
BOOT_BLOCK = "W"           # bootstrap por bloques semanales (las criptos se mueven juntas)
BOOT_SEED = 20261023

OUT_DIR = paths.ROOT / "validation_out"


# --------------------------------------------------------------------------- #
# Comprobaciones previas
# --------------------------------------------------------------------------- #
def config_mismatches(cfg: MomentumConfig) -> List[str]:
    return [f"{k}: config={getattr(cfg, k)!r} ≠ pre-registro={v!r}"
            for k, v in PREREG_PARAMS.items() if getattr(cfg, k) != v]


def select_universe(cfg: MomentumConfig, info: dict, volumes: Dict[str, float],
                    now_ms: float, exclude: Sequence[str]) -> List[str]:
    """Regla fija: PERPETUAL/TRADING/USDT, sin substrings excluidos, volumen >= mínimo,
    >= MIN_HISTORY_DAYS de historial, fuera de `exclude`; los N_PAIRS de mayor volumen."""
    min_age_ms = MIN_HISTORY_DAYS * 86_400_000
    eligible = []
    for s in info.get("symbols", []):
        sym = s["symbol"]
        if (s.get("contractType") != "PERPETUAL" or s.get("status") != "TRADING"
                or s.get("quoteAsset") != "USDT" or sym in exclude
                or any(x in sym for x in cfg.exclude_substrings)):
            continue
        if volumes.get(sym, 0.0) < cfg.min_volume_24h_usdt:
            continue
        if now_ms - s.get("onboardDate", now_ms) < min_age_ms:
            continue
        eligible.append(sym)
    return sorted(eligible, key=lambda x: -volumes.get(x, 0.0))[:N_PAIRS]


def excluded_pairs(cfg: MomentumConfig) -> List[str]:
    return sorted(set(cfg.priority_pairs) | set(ALREADY_SEEN))


def preflight() -> Optional[str]:
    """Motivo para NO ejecutar la validación, o None si se puede: sello válido y sin
    resultado previo (una sola pasada)."""
    try:
        prereg.verify()
    except ValueError as e:
        return str(e)
    if (OUT_DIR / "resultado.json").exists():
        return f"Ya existe {OUT_DIR / 'resultado.json'}: la validación es de una sola pasada."
    return None


# --------------------------------------------------------------------------- #
# Estadística
# --------------------------------------------------------------------------- #
def block_bootstrap_ci(r: np.ndarray, times: pd.Series, level: float = CI_LEVEL,
                       n_boot: int = N_BOOT, block: str = BOOT_BLOCK,
                       seed: int = BOOT_SEED) -> tuple:
    """IC de la media de R remuestreando bloques de calendario (semanas) completos.

    Los trades de una misma semana (en todos los pares) se remuestrean juntos, así la
    correlación entre pares no estrecha artificialmente el intervalo.
    """
    keys = pd.to_datetime(times).dt.tz_localize(None).dt.to_period(block)
    df = pd.DataFrame({"k": keys.values, "r": r}).groupby("k")["r"].agg(["sum", "count"])
    sums, counts = df["sum"].to_numpy(), df["count"].to_numpy()
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(sums), size=(n_boot, len(sums)))
    means = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    alpha = 1 - level
    return float(np.quantile(means, alpha / 2)), float(np.quantile(means, 1 - alpha / 2))


def evaluate(trades: pd.DataFrame) -> Dict:
    """Aplica los criterios GO / NO-GO del pre-registro a los trades de validación."""
    if trades.empty:
        return {"veredicto": "NO-GO", "motivo": "sin trades", "n_trades": 0}
    r = trades["R"].to_numpy()
    t = pd.to_datetime(trades["entry_time"])
    mid = t.min() + (t.max() - t.min()) / 2
    first, second = r[(t < mid).to_numpy()], r[(t >= mid).to_numpy()]
    lo, hi = block_bootstrap_ci(r, trades["entry_time"])
    by_pair = trades.groupby("symbol")["R"].mean()
    sigma = float(r.std(ddof=1)) if len(r) > 1 else float("nan")
    wins, losses = r[r > 0].sum(), -r[r <= 0].sum()

    checks = {
        "media_R >= 0.05": float(r.mean()) >= MIN_MEAN_R,
        "IC95 inferior > 0": lo > 0,
        "n_trades >= 400": len(r) >= MIN_TRADES,
        "positiva en ambas mitades": first.size > 0 and second.size > 0
                                     and first.mean() > 0 and second.mean() > 0,
        ">= 60% de pares positivos": float((by_pair > 0).mean()) >= MIN_PAIRS_POSITIVE,
    }
    return {
        "veredicto": "GO" if all(checks.values()) else "NO-GO",
        "criterios": checks,
        "n_trades": int(len(r)),
        "media_R": float(r.mean()),
        "ic95": [lo, hi],
        "sigma_R": sigma,
        "n_necesaria_para_0.05R": int(math.ceil((1.96 * sigma / TARGET_EDGE) ** 2)) if sigma == sigma else None,
        "profit_factor": float(wins / losses) if losses > 0 else float("inf"),
        "mitades": {"corte": str(mid), "media_1": float(first.mean()) if first.size else None,
                    "media_2": float(second.mean()) if second.size else None,
                    "n_1": int(first.size), "n_2": int(second.size)},
        "pares": {"n": int(len(by_pair)), "positivos": int((by_pair > 0).sum()),
                  "fraccion_positivos": float((by_pair > 0).mean()),
                  "media_por_par": {k: round(float(v), 4) for k, v in by_pair.items()}},
    }


def collect_trades(data: Dict[str, Dict[str, pd.DataFrame]], cfg: MomentumConfig) -> pd.DataFrame:
    """Todos los trades con máx. 1 abierto por par y sin tope global de posiciones:
    se mide la hipótesis por señal, no una cartera con 2 huecos."""
    res = run_variants(data, [cfg.copy_with(max_concurrent=10_000, max_per_symbol=1)])[0]
    return res["trades"]


# --------------------------------------------------------------------------- #
# Ejecución
# --------------------------------------------------------------------------- #
def _report(result: Dict, header: str) -> str:
    c = result
    lines = [header, "=" * len(header)]
    if c.get("n_trades", 0) == 0:
        return "\n".join(lines + ["Sin trades."])
    lines += [
        f"Trades: {c['n_trades']} · media R neto: {c['media_R']:+.4f} · "
        f"IC95 (bloques semanales): [{c['ic95'][0]:+.4f}, {c['ic95'][1]:+.4f}]",
        f"σ(R) = {c['sigma_R']:.3f} → n necesaria para detectar 0,05 R: ~{c['n_necesaria_para_0.05R']}",
        f"Profit factor: {c['profit_factor']:.2f} · mitades: {c['mitades']['media_1']:+.4f} "
        f"(n={c['mitades']['n_1']}) / {c['mitades']['media_2']:+.4f} (n={c['mitades']['n_2']})",
        f"Pares positivos: {c['pares']['positivos']}/{c['pares']['n']} "
        f"({c['pares']['fraccion_positivos']:.0%})",
        "",
    ]
    lines += [f"  [{'✓' if ok else '✗'}] {name}" for name, ok in c["criterios"].items()]
    return "\n".join(lines)


def run(pairs: List[str], cfg: MomentumConfig, out_dir: Path, header: str, meta: Dict) -> Dict:
    data = load_data(pairs, HISTORY_MONTHS, cfg)
    trades = collect_trades(data, cfg)
    result = evaluate(trades)
    out_dir.mkdir(parents=True, exist_ok=True)
    trades.to_csv(out_dir / "trades.csv", index=False)
    payload = {**meta, "pares": pairs, "resultado": result}
    (out_dir / "resultado.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2,
                                                      default=str), encoding="utf-8")
    print(_report(result, header))
    return payload


def main() -> int:
    ap = argparse.ArgumentParser(description="Validación pre-registrada de momentum_4h")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--ensayo", action="store_true",
                      help="probar el script en pares que NO son de validación (sin veredicto)")
    mode.add_argument("--ejecutar", action="store_true", help="LA validación (una sola vez)")
    ap.add_argument("--pairs", nargs="*", default=None, help="solo --ensayo")
    ap.add_argument("--out", default=None, help="solo --ensayo")
    args = ap.parse_args()

    cfg = load_config().estrategias["momentum_4h"]
    bad = config_mismatches(cfg)
    if bad:
        print("La config de momentum_4h no coincide con el pre-registro:\n  - " + "\n  - ".join(bad))
        return 1

    now_ms = time.time() * 1000
    info = exchange_info()
    volumes = {t["symbol"]: float(t.get("quoteVolume", 0.0)) for t in _get("/fapi/v1/ticker/24hr", {})}
    universe = select_universe(cfg, info, volumes, now_ms, excluded_pairs(cfg))
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")

    if args.ensayo:
        pairs = args.pairs or list(cfg.priority_pairs[:3])
        leaked = sorted(set(pairs) & set(universe))
        if leaked:
            print(f"Ensayo rechazado: {leaked} pertenecen al universo de validación.")
            return 1
        out = Path(args.out) if args.out else paths.ROOT / "validation_ensayo"
        run(pairs, cfg, out, "ENSAYO (no es la validación: pares excluidos, sin veredicto válido)",
            {"modo": "ensayo", "fecha_utc": stamp})
        return 0

    # --- La validación ---
    reason = preflight()
    if reason:
        print(reason)
        return 1
    seal = prereg.verify()
    if len(universe) < 30:
        print(f"Universo de validación con {len(universe)} pares (< 30): NO concluyente.")
        return 1
    payload = run(universe, cfg, OUT_DIR, "VALIDACIÓN PRE-REGISTRADA · momentum_4h",
                  {"modo": "validacion", "fecha_utc": stamp, "sello": seal,
                   "criterios": {"min_media_R": MIN_MEAN_R, "ic": CI_LEVEL, "min_trades": MIN_TRADES,
                                 "min_pares_positivos": MIN_PAIRS_POSITIVE}})
    print(f"\nVEREDICTO: {payload['resultado']['veredicto']}  (resultado en {OUT_DIR})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
