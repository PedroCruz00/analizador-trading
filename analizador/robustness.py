"""Pruebas de robustez del resultado de la validación de momentum_4h.

Solo MIDEN cuánto aguanta la ventaja con supuestos más duros; no cambian la
estrategia ni el veredicto (la validación es de una sola pasada). Escribe en
`robustness_out/`, nunca en `validation_out/`.

  python -m analizador.robustness

Pruebas:
  1. Funding real: cada trade paga (largo con tasa > 0) o cobra los funding que caen
     durante su vida, según el histórico público de Binance.
  2. Slippage x2 y x3 sobre los mismos pares.
  3. Cartera con tope de 2 / 5 / 10 posiciones simultáneas (lo que vería una cuenta).
  4. Supervivencia: la misma estrategia en perpetuos USDT ya retirados (SETTLING)
     que vivieron >= 1 año.
"""
from __future__ import annotations

import json
import sys
from typing import Dict, List

import numpy as np
import pandas as pd

from . import paths
from .backtest import compute_metrics, load_data, run_portfolio
from .config import MomentumConfig, load_config
from .data.binance import _INTERVAL_MS, exchange_info, fetch_funding_history
from .validation import (HISTORY_MONTHS, MIN_HISTORY_DAYS, OUT_DIR, block_bootstrap_ci,
                         collect_trades, evaluate)

ROB_DIR = paths.ROOT / "robustness_out"


def funding_r(trades: pd.DataFrame, funding: Dict[str, pd.Series], fee_per_side: float,
              bar_ms: int) -> np.ndarray:
    """Coste de funding de cada trade en R (positivo = coste).

    Mismo tamaño que el backtester: 1R = pérdida en SL con comisiones, escalado por
    el tope de apalancamiento. Funding pagado = tamaño * precio * suma de tasas de los
    cobros dentro de (entrada, cierre de la vela de salida]; los largos pagan las
    tasas positivas y los cortos las cobran.
    """
    out = np.zeros(len(trades))
    bar = pd.Timedelta(milliseconds=bar_ms)
    for i, tr in enumerate(trades.itertuples(index=False)):
        rates = funding.get(tr.symbol)
        if rates is None or rates.empty:
            continue
        window = rates[(rates.index > tr.entry_time) & (rates.index <= tr.exit_time + bar)]
        if window.empty:
            continue
        loss_per_unit = abs(tr.entry - tr.sl) + (tr.entry + tr.sl) * fee_per_side
        sign = 1.0 if tr.direction == "LONG" else -1.0
        out[i] = sign * window.sum() * tr.entry / loss_per_unit * tr.lev_scale
    return out


def _summary(name: str, r: np.ndarray, times: pd.Series) -> Dict:
    lo, hi = block_bootstrap_ci(r, times) if len(r) > 1 else (float("nan"), float("nan"))
    return {"escenario": name, "n": int(len(r)), "media_R": round(float(np.mean(r)), 4),
            "ic95_inf": round(lo, 4), "ic95_sup": round(hi, 4)}


def portfolio_rows(trades: pd.DataFrame, cfg: MomentumConfig, caps: List[int]) -> List[Dict]:
    base = trades.drop(columns=[c for c in ("equity_before", "equity_after") if c in trades])
    records = base.assign(score=0).to_dict("records")
    rows = []
    for k in caps:
        p = run_portfolio(records, cfg.copy_with(max_concurrent=k, max_per_symbol=1))
        m = compute_metrics(p, cfg)
        rows.append({"tope_posiciones": k, "n": m["n_trades"],
                     "media_R": round(m["expectancy_R"], 4),
                     "retorno_total": round(m["total_return"], 3), "cagr": round(m["cagr"], 3),
                     "max_drawdown": round(m["max_drawdown"], 3), "riesgo_por_trade": cfg.risk_per_trade})
    return rows


def delisted_universe(cfg: MomentumConfig) -> List[str]:
    out = []
    for s in exchange_info().get("symbols", []):
        if (s.get("contractType") == "PERPETUAL" and s.get("status") == "SETTLING"
                and s.get("quoteAsset") == "USDT"
                and not any(x in s["symbol"] for x in cfg.exclude_substrings)
                and s.get("deliveryDate", 0) - s.get("onboardDate", 0) >= MIN_HISTORY_DAYS * 86_400_000):
            out.append(s["symbol"])
    return sorted(out)


