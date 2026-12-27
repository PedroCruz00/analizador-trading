"""Medición pre-registrada de Jev (PREREG_JEV.md): ¿su probabilidad mejora las señales?

  python -m analizador.jev_eval --ensayo     # arma la muestra y estima llamadas/tokens; NO llama a Jev
  python -m analizador.jev_eval --piloto 100 # ~100 llamadas en pares de DESCUBRIMIENTO (fuera de la
                                             # muestra): coste real, latencia y si p varía. Sin aciertos.
  python -m analizador.jev_eval --ejecutar   # exige PREREG_JEV.md sellado; llama a Jev (gasta) y emite
                                             # el veredicto APORTA / NO APORTA. Una sola pasada.

Casos: señales históricas de momentum_4h ya simuladas (resultado R neto conocido), mitad de
pares supervivientes (validation_out) y mitad de pares retirados (robustness_out). Para cada
una se reconstruyen las categorías tal como se habrían visto en ese momento (sin símbolo ni
fecha: Jev no puede "recordar" el precio). Las respuestas se guardan por situación distinta,
así que un corte no obliga a pagar dos veces.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, List

import numpy as np
import pandas as pd

from . import paths, prereg
from .backtest import load_data
from .config import AppConfig, load_config
from .data.binance import fetch_funding_history
from .muse import estimate_tokens
from .strategies import get_strategy
from .strategy_base import SIN_DATOS, categorize
from .validation import HISTORY_MONTHS, N_BOOT, OUT_DIR as VALIDATION_DIR

# --------------------------------------------------------------------------- #
# Diseño (debe coincidir con PREREG_JEV.md)
# --------------------------------------------------------------------------- #
PREREG_FILE = "PREREG_JEV.md"
N_PER_POOL = 2_500
SEED = 20261024
POOLS = {"supervivientes": VALIDATION_DIR / "trades.csv",
         "retirados": paths.ROOT / "robustness_out" / "trades_retirados.csv"}
MIN_DELTA_R = 0.05        # tercio alto - tercio bajo (por probabilidad de Jev), en R neto
CI_LEVEL = 0.95
WORKERS = 4
OUT_DIR = paths.ROOT / "jev_eval_out"
STORE = OUT_DIR / "respuestas.jsonl"
PILOT_STORE = OUT_DIR / "piloto.jsonl"


def _key(categories: Dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(categories, sort_keys=True).encode()).hexdigest()[:20]


# --------------------------------------------------------------------------- #
# Muestra y categorías
# --------------------------------------------------------------------------- #
def sample_cases() -> pd.DataFrame:
    parts = []
    for pool, path in POOLS.items():
        if not path.exists():
            raise FileNotFoundError(f"Falta {path}: corre antes la validación y la robustez")
        t = pd.read_csv(path, parse_dates=["signal_time", "entry_time"])
        t = t.sample(n=min(N_PER_POOL, len(t)), random_state=SEED)
        parts.append(t.assign(pool=pool)[["pool", "symbol", "direction", "signal_time",
                                          "entry_time", "R"]])
    return pd.concat(parts, ignore_index=True)


def attach_categories(cases: pd.DataFrame, app: AppConfig) -> pd.DataFrame:
    """Categorías de cada caso en su vela de señal (estrategia + funding histórico).

    Se descartan (y se cuentan) los casos cuya vela ya no existe o cuya señal no coincide
    con la del trade (efecto de borde del RSI justo en el umbral).
    """
    cfg = app.estrategias["momentum_4h"]
    mom = get_strategy("momentum_4h")
    rows, dropped = [], 0
    for sym, group in cases.groupby("symbol"):
        data = load_data([sym], HISTORY_MONTHS, cfg)[sym][cfg.signal_tf]
        prep = mom.prepare(data, data, cfg)
        pos = {ts: i for i, ts in enumerate(prep.index)}
        start_ms = int(group["signal_time"].min().value // 1_000_000) - 86_400_000
        funding = fetch_funding_history(sym, start_ms)
        for case in group.itertuples(index=False):
            i = pos.get(case.signal_time)
            if i is None:
                dropped += 1
                continue
            ev = mom.evaluate_at(prep, i, cfg)
            cats = mom.categories(ev, app.features)
            expected = "compra" if case.direction == "LONG" else "venta"
            if cats["senal_estrategia"] != expected:
                dropped += 1
                continue
            # Microestructura como la vería la tarjeta: sin histórico de libro; funding sí
            past = funding[funding.index <= case.signal_time]
            cats["spread"] = cats["presion_libro"] = SIN_DATOS
            cats["funding"] = (categorize(float(past.iloc[-1]) * 100, app.features.funding_pct)
                               if len(past) else SIN_DATOS)
            rows.append({**case._asdict(), "categories": cats, "key": _key(cats)})
    out = pd.DataFrame(rows)
    out.attrs["descartados"] = dropped
    return out


# --------------------------------------------------------------------------- #
# Llamadas a Jev (deduplicadas y reanudables)
# --------------------------------------------------------------------------- #
def load_store(path: Path = STORE) -> Dict[str, Dict]:
    if not path.exists():
        return {}
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            out[rec["key"]] = rec
    return out


def query_jev(cases: pd.DataFrame, decide: Callable, context_fn: Callable,
              store_path: Path = STORE, workers: int = WORKERS) -> Dict[str, Dict]:
    """Una llamada por situación distinta que aún no esté guardada."""
    store = load_store(store_path)
    todo = {}
    for case in cases.itertuples(index=False):
        if case.key not in store:
            todo[case.key] = case.categories
    store_path.parent.mkdir(parents=True, exist_ok=True)

    def one(item):
        key, cats = item
        d = decide(cats, context_fn(cats))
        return {"key": key, "probs": d.probs, "extras": d.extras, "model": d.model_version,
                "usage": d.usage}

    with ThreadPoolExecutor(max_workers=workers) as pool, \
            store_path.open("a", encoding="utf-8") as f:
        for i, rec in enumerate(pool.map(one, todo.items()), 1):
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            store[rec["key"]] = rec
            if i % 100 == 0:
                print(f"  {i}/{len(todo)} llamadas", flush=True)
    return store


# --------------------------------------------------------------------------- #
# Estadística
# --------------------------------------------------------------------------- #
def _terciles(score: np.ndarray, seed: int = SEED) -> np.ndarray:
    """0 = tercio bajo, 1 = medio, 2 = alto. Empates resueltos al azar con semilla fija."""
    rng = np.random.default_rng(seed)
    order = np.lexsort((rng.random(len(score)), score))
    t = np.empty(len(score), dtype=int)
    t[order] = np.minimum(np.arange(len(score)) * 3 // len(score), 2)
    return t


def delta_ci(r: np.ndarray, tercile: np.ndarray, times: pd.Series,
             level: float = CI_LEVEL, n_boot: int = N_BOOT, seed: int = SEED):
    """Media R(tercio alto) - media R(tercio bajo), con IC por bloques semanales."""
    weeks = pd.to_datetime(times).dt.tz_localize(None).dt.to_period("W").astype(str).to_numpy()
    ids, inv = np.unique(weeks, return_inverse=True)
    def agg(mask):
        s = np.bincount(inv, weights=np.where(mask, r, 0.0), minlength=len(ids))
        c = np.bincount(inv, weights=mask.astype(float), minlength=len(ids))
        return s, c
    st, ct = agg(tercile == 2)
    sb, cb = agg(tercile == 0)
    point = st.sum() / ct.sum() - sb.sum() / cb.sum()
    idx = np.random.default_rng(seed).integers(0, len(ids), size=(n_boot, len(ids)))
    with np.errstate(invalid="ignore", divide="ignore"):
        boots = st[idx].sum(1) / ct[idx].sum(1) - sb[idx].sum(1) / cb[idx].sum(1)
    boots = boots[np.isfinite(boots)]
    a = 1 - level
    return float(point), float(np.quantile(boots, a / 2)), float(np.quantile(boots, 1 - a / 2))


def _auc(score: np.ndarray, win: np.ndarray) -> float:
    ranks = pd.Series(score).rank().to_numpy()
    n1, n0 = win.sum(), (~win).sum()
    return float((ranks[win].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)) if n1 and n0 else float("nan")


def evaluate(df: pd.DataFrame) -> Dict:
    """df: columnas R, entry_time, pool, p_side y extras_* (opcionales)."""
    r, p = df["R"].to_numpy(), df["p_side"].to_numpy()
    t = _terciles(p)
    delta, lo, hi = delta_ci(r, t, df["entry_time"])
    by_pool = {}
    for pool, g in df.groupby("pool"):
        tg = _terciles(g["p_side"].to_numpy())
        rg = g["R"].to_numpy()
        by_pool[pool] = round(float(rg[tg == 2].mean() - rg[tg == 0].mean()), 4)
    win = r > 0
    deciles = pd.qcut(pd.Series(p).rank(method="first"), 10, labels=False)
    calib = (pd.DataFrame({"d": deciles, "p": p, "win": win})
             .groupby("d").agg(p_media=("p", "mean"), acierto=("win", "mean"), n=("p", "size"))
             .round(3).to_dict("records"))
    extras = {}
    for col in [c for c in df.columns if c.startswith("extra_")]:
        v = df[col].to_numpy(dtype=float)
        ok = np.isfinite(v)
        if ok.sum() > 30:
            te = _terciles(v[ok])
            extras[col[6:]] = round(float(r[ok][te == 2].mean() - r[ok][te == 0].mean()), 4)
    checks = {
        f"delta >= {MIN_DELTA_R}": delta >= MIN_DELTA_R,
        "IC95 inferior > 0": lo > 0,
        "positivo en supervivientes y en retirados": len(by_pool) == 2 and all(v > 0 for v in by_pool.values()),
    }
    return {
        "veredicto": "APORTA" if all(checks.values()) else "NO APORTA",
        "criterios": checks, "n": int(len(df)),
        "media_R": float(r.mean()),
        "tercio_alto_R": float(r[t == 2].mean()), "tercio_bajo_R": float(r[t == 0].mean()),
        "delta": delta, "ic95": [lo, hi], "delta_por_pool": by_pool,
        "auc_acierto": _auc(p, win),
        "brier_jev": float(np.mean((p - win) ** 2)), "brier_tasa_base": float(np.mean((win.mean() - win) ** 2)),
        "valores_distintos_de_p": int(len(np.unique(np.round(p, 6)))),
        "calibracion_deciles": calib, "preguntas_pequenas_delta": extras,
    }


def merge(cases: pd.DataFrame, store: Dict[str, Dict]) -> pd.DataFrame:
    side = cases["direction"].map({"LONG": "compra", "SHORT": "venta"})
    rec = cases["key"].map(store)
    out = cases.assign(p_side=[r["probs"][s] for r, s in zip(rec, side)])
    for k in ("continuacion", "agotamiento", "condiciones_normales"):
        out[f"extra_{k}"] = [r.get("extras", {}).get(k, np.nan) for r in rec]
    return out


# --------------------------------------------------------------------------- #
# Piloto: pares de descubrimiento (no forman parte de la muestra de medición)
# --------------------------------------------------------------------------- #
def pilot_cases(app: AppConfig) -> pd.DataFrame:
    from .validation import collect_trades
    cfg = app.estrategias["momentum_4h"]
    data = load_data(list(cfg.priority_pairs), HISTORY_MONTHS, cfg)
    t = collect_trades(data, cfg)
    return t.assign(pool="descubrimiento")[["pool", "symbol", "direction", "signal_time",
                                            "entry_time", "R"]]


def run_pilot(n: int, app: AppConfig, decide: Callable, context_fn: Callable) -> Dict:
    import time
    cases = attach_categories(pilot_cases(app), app)
    unique = cases.drop_duplicates("key").sample(n=min(n, cases["key"].nunique()), random_state=SEED)
    t0 = time.perf_counter()
    store = query_jev(unique, decide, context_fn, PILOT_STORE)
    elapsed = time.perf_counter() - t0
    recs = [store[k] for k in unique["key"]]
    side = unique["direction"].map({"LONG": "compra", "SHORT": "venta"}).to_numpy()
    p = np.array([r["probs"][s] for r, s in zip(recs, side)])
    esperar = np.array([r["probs"]["esperar"] for r in recs])
    usage = [r.get("usage", {}) for r in recs]
    extras = {k: [r.get("extras", {}).get(k) for r in recs] for k in
              ("continuacion", "agotamiento", "condiciones_normales")}
    return {
        "llamadas": len(recs), "segundos": round(elapsed, 1),
        "tokens_entrada": sum(u.get("input_tokens", 0) for u in usage),
        "tokens_salida": sum(u.get("output_tokens", 0) for u in usage),
        "modelo": sorted({r.get("model") for r in recs}),
        "p_lado": {"min": round(float(p.min()), 3), "p25": round(float(np.quantile(p, .25)), 3),
                   "mediana": round(float(np.median(p)), 3), "p75": round(float(np.quantile(p, .75)), 3),
                   "max": round(float(p.max()), 3), "desv": round(float(p.std()), 3),
                   "valores_distintos": int(len(np.unique(np.round(p, 3))))},
        "p_esperar_mediana": round(float(np.median(esperar)), 3),
        "preguntas_pequenas_desv": {k: round(float(np.nanstd(np.array(v, dtype=float))), 3)
                                    for k, v in extras.items()},
    }


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser(description="Medición pre-registrada de Jev")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--ensayo", action="store_true", help="arma la muestra; no llama a Jev")
    mode.add_argument("--ejecutar", action="store_true", help="llama a Jev (gasta) y da el veredicto")
    mode.add_argument("--piloto", type=int, metavar="N",
                      help="N llamadas en pares de descubrimiento: coste, latencia y variación de p")
    args = ap.parse_args()

    app = load_config()
    if args.piloto:
        from .apikeys import require_key
        from .jev.real import RealJev
        jev = RealJev(app.jev, require_key("TYPESAFE_API_KEY", "Jev (TypeSafe)"))
        res = run_pilot(args.piloto, app, jev.decide, get_strategy("momentum_4h").model_context)
        OUT_DIR.mkdir(exist_ok=True)
        (OUT_DIR / "piloto.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print("Armando la muestra y reconstruyendo categorías...", flush=True)
    cases = attach_categories(sample_cases(), app)
    mom = get_strategy("momentum_4h")
    unique = cases.drop_duplicates("key")
    from .jev.real import RealJev
    sample_body = RealJev(app.jev, "-").build_body(unique["categories"].iloc[0],
                                                   mom.model_context(unique["categories"].iloc[0]))
    tok = estimate_tokens(json.dumps(sample_body, ensure_ascii=False))
    print(f"Casos: {len(cases)} ({cases['pool'].value_counts().to_dict()}), descartados "
          f"{cases.attrs.get('descartados', 0)} · situaciones distintas (= llamadas): {len(unique)} · "
          f"~{tok} tokens de entrada por llamada → ~{tok * len(unique):,} tokens en total")

    if args.ensayo:
        print("Ensayo: no se ha llamado a Jev.")
        return 0

    try:
        prereg.verify(paths.ROOT / PREREG_FILE)
    except (ValueError, FileNotFoundError) as e:
        print(e)
        return 1
    if (OUT_DIR / "resultado.json").exists():
        print(f"Ya existe {OUT_DIR / 'resultado.json'}: la medición es de una sola pasada.")
        return 1
    from .apikeys import require_key
    jev = RealJev(app.jev, require_key("TYPESAFE_API_KEY", "Jev (TypeSafe)"))
    store = query_jev(cases, jev.decide, mom.model_context)
    df = merge(cases, store)
    result = evaluate(df)
    usage = [r.get("usage", {}) for r in store.values()]
    result["tokens"] = {"entrada": sum(u.get("input_tokens", 0) for u in usage),
                        "salida": sum(u.get("output_tokens", 0) for u in usage),
                        "llamadas": len(store)}
    result["modelo"] = sorted({r.get("model") for r in store.values()})
    df.drop(columns=["categories"]).to_csv(OUT_DIR / "casos.csv", index=False)
    (OUT_DIR / "resultado.json").write_text(json.dumps(result, ensure_ascii=False, indent=2,
                                                       default=str), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("veredicto", "criterios", "n", "delta", "ic95",
                                             "delta_por_pool", "auc_acierto", "brier_jev",
                                             "brier_tasa_base", "preguntas_pequenas_delta",
                                             "tokens")}, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
