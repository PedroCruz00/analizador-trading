"""Motor de backtesting event-driven, sin look-ahead.

Flujo:
  1. Por símbolo (un proceso por símbolo) la estrategia de la config prepara sus
     indicadores y genera las señales de todas las variantes pedidas (la SMC
     comparte el cálculo de SMC entre variantes: grid search barato).
  2. Cada señal se simula entrando en el OPEN de t+1, vela a vela.
  3. Una capa de portafolio aplica la concurrencia (máx. N abiertas, 1 por símbolo)
     sobre TODAS las señales y compone el equity.
  4. Métricas, desgloses y salidas (CSV + curva de equity).

R = resultado del trade en unidades de riesgo. El tamaño se calcula como la capa
de riesgo en vivo: la pérdida en el SL, comisiones y slippage incluidos, es
exactamente 1R; si eso supera el apalancamiento máximo, el tamaño (y el R) se
reduce. El portafolio compone con equity *= (1 + R * risk_per_trade).
"""
from __future__ import annotations

import argparse
import itertools
import math
import os
from concurrent.futures import ProcessPoolExecutor
from typing import Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from .config import BaseStrategyConfig as Config, load_config
from .data.binance import _INTERVAL_MS, drop_untradable, fetch_klines
from .strategies import strategy_for


# --------------------------------------------------------------------------- #
# Simulación de un trade
# --------------------------------------------------------------------------- #
def simulate_trade(high, low, close, entry_idx: int, direction: str,
                   entry: float, sl: float, tp1: float, tp2: float,
                   cfg: Config) -> Dict:
    """Simula la salida. Devuelve dict con R neto, exit_idx y motivo."""
    n = len(close)
    long = direction == "LONG"
    stop_dist = (entry - sl) if long else (sl - entry)
    if stop_dist <= 0:
        return {"valid": False}
    fee = cfg.fee_per_side()
    # Como la capa de riesgo en vivo: pérdida en SL con comisiones = 1R
    size = 1.0 / (stop_dist + (entry + sl) * fee)
    # Apalancamiento implícito (nocional / equity); si excede el máximo, se reduce el tamaño
    leverage = cfg.risk_per_trade * size * entry
    lev_scale = min(1.0, cfg.max_leverage / leverage) if leverage > 0 else 1.0
    entry_fee = size * entry * fee
    horizon_end = min(entry_idx + cfg.timeout_bars - 1, n - 1)
    minutes_per_bar = _INTERVAL_MS[cfg.signal_tf] / 60_000

    def funding_cost(exit_i, px, sz):
        if not cfg.apply_funding:
            return 0.0
        held_min = (exit_i - entry_idx) * minutes_per_bar
        return sz * px * cfg.funding_rate_8h * (held_min / 480.0)

    def pnl(exit_px, sz):
        return sz * (exit_px - entry) if long else sz * (entry - exit_px)

    def done(r, exit_i, reason):
        return {"valid": True, "R": float(r * lev_scale), "exit_idx": exit_i,
                "exit_reason": reason, "bars_held": exit_i - entry_idx + 1,
                "lev_scale": lev_scale}

    # -------------------- Modo TP1 (todo a un objetivo) -------------------- #
    if cfg.exit_mode == "tp1":
        for j in range(entry_idx, horizon_end + 1):
            hi, lo = high[j], low[j]
            hit_sl = lo <= sl if long else hi >= sl
            hit_tp = hi >= tp1 if long else lo <= tp1
            if hit_sl or hit_tp:
                px, reason = (sl, "sl_first" if hit_tp else "sl") if hit_sl else (tp1, "tp1")
                r = pnl(px, size) - entry_fee - size * px * fee - funding_cost(j, px, size)
                return done(r, j, reason)
        px = close[horizon_end]
        r = pnl(px, size) - entry_fee - size * px * fee - funding_cost(horizon_end, px, size)
        return done(r, horizon_end, "timeout")

    # ----------- Modo scaled (50% TP1 + BE + resto TP2) -------------------- #
    half = size / 2.0
    r_total = -entry_fee
    tp1_done = False
    be = entry  # breakeven para la segunda mitad
    for j in range(entry_idx, horizon_end + 1):
        hi, lo = high[j], low[j]
        if not tp1_done:
            hit_sl = lo <= sl if long else hi >= sl
            hit_tp1 = hi >= tp1 if long else lo <= tp1
            if hit_sl:                         # SL primero si ambos: sale todo en SL
                r_total += pnl(sl, size) - size * sl * fee - funding_cost(j, sl, size)
                return done(r_total, j, "sl_first" if hit_tp1 else "sl")
            if hit_tp1:                        # media fuera en TP1, SL -> BE
                r_total += pnl(tp1, half) - half * tp1 * fee - funding_cost(j, tp1, half)
                tp1_done = True
                continue
        else:
            hit_tp2 = hi >= tp2 if long else lo <= tp2
            hit_be = lo <= be if long else hi >= be
            if hit_be:                         # conservador: BE primero si ambos
                r_total += pnl(be, half) - half * be * fee - funding_cost(j, be, half)
                return done(r_total, j, "be_after_tp1")
            if hit_tp2:
                r_total += pnl(tp2, half) - half * tp2 * fee - funding_cost(j, tp2, half)
                return done(r_total, j, "tp2")
    px = close[horizon_end]
    sz = half if tp1_done else size
    r_total += pnl(px, sz) - sz * px * fee - funding_cost(horizon_end, px, sz)
    return done(r_total, horizon_end, "timeout")