def main() -> int:
    res_path = OUT_DIR / "resultado.json"
    if not res_path.exists():
        print("No hay resultado de validación: primero python -m analizador.validation --ejecutar")
        return 1
    pairs = json.loads(res_path.read_text(encoding="utf-8"))["pares"]
    cfg = load_config().estrategias["momentum_4h"]
    trades = pd.read_csv(OUT_DIR / "trades.csv", parse_dates=["entry_time", "exit_time"])
    ROB_DIR.mkdir(exist_ok=True)
    rows: List[Dict] = [_summary("validación (referencia)", trades["R"].to_numpy(), trades["entry_time"])]

    # 1. Funding real
    print("Funding histórico...", flush=True)
    start = int(trades["entry_time"].min().value // 1_000_000)
    funding = {s: fetch_funding_history(s, start) for s in pairs}
    f_r = funding_r(trades, funding, cfg.fee_per_side(), _INTERVAL_MS[cfg.signal_tf])
    with_funding = trades["R"].to_numpy() - f_r
    rows.append(_summary("+ funding real", with_funding, trades["entry_time"]))

    # 2. Slippage x2 / x3 (re-simulación con los mismos pares y datos en caché)
    print("Slippage...", flush=True)
    data = load_data(pairs, HISTORY_MONTHS, cfg)
    slip = {}
    for mult in (2, 3):
        c = cfg.copy_with(slippage_per_side=cfg.slippage_per_side * mult)
        t = collect_trades(data, c)
        slip[mult] = t
        rows.append(_summary(f"slippage x{mult}", t["R"].to_numpy(), t["entry_time"]))
    # Escenario combinado: slippage x2 + funding
    t2 = slip[2]
    c2 = cfg.copy_with(slippage_per_side=cfg.slippage_per_side * 2)
    comb = t2["R"].to_numpy() - funding_r(t2, funding, c2.fee_per_side(), _INTERVAL_MS[cfg.signal_tf])
    rows.append(_summary("slippage x2 + funding", comb, t2["entry_time"]))

    # 3. Cartera con tope de posiciones (sobre el escenario combinado)
    t2c = t2.assign(R=comb)
    port = portfolio_rows(t2c, cfg, [2, 5, 10])

    # 4. Supervivencia: pares retirados
    print("Pares retirados...", flush=True)
    dead = delisted_universe(cfg)
    dead_data = {s: d for s, d in load_data(dead, HISTORY_MONTHS, cfg).items()
                 if len(d[cfg.signal_tf]) >= MIN_HISTORY_DAYS * 6}   # >= 1 año de velas 4h
    dt = collect_trades(dead_data, cfg)
    rows.append(_summary(f"pares retirados ({len(dead_data)})", dt["R"].to_numpy(), dt["entry_time"]))
    dead_eval = evaluate(dt)

    table = pd.DataFrame(rows)
    table.to_csv(ROB_DIR / "escenarios.csv", index=False)
    pd.DataFrame(port).to_csv(ROB_DIR / "cartera.csv", index=False)
    dt.to_csv(ROB_DIR / "trades_retirados.csv", index=False)
    (ROB_DIR / "resumen.json").write_text(json.dumps(
        {"escenarios": rows, "cartera": port, "retirados": {
            "pares": sorted(dead_data), "fraccion_pares_positivos": dead_eval.get("pares", {}).get("fraccion_positivos"),
            "mitades": dead_eval.get("mitades")},
         "funding_medio_R": float(np.mean(f_r))}, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    pd.set_option("display.width", 200)
    print("\nEscenarios (media de R neto por trade, IC95 por bloques semanales):")
    print(table.to_string(index=False))
    print(f"\nFunding medio por trade: {np.mean(f_r):+.4f} R")
    print("\nCartera (slippage x2 + funding, 1 % de riesgo por trade):")
    print(pd.DataFrame(port).to_string(index=False))
    if dead_eval.get("n_trades"):
        print(f"\nRetirados: {dead_eval['pares']['positivos']}/{dead_eval['pares']['n']} pares positivos · "
              f"mitades {dead_eval['mitades']['media_1']:+.4f} / {dead_eval['mitades']['media_2']:+.4f}")
    print(f"\nGuardado en {ROB_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
