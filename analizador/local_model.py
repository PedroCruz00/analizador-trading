"""Modelo local v1 pre-registrado (PREREG_MODELO_LOCAL.md): ¿ordena las señales de momentum_4h?

  python -m analizador.local_model --ensayo     # arma entrenamiento/prueba y cuenta; NO entrena ni evalúa
  python -m analizador.local_model --ejecutar   # exige el pre-registro sellado; entrena, evalúa una vez
                                                # y emite APORTA / NO APORTA
  python -m analizador.local_model --exportar   # tras APORTA: vuelve a entrenar (determinista), COMPRUEBA
                                                # que reproduce las puntuaciones de la prueba y guarda el
                                                # modelo como JSON (coeficientes) para la tarjeta en vivo

Todo es local y gratis. Los valores de este módulo los fija el pre-registro: no se tocan.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

from . import paths, prereg
from .backtest import load_data
from .config import AppConfig, load_config
from .jev_eval import _terciles, attach_categories, delta_ci, evaluate, pilot_cases
from .validation import HISTORY_MONTHS, OUT_DIR as VALIDATION_DIR

# --------------------------------------------------------------------------- #
# Fijado por el pre-registro
# --------------------------------------------------------------------------- #
PREREG_FILE = "PREREG_MODELO_LOCAL.md"
SEED = 20261024
C_REG = 1.0
BTC_SYMBOL = "BTCUSDT"
BTC_EMA_PERIOD = 50
FEATURES = ["senal_estrategia", "tendencia", "volatilidad", "fuerza_tendencia", "volumen",
            "extension", "impulso_24h", "impulso_7d", "funding",
            "btc_tendencia", "btc_impulso_7d", "alineacion_btc"]
DELISTED = paths.ROOT / "robustness_out" / "trades_retirados.csv"
OUT_DIR = paths.ROOT / "local_model_out"
EXPORT_PATH = paths.MODELS_DIR / "momentum_local_v1.json"


# --------------------------------------------------------------------------- #
# Datos
# --------------------------------------------------------------------------- #
def btc_regime(app: AppConfig) -> pd.DataFrame:
    """Régimen de BTC por vela de 4h (causal: usa la vela de BTC que cierra con la de la señal)."""
    from .ranker import btc_regime_frame   # misma función que usa la tarjeta en vivo
    cfg = app.estrategias["momentum_4h"]
    btc = load_data([BTC_SYMBOL], HISTORY_MONTHS, cfg)[BTC_SYMBOL][cfg.signal_tf]
    return btc_regime_frame(btc, BTC_EMA_PERIOD, cfg.impulse_long_bars, cfg.impulse_long_bins)


def add_btc(df: pd.DataFrame, regime: pd.DataFrame) -> pd.DataFrame:
    r = regime.reindex(df["signal_time"])
    out = df.assign(btc_tendencia=r["btc_tendencia"].to_numpy(),
                    btc_impulso_7d=r["btc_impulso_7d"].to_numpy())
    favor = np.where(out["senal_estrategia"] == "compra", "alcista", "bajista")
    out["alineacion_btc"] = np.where(out["btc_tendencia"].isna(), "sin_datos",
                                     np.where(out["btc_tendencia"] == favor, "a_favor", "en_contra"))
    return out.fillna({"btc_tendencia": "sin_datos", "btc_impulso_7d": "sin_datos"})


def split_delisted(symbols, seed: int = SEED) -> Tuple[set, set]:
    s = sorted(set(symbols))
    perm = np.random.default_rng(seed).permutation(len(s))
    half = len(s) // 2
    return {s[i] for i in perm[:half]}, {s[i] for i in perm[half:]}


def _expand(cases: pd.DataFrame) -> pd.DataFrame:
    cats = pd.DataFrame(list(cases["categories"]), index=cases.index)
    return pd.concat([cases.drop(columns=["categories"]), cats], axis=1)


def build_sets(app: AppConfig) -> Tuple[pd.DataFrame, pd.DataFrame]:
    cols = ["pool", "symbol", "direction", "signal_time", "entry_time", "R"]
    delisted = pd.read_csv(DELISTED, parse_dates=["signal_time", "entry_time"])
    train_dead, test_dead = split_delisted(delisted["symbol"])
    validation = pd.read_csv(VALIDATION_DIR / "trades.csv", parse_dates=["signal_time", "entry_time"])
    train = pd.concat([pilot_cases(app).assign(pool="descubrimiento"),
                       delisted[delisted["symbol"].isin(train_dead)].assign(pool="retirados")[cols]],
                      ignore_index=True)
    test = pd.concat([validation.assign(pool="supervivientes")[cols],
                      delisted[delisted["symbol"].isin(test_dead)].assign(pool="retirados")[cols]],
                     ignore_index=True)
    assert not set(train["symbol"]) & set(test["symbol"]), "un par no puede estar en ambos conjuntos"
    regime = btc_regime(app)
    out = []
    for raw in (train, test):
        cases = attach_categories(raw, app)
        df = add_btc(_expand(cases), regime)
        df.attrs["descartados"] = cases.attrs.get("descartados", 0)   # se pierde al transformar
        out.append(df)
    return out[0], out[1]


# --------------------------------------------------------------------------- #
# Modelo y evaluación
# --------------------------------------------------------------------------- #
def fit(train: pd.DataFrame):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import OneHotEncoder
    model = make_pipeline(OneHotEncoder(handle_unknown="ignore"),
                          LogisticRegression(C=C_REG, max_iter=2000))
    model.fit(train[FEATURES].astype(str), (train["R"] > 0).to_numpy())
    return model


def score(model, df: pd.DataFrame) -> np.ndarray:
    return model.predict_proba(df[FEATURES].astype(str))[:, 1]


def evaluate_test(test: pd.DataFrame, s: np.ndarray) -> Dict:
    res = evaluate(test.assign(p_side=s))      # Δ tercios + IC, por grupo, AUC, Brier, calibración
    t = pd.to_datetime(test["entry_time"])
    mid = t.min() + (t.max() - t.min()) / 2
    halves = {}
    for name, mask in (("primera", (t < mid).to_numpy()), ("segunda", (t >= mid).to_numpy())):
        r, sc = test["R"].to_numpy()[mask], s[mask]
        tt = _terciles(sc)
        halves[name] = round(float(r[tt == 2].mean() - r[tt == 0].mean()), 4)
    res["delta_por_mitad"] = halves
    res["criterios"]["positivo en ambas mitades temporales"] = all(v > 0 for v in halves.values())
    res["veredicto"] = "APORTA" if all(res["criterios"].values()) else "NO APORTA"
    return res


def top_coefficients(model, k: int = 12) -> List[Tuple[str, float]]:
    enc, lr = model.named_steps["onehotencoder"], model.named_steps["logisticregression"]
    names = enc.get_feature_names_out(FEATURES)
    order = np.argsort(-np.abs(lr.coef_[0]))[:k]
    return [(str(names[i]), round(float(lr.coef_[0][i]), 3)) for i in order]


def to_json(model, cut: float, meta: Dict) -> Dict:
    """Modelo como datos: intercepto + coeficiente por (variable, categoría). Sin pickle."""
    enc, lr = model.named_steps["onehotencoder"], model.named_steps["logisticregression"]
    coefs, i = {}, 0
    for feat, cats in zip(FEATURES, enc.categories_):
        coefs[feat] = {}
        for c in cats:
            coefs[feat][str(c)] = float(lr.coef_[0][i])
            i += 1
    return {"version": "momentum_local_v1", "features": FEATURES, "intercept": float(lr.intercept_[0]),
            "coefficients": coefs, "cut": cut, **meta}


def export(app: AppConfig) -> Dict:
    from .ranker import LocalRanker
    res_path = OUT_DIR / "resultado.json"
    if not res_path.exists():
        raise SystemExit("No hay resultado: primero --ejecutar")
    result = json.loads(res_path.read_text(encoding="utf-8"))
    if result["veredicto"] != "APORTA":
        raise SystemExit("El pre-registro solo autoriza usar el modelo si APORTA")
    seal = prereg.verify(paths.ROOT / PREREG_FILE)
    train, _ = build_sets(app)
    model = fit(train)
    saved = pd.read_csv(OUT_DIR / "prueba.csv")
    payload = to_json(model, result["corte_tercio_bajo_entrenamiento"], {
        "prereg_sha256": seal["sha256"], "n_entrenamiento": int(len(train)),
        "resultado_prueba": {k: result[k] for k in ("delta", "ic95", "auc_acierto")},
        "btc_symbol": BTC_SYMBOL, "btc_ema_period": BTC_EMA_PERIOD})
    ranker = LocalRanker(payload)
    rebuilt = np.array([ranker.score(row) for row in saved[FEATURES].astype(str).to_dict("records")])
    err = float(np.max(np.abs(rebuilt - saved["score"].to_numpy())))
    if err > 1e-9:
        raise SystemExit(f"El modelo reentrenado NO reproduce la prueba (error {err:.2e}): no se exporta")
    if abs(float(np.quantile(score(model, train), 1 / 3)) - payload["cut"]) > 1e-12:
        raise SystemExit("El corte reentrenado no coincide con el del resultado: no se exporta")
    paths.MODELS_DIR.mkdir(exist_ok=True)
    EXPORT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"exportado": str(EXPORT_PATH), "error_max_vs_prueba": err, "corte": payload["cut"]}


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser(description="Modelo local v1 pre-registrado")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--ensayo", action="store_true", help="arma los conjuntos; no entrena ni evalúa")
    mode.add_argument("--ejecutar", action="store_true", help="entrena y evalúa una vez")
    mode.add_argument("--exportar", action="store_true", help="guarda el modelo evaluado para la tarjeta")
    args = ap.parse_args()
    if args.exportar:
        print(json.dumps(export(load_config()), ensure_ascii=False, indent=2))
        return 0

    if args.ejecutar:
        try:
            prereg.verify(paths.ROOT / PREREG_FILE)
        except (ValueError, FileNotFoundError) as e:
            print(e)
            return 1
        if (OUT_DIR / "resultado.json").exists():
            print(f"Ya existe {OUT_DIR / 'resultado.json'}: la prueba es de una sola pasada.")
            return 1

    app = load_config()
    print("Armando entrenamiento y prueba...", flush=True)
    train, test = build_sets(app)
    print(f"Entrenamiento: {len(train)} señales {train['pool'].value_counts().to_dict()} · "
          f"{train['symbol'].nunique()} pares | Prueba: {len(test)} señales "
          f"{test['pool'].value_counts().to_dict()} · {test['symbol'].nunique()} pares | "
          f"descartadas {train.attrs.get('descartados', 0)} + {test.attrs.get('descartados', 0)}")
    if args.ensayo:
        print("Ensayo: no se ha entrenado ni evaluado nada.")
        return 0

    model = fit(train)
    s_train, s_test = score(model, train), score(model, test)
    result = evaluate_test(test, s_test)
    result["corte_tercio_bajo_entrenamiento"] = float(np.quantile(s_train, 1 / 3))
    result["coeficientes_principales"] = top_coefficients(model)
    result["n_entrenamiento"] = int(len(train))
    OUT_DIR.mkdir(exist_ok=True)
    test.assign(score=s_test).drop(columns=["key"], errors="ignore").to_csv(OUT_DIR / "prueba.csv", index=False)
    (OUT_DIR / "resultado.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                                            encoding="utf-8")
    keys = ("veredicto", "criterios", "n", "n_entrenamiento", "delta", "ic95", "delta_por_pool",
            "delta_por_mitad", "auc_acierto", "brier_jev", "brier_tasa_base", "coeficientes_principales")
    out = {k: result[k] for k in keys}
    out["brier_modelo"] = out.pop("brier_jev")
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