# --------------------------------------------------------------------------- #
# Señales por símbolo: las genera la estrategia de la config
# --------------------------------------------------------------------------- #
def prepare(df_signal_raw: pd.DataFrame, df_trend_raw: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    """Indicadores + tendencia alineados, según la estrategia a la que pertenece `cfg`."""
    return strategy_for(cfg).prepare(df_signal_raw, df_trend_raw, cfg)


def signals_for_variants(prepared: pd.DataFrame, cfgs: Sequence[Config]) -> List[Dict[int, Dict]]:
    """Para cada variante, {t: señal}. Todas las variantes deben ser de la misma estrategia."""
    names = {c.strategy_name for c in cfgs}
    if len(names) != 1:
        raise ValueError(f"Las variantes mezclan estrategias: {sorted(names)}")
    return strategy_for(cfgs[0]).signals_for_variants(prepared, cfgs)


def trades_from_signals(symbol: str, df15: pd.DataFrame, signals: Dict[int, Dict],
                        cfg: Config) -> List[Dict]:
    """Simula TODAS las señales (la concurrencia la decide el portafolio)."""
    high = df15["high"].to_numpy()
    low = df15["low"].to_numpy()
    close = df15["close"].to_numpy()
    open_ = df15["open"].to_numpy()
    idx = df15.index
    trades: List[Dict] = []
    for t in sorted(signals):
        sig = signals[t]
        entry_idx = t + 1
        entry = float(open_[entry_idx])
        ref = sig["price"]
        # Mantener distancias y re-anclar al precio de entrada real (open de t+1)
        sl = entry + (sig["sl"] - ref)
        tp1 = entry + (sig["tp1"] - ref)
        tp2 = entry + (sig["tp2"] - ref)
        risk = abs(entry - sl)
        rr = abs(tp1 - entry) / risk if risk > 0 else 0.0
        if cfg.recheck_rr_on_entry and rr < cfg.min_rr:
            continue
        res = simulate_trade(high, low, close, entry_idx, sig["direction"],
                             entry, sl, tp1, tp2, cfg)
        if not res.get("valid"):
            continue
        trades.append({
            "symbol": symbol, "direction": sig["direction"],
            "signal_time": idx[t], "entry_time": idx[entry_idx],
            "exit_time": idx[res["exit_idx"]],
            "entry": entry, "sl": sl, "tp1": tp1, "tp2": tp2,
            "rr": rr, "score": sig["score"],
            "stop_pct": risk / entry * 100, "cost_r": sig.get("cost_r", float("nan")),
            "lev_scale": res["lev_scale"],
            "R": res["R"], "exit_reason": res["exit_reason"],
            "bars_held": res["bars_held"], "structure": sig.get("structure"),
        })
    return trades


def open_trade_signal(strategy, prepared: pd.DataFrame, t: int, cfg: Config,
                      lookback_x_timeout: int) -> Optional[int]:
    """Vela de señal de la operación (máx. 1 por par) que seguiría abierta al entrar con la
    señal de la vela t; None si el par está libre.

    En vivo, cada vela con condición de entrada vuelve a dar señal. Misma regla que
    run_portfolio, con solo velas <= t (causal): el par está ocupado si la operación anterior
    no ha tocado SL ni objetivo ni agotado su tiempo al cierre de t. Se empieza con el par libre `lookback_x_timeout x
    timeout_bars` velas atrás: cadenas de operaciones más largas son muy raras.
    """
    high = prepared["high"].to_numpy()[: t + 1]
    low = prepared["low"].to_numpy()[: t + 1]
    close = prepared["close"].to_numpy()[: t + 1]
    open_ = prepared["open"].to_numpy()
    busy_until, origin = -1.0, None
    for i in range(max(cfg.signal_window - 1, t - lookback_x_timeout * cfg.timeout_bars), t):
        if busy_until >= i + 1:          # misma regla que run_portfolio
            continue
        sig = strategy.evaluate_at(prepared, i, cfg, stop_early=True).signal
        if sig is None:
            continue
        entry = float(open_[i + 1])
        ref = sig["price"]
        sl, tp1, tp2 = (entry + (sig[k] - ref) for k in ("sl", "tp1", "tp2"))
        risk = abs(entry - sl)
        if cfg.recheck_rr_on_entry and (abs(tp1 - entry) / risk if risk > 0 else 0.0) < cfg.min_rr:
            continue
        res = simulate_trade(high, low, close, i + 1, sig["direction"], entry, sl, tp1, tp2, cfg)
        if not res.get("valid"):
            continue
        # Sin velas suficientes para llegar a su salida: sigue abierta en t
        unfinished = res["exit_reason"] == "timeout" and i + cfg.timeout_bars > t
        busy_until, origin = (math.inf if unfinished else res["exit_idx"]), i
    return origin if busy_until >= t + 1 else None


def _symbol_job(args) -> List[List[Dict]]:
    """Trabajo de un proceso: un símbolo, todas las variantes."""
    symbol, sig_raw, trend_raw, cfgs = args
    if sig_raw.empty or trend_raw.empty:
        return [[] for _ in cfgs]
    prepared = prepare(sig_raw, trend_raw, cfgs[0])
    sigs = signals_for_variants(prepared, cfgs)
    return [trades_from_signals(symbol, prepared, s, c) for s, c in zip(sigs, cfgs)]


# --------------------------------------------------------------------------- #
# Capa de portafolio (concurrencia) + equity
# --------------------------------------------------------------------------- #
def run_portfolio(all_trades: List[Dict], cfg: Config) -> pd.DataFrame:
    trades = sorted(all_trades, key=lambda x: (x["entry_time"], -(x["score"] or 0)))
    active: List[Dict] = []
    accepted: List[Dict] = []
    for tr in trades:
        # Ocupa el par/hueco hasta que la vela de salida haya CERRADO antes de entrar.
        # exit_time es la apertura de la vela de salida: si coincide con la de entrada, la
        # anterior cierra durante esa vela, cosa que al entrar no se sabe (antes se liberaba:
        # miraba el futuro; corregido 2026-10-25).
        active = [a for a in active if a["exit_time"] >= tr["entry_time"]]
        if sum(a["symbol"] == tr["symbol"] for a in active) >= cfg.max_per_symbol:
            continue
        if len(active) >= cfg.max_concurrent:
            continue
        accepted.append(tr)
        active.append(tr)

    accepted = [dict(tr) for tr in accepted]
    accepted.sort(key=lambda x: x["exit_time"])
    equity = cfg.initial_equity
    for tr in accepted:
        tr["equity_before"] = equity
        equity *= (1.0 + tr["R"] * cfg.risk_per_trade)
        tr["equity_after"] = equity
    return pd.DataFrame(accepted)


# --------------------------------------------------------------------------- #
# Métricas
# --------------------------------------------------------------------------- #
def compute_metrics(trades: pd.DataFrame, cfg: Config) -> Dict:
    if trades.empty:
        return {"n_trades": 0}
    R = trades["R"].to_numpy()
    wins = R[R > 0]
    losses = R[R <= 0]
    gross_win = wins.sum()
    gross_loss = abs(losses.sum())
    eq = trades["equity_after"].to_numpy()
    eq0 = trades["equity_before"].iloc[0]

    # Drawdown sobre la curva de equity (por trade)
    curve = np.concatenate([[eq0], eq])
    peak = np.maximum.accumulate(curve)
    max_dd = ((curve - peak) / peak).min()

    # Duración total y CAGR
    span_days = (trades["exit_time"].max() - trades["entry_time"].min()).total_seconds() / 86400
    years = max(span_days / 365.25, 1e-9)
    total_return = eq[-1] / eq0 - 1.0
    cagr = (eq[-1] / eq0) ** (1 / years) - 1.0 if eq[-1] > 0 else -1.0

    # Sharpe / Sortino sobre retornos por trade, anualizados por frecuencia
    ret = R * cfg.risk_per_trade
    trades_per_year = len(trades) / years
    mean = ret.mean()
    std = ret.std(ddof=1) if len(ret) > 1 else 0.0
    downside = ret[ret < 0].std(ddof=1) if (ret < 0).sum() > 1 else 0.0
    sharpe = (mean / std * math.sqrt(trades_per_year)) if std > 0 else 0.0
    sortino = (mean / downside * math.sqrt(trades_per_year)) if downside > 0 else 0.0

    return {
        "n_trades": int(len(trades)),
        "win_rate": float(len(wins) / len(trades)),
        "profit_factor": float(gross_win / gross_loss) if gross_loss > 0 else float("inf"),
        "expectancy_R": float(R.mean()),
        "total_return": float(total_return),
        "cagr": float(cagr),
        "max_drawdown": float(max_dd),
        "sharpe": float(sharpe),
        "sortino": float(sortino),
        "avg_bars_held": float(trades["bars_held"].mean()),
        "median_stop_pct": float(trades["stop_pct"].median()),
        "median_cost_R": float(trades["cost_r"].median()),
        "final_equity": float(eq[-1]),
    }


def _bucket(score: Optional[int]) -> str:
    if score is None or pd.isna(score):
        return "sin score"
    if score <= 6:
        return "5-6"
    if score <= 8:
        return "7-8"
    return "9-10"


def breakdowns(trades: pd.DataFrame, cfg: Config) -> Dict[str, pd.DataFrame]:
    if trades.empty:
        return {}
    t = trades.copy()
    t["month"] = t["entry_time"].dt.strftime("%Y-%m")
    t["score_bucket"] = t["score"].map(_bucket)

    def agg(group_col):
        rows = []
        for key, g in t.groupby(group_col):
            R = g["R"]
            rows.append({
                group_col: key, "n": len(g),
                "win_rate": round((R > 0).mean(), 3),
                "expectancy_R": round(R.mean(), 3),
                "total_R": round(R.sum(), 1),
            })
        return pd.DataFrame(rows)

    return {
        "by_direction": agg("direction"),
        "by_symbol": agg("symbol"),
        "by_score": agg("score_bucket"),
        "by_exit": agg("exit_reason"),
        "by_month": agg("month"),
    }


# --------------------------------------------------------------------------- #
# Pipeline completo
# --------------------------------------------------------------------------- #
def run_variants(data: Dict[str, Dict[str, pd.DataFrame]], cfgs: Sequence[Config],
                 workers: Optional[int] = None) -> List[Dict]:
    """data = {symbol: {signal_tf: df, trend_tf: df}}. Un resultado por variante."""
    cfgs = list(cfgs)
    base = cfgs[0]
    jobs = [(sym, d[base.signal_tf], d[base.trend_tf], cfgs) for sym, d in data.items()]
    workers = workers or min(len(jobs), os.cpu_count() or 1)
    if workers > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            per_symbol = list(pool.map(_symbol_job, jobs))
    else:
        per_symbol = [_symbol_job(j) for j in jobs]

    results = []
    for k, cfg in enumerate(cfgs):
        all_trades = [tr for sym_res in per_symbol for tr in sym_res[k]]
        portfolio = run_portfolio(all_trades, cfg)
        results.append({
            "cfg": cfg,
            "trades": portfolio,
            "metrics": compute_metrics(portfolio, cfg),
            "breakdowns": breakdowns(portfolio, cfg),
            "n_candidates": len(all_trades),
        })
    return results


def run_backtest(data: Dict[str, Dict[str, pd.DataFrame]], cfg: Config,
                 workers: Optional[int] = None) -> Dict:
    return run_variants(data, [cfg], workers)[0]


def split_time(data: Dict[str, Dict[str, pd.DataFrame]], cfg: Config) -> pd.Timestamp:
    """Fecha de corte in-sample / out-of-sample, la misma para todas las variantes."""
    starts = [d[cfg.signal_tf].index[0] for d in data.values() if not d[cfg.signal_tf].empty]
    ends = [d[cfg.signal_tf].index[-1] for d in data.values() if not d[cfg.signal_tf].empty]
    start, end = min(starts), max(ends)
    return start + (end - start) * (1 - cfg.oos_fraction)


def split_metrics(trades: pd.DataFrame, cut: pd.Timestamp, cfg: Config):
    """Métricas IS / OOS recomponiendo el equity de cada tramo por separado."""
    if trades.empty:
        return {"n_trades": 0}, {"n_trades": 0}
    raw = trades.drop(columns=["equity_before", "equity_after"]).to_dict("records")
    is_tr = run_portfolio([t for t in raw if t["entry_time"] < cut], cfg)
    oos_tr = run_portfolio([t for t in raw if t["entry_time"] >= cut], cfg)
    return compute_metrics(is_tr, cfg), compute_metrics(oos_tr, cfg)


def grid_search(data, base_cfg: Config, grid: Dict[str, list],
                workers: Optional[int] = None, min_trades: int = 30) -> pd.DataFrame:
    """Evalúa todas las combinaciones de una pasada (SMC compartido).

    Se ordena por expectancy IN-SAMPLE (lo único que se habría podido ver al
    elegir); el OOS es la prueba honesta. Combinaciones con menos de `min_trades`
    trades in-sample se marcan como poco fiables.
    """
    keys = list(grid.keys())
    combos = list(itertools.product(*[grid[k] for k in keys]))
    cfgs = [base_cfg.copy_with(**dict(zip(keys, combo))).validate() for combo in combos]
    cut = split_time(data, base_cfg)
    rows = []
    for combo, res in zip(combos, run_variants(data, cfgs, workers)):
        m_is, m_oos = split_metrics(res["trades"], cut, res["cfg"])
        row = dict(zip(keys, combo))
        for tag, m in (("is", m_is), ("oos", m_oos)):
            row.update({
                f"{tag}_n": m.get("n_trades", 0),
                f"{tag}_exp_R": round(m.get("expectancy_R", float("nan")), 3),
                f"{tag}_pf": round(m.get("profit_factor", float("nan")), 2),
                f"{tag}_win": round(m.get("win_rate", float("nan")), 3),
                f"{tag}_dd": round(m.get("max_drawdown", float("nan")), 3),
            })
        row["fiable"] = row["is_n"] >= min_trades
        rows.append(row)
    out = pd.DataFrame(rows)
    return out.sort_values(["fiable", "is_exp_R"], ascending=[False, False]).reset_index(drop=True)


# --------------------------------------------------------------------------- #
# Salidas
# --------------------------------------------------------------------------- #
def save_outputs(res: Dict, cfg: Config, out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    trades = res["trades"]
    trades.to_csv(os.path.join(out_dir, "trades.csv"), index=False)

    if not trades.empty:
        eq = trades.sort_values("exit_time")[["exit_time", "equity_after"]]
        eq.to_csv(os.path.join(out_dir, "equity_curve.csv"), index=False)
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            plt.figure(figsize=(10, 4))
            plt.plot(eq["exit_time"], eq["equity_after"])
            plt.title("Curva de equity")
            plt.xlabel("Tiempo"); plt.ylabel("Equity")
            plt.tight_layout()
            plt.savefig(os.path.join(out_dir, "equity_curve.png"), dpi=120)
            plt.close()
        except Exception as e:
            print(f"(no se pudo graficar: {e})")

    _print_summary(res, cfg)


def _print_summary(res: Dict, cfg: Config) -> None:
    m = res["metrics"]
    print("\n" + "=" * 60)
    print("RESUMEN DEL BACKTEST")
    print("=" * 60)
    print(f"Señales simuladas    : {res['n_candidates']}")
    if m.get("n_trades", 0) == 0:
        print("Sin trades ejecutados.")
        return
    print(f"Trades ejecutados    : {m['n_trades']}")
    print(f"Win rate             : {m['win_rate']:.1%}")
    print(f"Profit factor        : {m['profit_factor']:.2f}")
    print(f"Expectancy (R)       : {m['expectancy_R']:.3f}")
    print(f"Retorno total        : {m['total_return']:.1%}")
    print(f"CAGR                 : {m['cagr']:.1%}")
    print(f"Max drawdown         : {m['max_drawdown']:.1%}")
    print(f"Sharpe / Sortino     : {m['sharpe']:.2f} / {m['sortino']:.2f}")
    print(f"Duración media (velas): {m['avg_bars_held']:.1f}")
    print(f"Stop mediano         : {m['median_stop_pct']:.3f}%  (costes {m['median_cost_R']:.2f}R)")
    print(f"Equity final         : {m['final_equity']:.2f}")
    for name, df in res.get("breakdowns", {}).items():
        print(f"\n-- {name} --")
        print(df.to_string(index=False))


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
# Rejilla de --grid por estrategia. La de momentum_4h es la opcional de PREREGISTRATION.md
# (9 combinaciones: si se usa, aplica la corrección por pruebas múltiples del pre-registro).
DEFAULT_GRIDS = {
    "momentum_4h": {
        "rsi_threshold": [65.0, 70.0, 75.0],
        "k_atr": [1.0, 1.5, 2.0],
    },
}


def load_data(pairs: List[str], months: float, cfg: Config) -> Dict[str, Dict[str, pd.DataFrame]]:
    data = {}
    for sym in pairs:
        print(f"Descargando {sym} ...")
        # Solo velas operables (sin volumen cero ni velas posteriores a un deslistado)
        data[sym] = {
            cfg.signal_tf: drop_untradable(fetch_klines(sym, cfg.signal_tf, months=months), sym),
            cfg.trend_tf: drop_untradable(fetch_klines(sym, cfg.trend_tf, months=months + 1), sym),
        }
    return data


def main():
    ap = argparse.ArgumentParser(description="Backtest de la estrategia activa (o --strategy)")
    ap.add_argument("--months", type=float, default=6.0)
    ap.add_argument("--config", default=None, help="ruta del YAML (por defecto config.yaml)")
    ap.add_argument("--strategy", default=None, help="sobrescribe estrategia_activa del YAML")
    ap.add_argument("--pairs", nargs="*", default=None,
                    help="por defecto, los 3 primeros priority_pairs")
    ap.add_argument("--exit-mode", choices=["tp1", "scaled"], default=None,
                    help="sobrescribe exit_mode del YAML")
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--out", default="bt_out")
    ap.add_argument("--grid", action="store_true", help="correr grid search")
    args = ap.parse_args()

    app = load_config(args.config)
    if args.strategy:
        app = app.with_strategy(args.strategy)
    cfg = app.strategy
    print(f"Estrategia: {cfg.strategy_name} ({cfg.signal_tf} / tendencia {cfg.trend_tf})")
    if args.exit_mode:
        cfg = cfg.copy_with(exit_mode=args.exit_mode)
    pairs = args.pairs or cfg.priority_pairs[:3]
    data = load_data(pairs, args.months, cfg)

    if args.grid:
        table = grid_search(data, cfg, DEFAULT_GRIDS[cfg.strategy_name], args.workers)
        os.makedirs(args.out, exist_ok=True)
        table.to_csv(os.path.join(args.out, "grid_search.csv"), index=False)
        print(table.head(15).to_string(index=False))
    else:
        res = run_backtest(data, cfg, args.workers)
        save_outputs(res, cfg, args.out)


if __name__ == "__main__":
    main()
