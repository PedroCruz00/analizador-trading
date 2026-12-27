"""Forward test: resuelve las señales registradas en vivo con lo que pasó después.

  python -m analizador.forward            # RECUENTO de señales (no muestra rendimientos)
  python -m analizador.forward --final    # veredicto: solo si se cumple la condición de parada
                                          # de PREREG_FORWARD.md (una sola vez)

Lee logs/analyses.jsonl, toma cada señal de la estrategia una sola vez por (par, vela) y,
cuando ya ha pasado su horizonte (timeout), la simula con el mismo motor del backtest:
entrada en el open de la vela siguiente, mismas distancias de SL/TP, mismos costes.
Compara las señales que el modelo local deja pasar con las que descarta. Sin sesgo de
supervivencia: son las monedas tal como se vieron en su momento.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from . import paths
from .backtest import simulate_trade
from .config import load_config
from .data.binance import _INTERVAL_MS, _download, _now_ms, _to_frame

OUT_DIR = paths.ROOT / "forward_out"

# Fijado por PREREG_FORWARD.md
PREREG_FILE = "PREREG_FORWARD.md"
TARGET_PASSING = 400        # señales resueltas que pasan el modelo
BOX_DAYS = 84               # caja de tiempo desde el sello
MIN_MEAN_R = 0.05


def load_signals(log_path: Path, strategy: str) -> pd.DataFrame:
    rows, seen = [], set()
    if not log_path.exists():
        return pd.DataFrame()
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        c = json.loads(line)
        sig = c.get("strategy_signal")
        if not sig or not str(c.get("versions", {}).get("estrategia", "")).startswith(strategy):
            continue
        key = (c["symbol"], c["candle_time"])
        if key in seen:                 # la misma vela analizada varias veces cuenta una vez
            continue
        seen.add(key)
        rows.append({"symbol": c["symbol"], "candle_time": pd.Timestamp(c["candle_time"]),
                     "direction": sig["direction"], "price": sig["price"], "sl": sig["sl"],
                     "tp1": sig["tp1"], "tp2": sig["tp2"], "model_score": c.get("model_score"),
                     "shown": c.get("direction") != "esperar", "generated_at": c.get("generated_at")})
    return pd.DataFrame(rows)


def resolve(row, candles: pd.DataFrame, cfg) -> Optional[Dict]:
    """Simula el trade de una señal; None si aún no ha pasado su horizonte."""
    after = candles[candles.index > row.candle_time - pd.Timedelta(milliseconds=1)]
    if len(after) < cfg.timeout_bars:
        return None
    after = after.iloc[: cfg.timeout_bars]
    entry = float(after["open"].iloc[0])
    sl = entry + (row.sl - row.price)
    tp1 = entry + (row.tp1 - row.price)
    tp2 = entry + (row.tp2 - row.price)
    res = simulate_trade(after["high"].to_numpy(), after["low"].to_numpy(), after["close"].to_numpy(),
                         0, row.direction, entry, sl, tp1, tp2, cfg)
    return {"R": res["R"], "exit_reason": res["exit_reason"]} if res.get("valid") else None


def evaluate(signals: pd.DataFrame, cut: Optional[float], fetch: Callable, cfg) -> pd.DataFrame:
    out = []
    step = _INTERVAL_MS[cfg.signal_tf]
    for sym, group in signals.groupby("symbol"):
        start = int(group["candle_time"].min().value // 1_000_000) - step
        end = min(int(group["candle_time"].max().value // 1_000_000) + step * (cfg.timeout_bars + 2), _now_ms())
        candles = fetch(sym, cfg.signal_tf, start, end)
        for row in group.itertuples(index=False):
            r = resolve(row, candles, cfg)
            kept = row.model_score is None or cut is None or row.model_score >= cut
            out.append({**row._asdict(), "kept": kept, "resolved": r is not None,
                        "R": r["R"] if r else np.nan, "exit_reason": r["exit_reason"] if r else ""})
    return pd.DataFrame(out)


def _binance_fetch(sym: str, tf: str, start_ms: int, end_ms: int) -> pd.DataFrame:
    df = _to_frame(_download(sym, tf, start_ms, end_ms))
    return df[df["close_time"] < pd.Timestamp(_now_ms(), unit="ms", tz="UTC")]


def summary(df: pd.DataFrame) -> Dict:
    res = df[df["resolved"]]
    def block(g):
        return {"n": int(len(g)), "media_R": round(float(g["R"].mean()), 4) if len(g) else None,
                "acierto": round(float((g["R"] > 0).mean()), 3) if len(g) else None}
    return {"señales": int(len(df)), "resueltas": int(len(res)), "pendientes": int((~df["resolved"]).sum()),
            "todas": block(res), "pasan_el_modelo": block(res[res["kept"]]),
            "descartadas_por_el_modelo": block(res[~res["kept"]])}


def counts(df: pd.DataFrame) -> Dict:
    """Solo recuentos: lo único que se puede mirar antes de la condición de parada."""
    res = df[df["resolved"]] if len(df) else df
    return {"señales": int(len(df)), "resueltas": int(len(res)),
            "resueltas_que_pasan": int(res["kept"].sum()) if len(res) else 0,
            "resueltas_descartadas": int((~res["kept"]).sum()) if len(res) else 0,
            "pendientes": int(len(df) - len(res))}


def stop_reached(c: Dict, sealed_at: pd.Timestamp, now: pd.Timestamp) -> Optional[str]:
    if c["resueltas_que_pasan"] >= TARGET_PASSING:
        return f"{TARGET_PASSING} señales resueltas que pasan el modelo"
    if now >= sealed_at + pd.Timedelta(days=BOX_DAYS):
        return f"caja de tiempo de {BOX_DAYS} días"
    return None


def final_result(df: pd.DataFrame, reason: str) -> Dict:
    from .validation import block_bootstrap_ci
    res = df[df["resolved"]]
    kept, drop = res[res["kept"]], res[~res["kept"]]
    lo, hi = (block_bootstrap_ci(kept["R"].to_numpy(), pd.to_datetime(kept["candle_time"]))
              if len(kept) > 1 else (float("nan"), float("nan")))
    mk = float(kept["R"].mean()) if len(kept) else float("nan")
    md = float(drop["R"].mean()) if len(drop) else float("nan")
    checks = {
        f">= {TARGET_PASSING} resueltas que pasan": len(kept) >= TARGET_PASSING,
        f"media R que pasan >= {MIN_MEAN_R}": mk >= MIN_MEAN_R,
        "IC95 inferior > 0": lo > 0,
        "pasan > descartadas": bool(len(drop) and mk > md),
    }
    scored = kept.dropna(subset=["model_score"])
    return {"veredicto": "CONFIRMA" if all(checks.values()) else (
                "NO concluyente" if len(kept) < TARGET_PASSING else "NO CONFIRMA"),
            "motivo_parada": reason, "criterios": checks,
            "pasan": {"n": int(len(kept)), "media_R": mk, "ic95": [lo, hi],
                      "acierto": float((kept["R"] > 0).mean()) if len(kept) else None,
                      "prob_media_modelo": float(scored["model_score"].mean()) if len(scored) else None},
            "descartadas": {"n": int(len(drop)), "media_R": md}}


def main() -> int:
    import argparse
    from . import prereg
    ap = argparse.ArgumentParser(description="Forward test de momentum_4h + modelo local")
    ap.add_argument("--final", action="store_true", help="veredicto (solo con la condición de parada)")
    args = ap.parse_args()
    try:
        seal = prereg.verify(paths.ROOT / PREREG_FILE)
    except (ValueError, FileNotFoundError) as e:
        print(e)
        return 1
    # Inicio = PRIMER sello (re-sellar por un cambio registrado no reinicia la prueba)
    sealed_at = pd.Timestamp(prereg.first_seal(archivo=PREREG_FILE)["sellado_utc"])
    app = load_config()
    m = app.modelo_local
    cfg = app.estrategias[m.strategy]
    signals = load_signals(paths.LOG_DIR / "analyses.jsonl", m.strategy)
    if not signals.empty:
        signals = signals[signals["candle_time"] > sealed_at]       # solo lo posterior al sello
    if signals.empty:
        print(f"Sin señales posteriores al sello ({sealed_at}). Deja el scanner funcionando.")
        return 0
    from .ranker import LocalRanker
    ranker = LocalRanker.load(paths.ROOT / m.path)
    df = evaluate(signals, ranker.cut if ranker else None, _binance_fetch, cfg)
    c = counts(df)
    now = pd.Timestamp.now(tz="UTC")
    reason = stop_reached(c, sealed_at, now)
    deadline = sealed_at + pd.Timedelta(days=BOX_DAYS)
    print(json.dumps({**c, "objetivo_que_pasan": TARGET_PASSING, "fin_caja_de_tiempo": str(deadline.date()),
                      "condicion_de_parada": reason or "no alcanzada"}, ensure_ascii=False, indent=2))
    if not args.final:
        return 0
    if reason is None:
        print("Aún no se cumple la condición de parada: no se muestran rendimientos.")
        return 1
    if (OUT_DIR / "resultado.json").exists():
        print(f"Ya existe {OUT_DIR / 'resultado.json'}: el veredicto es de una sola vez.")
        return 1
    OUT_DIR.mkdir(exist_ok=True)
    result = final_result(df, reason)
    df.to_csv(OUT_DIR / "senales.csv", index=False)
    (OUT_DIR / "resultado.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                                            encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
