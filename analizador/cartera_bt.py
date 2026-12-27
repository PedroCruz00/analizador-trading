"""Efecto de las reglas de cartera y de los límites de pérdida sobre el conjunto de prueba del
modelo local (descriptivo).

  python -m analizador.cartera_bt

Las reglas están fijadas por principio en config.cartera; aquí solo se MIDE qué hacen
(retorno, drawdown, peor racha), sin ajustarlas a estos datos. Prioridad entre señales
simultáneas: mayor probabilidad del modelo.
"""
from __future__ import annotations

import heapq
import sys
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from . import paths
from .config import LossLimitsConfig, load_config
from .limits import compute as limits_compute
from .ranker import LocalRanker
from .validation import OUT_DIR as VALIDATION_DIR

RISK_PER_TRADE = 0.01


def load_trades() -> pd.DataFrame:
    test = pd.read_csv(paths.ROOT / "local_model_out" / "prueba.csv", parse_dates=["signal_time", "entry_time"])
    exits = pd.concat([
        pd.read_csv(VALIDATION_DIR / "trades.csv", parse_dates=["signal_time", "exit_time"]),
        pd.read_csv(paths.ROOT / "robustness_out" / "trades_retirados.csv", parse_dates=["signal_time", "exit_time"]),
    ])[["symbol", "signal_time", "exit_time"]].drop_duplicates(["symbol", "signal_time"])
    t = test.merge(exits, on=["symbol", "signal_time"], how="inner")
    t["side"] = t["direction"].map({"LONG": "compra", "SHORT": "venta"})
    return t.sort_values(["entry_time", "score"], ascending=[True, False]).reset_index(drop=True)


def apply_caps(t: pd.DataFrame, max_pos: Optional[int], max_dir: Optional[int]) -> pd.DataFrame:
    """Acepta señales por orden de llegada (y de puntuación si llegan a la vez)."""
    active: List[Dict] = []
    keep = []
    for row in t.itertuples(index=False):
        active = [a for a in active if a["exit"] >= row.entry_time]   # como backtest.run_portfolio
        if any(a["symbol"] == row.symbol for a in active):
            keep.append(False)
            continue
        if max_pos is not None and len(active) >= max_pos:
            keep.append(False)
            continue
        if max_dir is not None and sum(a["side"] == row.side for a in active) >= max_dir:
            keep.append(False)
            continue
        active.append({"symbol": row.symbol, "side": row.side, "exit": row.exit_time})
        keep.append(True)
    return t[np.array(keep)]


def metrics(t: pd.DataFrame) -> Dict:
    t = t.sort_values("exit_time")
    r = t["R"].to_numpy()
    eq = np.cumprod(1 + r * RISK_PER_TRADE)
    peak = np.maximum.accumulate(np.r_[1.0, eq])
    dd = float(((np.r_[1.0, eq] - peak) / peak).min())
    streak = cur = 0
    for x in r:
        cur = cur + 1 if x <= 0 else 0
        streak = max(streak, cur)
    months = t.groupby(t["exit_time"].dt.tz_localize(None).dt.to_period("M"))["R"].sum()
    return {"trades": int(len(r)), "media_R": round(float(r.mean()), 4), "total_R": round(float(r.sum()), 1),
            "max_drawdown_%": round(dd * 100, 1), "peor_racha_perdedora": int(streak),
            "meses_positivos_%": round(float((months > 0).mean()) * 100, 1)}


def simulate(t: pd.DataFrame, risk_pct: float, lcfg: Optional[LossLimitsConfig]) -> Dict:
    """Capital compuesto: cada trade arriesga risk_pct del capital al entrar. Con lcfg, a cada
    entrada se aplican los límites (mismo `limits.compute` que la app) con lo cerrado hasta ahí."""
    t = t.sort_values(["entry_time", "score"], ascending=[True, False])
    capital0 = 10_000.0
    equity, closed, pending = capital0, [], []
    curve, taken_r, half, paused = [capital0], [], 0, 0

    def settle(until):
        nonlocal equity
        # Solo lo cerrado ANTES de la vela de entrada: si sale durante esa vela, aún no se sabe
        while pending and pending[0][0] < until:
            exit_t, _, pnl, r = heapq.heappop(pending)
            equity += pnl
            closed.append({"closed_at": exit_t.isoformat(), "pnl_usdt": pnl, "R": r})
            curve.append(equity)

    for i, row in enumerate(t.itertuples(index=False)):
        settle(row.entry_time)
        factor = 1.0
        if lcfg is not None:
            lim = limits_compute(closed, capital0, lcfg, row.entry_time)
            if lim["pausa"]:
                paused += 1
                continue
            factor = lim["factor"]
            half += factor < 1
        pnl = row.R * risk_pct * factor * equity
        heapq.heappush(pending, (row.exit_time, i, pnl, row.R))
        taken_r.append(row.R)
    settle(pd.Timestamp.max.tz_localize("UTC"))
    curve = np.array(curve)
    peak = np.maximum.accumulate(curve)
    return {"trades": len(taken_r), "media_R": round(float(np.mean(taken_r)), 4),
            "retorno_total_%": round((curve[-1] / capital0 - 1) * 100, 1),
            "max_drawdown_%": round(float(((curve - peak) / peak).min()) * 100, 1),
            "a_medio_tamaño_%": round(half / max(len(taken_r), 1) * 100, 1),
            "omitidos_por_pausa": paused}


def main() -> int:
    cfg = load_config()
    ranker = LocalRanker.load(paths.ROOT / cfg.modelo_local.path)
    if ranker is None:
        print("Falta el modelo local exportado.")
        return 1
    pc = cfg.cartera
    t = load_trades()
    passed = t[t["score"] >= ranker.cut]
    rows = {
        "todas, sin límites (solo 1 por par)": apply_caps(t, None, None),
        "filtro del modelo, sin límites": apply_caps(passed, None, None),
        f"límites de cartera ({pc.max_posiciones} pos., {pc.max_por_direccion}/dirección), sin filtro":
            apply_caps(t, pc.max_posiciones, pc.max_por_direccion),
        "filtro del modelo + límites de cartera": apply_caps(passed, pc.max_posiciones, pc.max_por_direccion),
    }
    table = pd.DataFrame({k: metrics(v) for k, v in rows.items()}).T
    out = paths.ROOT / "cartera_bt_out"
    out.mkdir(exist_ok=True)
    table.to_csv(out / "comparacion.csv")
    pd.set_option("display.width", 200)
    print(f"Conjunto de prueba del modelo local: {len(t)} señales · riesgo {RISK_PER_TRADE:.0%} por trade\n")
    print(table.to_string())

    # Límites de pérdida (punto D) sobre "filtro del modelo + límites de cartera"
    capped = rows["filtro del modelo + límites de cartera"]
    sims = {
        "filtro + cartera, 1 % por trade": simulate(capped, 0.01, None),
        "filtro + cartera, 0,5 % por trade": simulate(capped, 0.005, None),
        "filtro + cartera, 0,5 % + límites de pérdida": simulate(capped, 0.005, cfg.limites),
    }
    sim_table = pd.DataFrame(sims).T
    sim_table.to_csv(out / "limites.csv")
    print("\nTamaño y límites de pérdida (capital compuesto):\n")
    print(sim_table.to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
