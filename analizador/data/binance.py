"""Cliente de datos públicos de Binance Futures (USDT-M), con caché local.

No requiere API key (endpoints públicos). No ejecuta órdenes: este módulo solo
hace GET a endpoints de mercado.
Endpoints:
  - Klines:       GET /fapi/v1/klines        (máx 1500 por request, paginado)
  - Exchange:     GET /fapi/v1/exchangeInfo  (cacheado en disco, ~1 MB)
  - Ticker24h:    GET /fapi/v1/ticker/24hr
  - Order book:   GET /fapi/v1/depth
  - Funding/mark: GET /fapi/v1/premiumIndex
  - Posición:     GET /futures/data/{openInterestHist, globalLongShortAccountRatio, takerlongshortRatio}
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, List, Optional

import pandas as pd
import requests

from .. import paths
from ..config import BaseStrategyConfig

BASE = "https://fapi.binance.com"
CACHE_DIR = str(paths.CACHE_DIR)
_INTERVAL_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000,
                "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000}

_COLS = ["open_time", "open", "high", "low", "close", "volume", "close_time"]

# Una sesión por hilo: reutiliza la conexión TLS (keep-alive) y es segura en paralelo.
_local = threading.local()


class DataError(RuntimeError):
    """Error de datos que debe llegar al usuario como mensaje claro."""


def _session() -> requests.Session:
    s = getattr(_local, "session", None)
    if s is None:
        s = requests.Session()
        s.headers["User-Agent"] = "analizador/0.2"
        _local.session = s
    return s


def _get(path: str, params: dict, retries: int = 4, timeout: float = 20.0) -> list | dict:
    url = BASE + path
    for attempt in range(retries):
        try:
            r = _session().get(url, params=params, timeout=timeout)
            if r.status_code == 418:  # baneo temporal de IP por exceso de peticiones
                raise DataError(f"Binance bloqueó temporalmente esta IP por exceso de peticiones; "
                                f"reintenta en {r.headers.get('Retry-After', 'unos')} s")
            if r.status_code == 429:  # rate limit: esperar lo que pida Binance
                wait = float(r.headers.get("Retry-After") or 2 ** attempt)
                time.sleep(min(wait, 60.0))
                continue
            if r.status_code == 400:
                # Símbolo inválido, parámetros incorrectos: reintentar no sirve.
                if '"code":-1121' in r.text:
                    raise DataError(f"{params.get('symbol')} no es un par válido de "
                                    f"Binance Futures USDT-M")
                raise DataError(f"Binance rechazó la petición {path}: {r.text[:200]}")
            r.raise_for_status()
            return r.json()
        except requests.RequestException as e:
            if attempt == retries - 1:
                raise DataError(f"No se pudo contactar con Binance ({path}): {e}") from e
            time.sleep(1.5 ** attempt)
    raise DataError(f"Binance limitó las peticiones ({path}); prueba en unos segundos")


def _now_ms() -> int:
    return int(time.time() * 1000)


def _cache_path(symbol: str, interval: str) -> str:
    os.makedirs(CACHE_DIR, exist_ok=True)
    return os.path.join(CACHE_DIR, f"{symbol}_{interval}.parquet")


def _parse_rows(data: list) -> List[list]:
    return [[k[0], float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]), k[6]]
            for k in data]


def _to_frame(rows: List[list]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=_COLS)
    df["open_time"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    df["close_time"] = pd.to_datetime(df["close_time"], unit="ms", utc=True)
    return df.set_index("open_time")


def _only_closed(df: pd.DataFrame, now_ms: int) -> pd.DataFrame:
    return df[df["close_time"] < pd.Timestamp(now_ms, unit="ms", tz="UTC")]


def _ms(ts: pd.Timestamp) -> int:
    return ts.value // 1_000_000


# --------------------------------------------------------------------------- #
# Histórico (backtest), paginado y con caché incremental
# --------------------------------------------------------------------------- #
def _download(symbol: str, interval: str, start_ms: int, end_ms: int) -> List[list]:
    """Klines con open_time en [start_ms, end_ms), paginados."""
    step = _INTERVAL_MS[interval]
    rows: List[list] = []
    cur = start_ms
    while cur < end_ms:
        data = _get("/fapi/v1/klines",
                    {"symbol": symbol, "interval": interval,
                     "startTime": cur, "endTime": end_ms - 1, "limit": 1500})
        if not data:
            break
        rows.extend(_parse_rows(data))
        cur = data[-1][0] + step
        if len(data) < 1500:
            break
        time.sleep(0.25)  # cortesía con el rate limit
    return rows


def fetch_klines(symbol: str, interval: str, months: float = 12.0,
                 use_cache: bool = True) -> pd.DataFrame:
    """Descarga klines paginados. Devuelve solo velas CERRADAS de los últimos `months`.

    Con caché: solo descarga lo que falta (meses anteriores a la caché y velas
    posteriores a su última vela), y la caché se actualiza.
    Index: open_time (UTC). Columnas: open, high, low, close, volume, close_time.
    """
    step = _INTERVAL_MS[interval]
    now = _now_ms()
    start = now - int(months * 30 * 24 * 3600 * 1000)
    path = _cache_path(symbol, interval)

    cached = None
    if use_cache and os.path.exists(path):
        try:
            cached = pd.read_parquet(path)
        except Exception:
            cached = None

    if cached is None or cached.empty:
        df = _to_frame(_download(symbol, interval, start, now))
    else:
        first, last = _ms(cached.index[0]), _ms(cached.index[-1])
        parts = [cached]
        if first - start >= step:   # falta al menos una vela por delante
            parts.insert(0, _to_frame(_download(symbol, interval, start, first)))
        parts.append(_to_frame(_download(symbol, interval, last + step, now)))
        df = pd.concat([p for p in parts if not p.empty])
        df = df[~df.index.duplicated(keep="last")].sort_index()

    # Solo velas ya cerradas (close_time en el pasado)
    df = _only_closed(df, now)
    if use_cache and not df.empty:
        df.to_parquet(path)
    return df[df.index >= pd.Timestamp(start, unit="ms", tz="UTC")]


# --------------------------------------------------------------------------- #
# Vivo: una petición por dato, sin caché de velas
# --------------------------------------------------------------------------- #
def fetch_recent(symbol: str, interval: str, limit: int, timeout: float = 10.0,
                 retries: int = 3) -> pd.DataFrame:
    """Últimas `limit` velas en UNA petición, descartando la vela en curso."""
    now = _now_ms()
    data = _get("/fapi/v1/klines", {"symbol": symbol, "interval": interval, "limit": limit},
                retries=retries, timeout=timeout)
    if not data:
        raise DataError(f"{symbol}: Binance no devolvió velas de {interval}")
    return _only_closed(_to_frame(_parse_rows(data)), now)


@dataclass(frozen=True)
class BookSummary:
    best_bid: float
    best_ask: float
    bid_qty: float      # suma de cantidades en los primeros `limit` niveles
    ask_qty: float

    @property
    def mid(self) -> float:
        return (self.best_bid + self.best_ask) / 2.0

    @property
    def spread_bps(self) -> float:
        return (self.best_ask - self.best_bid) / self.mid * 10_000

    @property
    def imbalance(self) -> float:
        total = self.bid_qty + self.ask_qty
        return (self.bid_qty - self.ask_qty) / total if total > 0 else 0.0


def fetch_book(symbol: str, limit: int = 20, timeout: float = 10.0,
               retries: int = 3) -> BookSummary:
    d = _get("/fapi/v1/depth", {"symbol": symbol, "limit": limit},
             retries=retries, timeout=timeout)
    bids, asks = d.get("bids") or [], d.get("asks") or []
    if not bids or not asks:
        raise DataError(f"{symbol}: order book vacío")
    return BookSummary(
        best_bid=float(bids[0][0]), best_ask=float(asks[0][0]),
        bid_qty=sum(float(q) for _, q in bids), ask_qty=sum(float(q) for _, q in asks),
    )


def fetch_funding(symbol: str, timeout: float = 10.0, retries: int = 3) -> Dict[str, float]:
    d = _get("/fapi/v1/premiumIndex", {"symbol": symbol}, retries=retries, timeout=timeout)
    return {"funding_rate": float(d.get("lastFundingRate") or 0.0),
            "mark_price": float(d.get("markPrice") or 0.0)}


def fetch_positioning(symbol: str, period: str, oi_points: int, taker_points: int,
                      timeout: float = 10.0, retries: int = 3) -> Dict[str, float]:
    """Posicionamiento (endpoints públicos /futures/data): cambio del interés abierto en
    `oi_points` periodos (%), cuentas largas / cortas y compras / ventas agresivas en
    `taker_points` periodos. Solo datos de mercado: nada de cuenta ni de órdenes."""
    kw = {"retries": retries, "timeout": timeout}
    oi = _get("/futures/data/openInterestHist", {"symbol": symbol, "period": period,
                                                 "limit": oi_points + 1}, **kw)
    ls = _get("/futures/data/globalLongShortAccountRatio", {"symbol": symbol, "period": period,
                                                            "limit": 1}, **kw)
    tk = _get("/futures/data/takerlongshortRatio", {"symbol": symbol, "period": period,
                                                    "limit": taker_points}, **kw)
    if not (oi and ls and tk):
        raise DataError(f"{symbol}: sin datos de posicionamiento")
    first, last = float(oi[0]["sumOpenInterestValue"]), float(oi[-1]["sumOpenInterestValue"])
    sell = sum(float(x["sellVol"]) for x in tk)
    return {"oi_cambio_pct": (last / first - 1) * 100 if first > 0 else float("nan"),
            "largos_cortos": float(ls[-1]["longShortRatio"]),
            "taker_compra_venta": sum(float(x["buyVol"]) for x in tk) / sell if sell > 0 else float("nan")}


def fetch_positioning_history(symbol: str, endpoint: str, period: str, start_ms: int,
                              pause_s: float = 0.0) -> List[dict]:
    """Serie completa de un endpoint /futures/data desde `start_ms`, paginada (500 por petición).
    Binance solo sirve ~30 días: más atrás responde error -1130. Sin `endTime` ignora
    `startTime` y devuelve los 500 más recientes: cada página es una ventana explícita."""
    step = _INTERVAL_MS[period]
    rows: List[dict] = []
    cur, now = -(-start_ms // step) * step, _now_ms()     # alineado: 500 periodos por ventana
    while cur <= now:
        data = _get(f"/futures/data/{endpoint}",
                    {"symbol": symbol, "period": period, "startTime": cur,
                     "endTime": cur + 499 * step, "limit": 500})
        rows.extend(data or [])
        cur += 500 * step
        time.sleep(pause_s)
    return rows


def fetch_funding_history(symbol: str, start_ms: int, use_cache: bool = True) -> pd.Series:
    """Histórico de funding (tasa por periodo, normalmente cada 8h), paginado y cacheado.

    /fapi/v1/fundingRate tiene un límite propio de 500 peticiones / 5 min por IP.
    """
    path = os.path.join(CACHE_DIR, f"funding_{symbol}.parquet")
    if use_cache and os.path.exists(path):
        s = pd.read_parquet(path)["rate"]
        if len(s) and _ms(s.index[0]) <= start_ms + 8 * 3_600_000:
            return s
    rows, cur = [], start_ms
    while True:
        data = _get("/fapi/v1/fundingRate", {"symbol": symbol, "startTime": cur, "limit": 1000})
        if not data:
            break
        rows += [(d["fundingTime"], float(d["fundingRate"])) for d in data]
        cur = data[-1]["fundingTime"] + 1
        if len(data) < 1000:
            break
        time.sleep(0.6)
    s = pd.Series({pd.Timestamp(t, unit="ms", tz="UTC"): r for t, r in rows}, name="rate").sort_index()
    if use_cache:
        os.makedirs(CACHE_DIR, exist_ok=True)
        s.to_frame().to_parquet(path)
    return s


# --------------------------------------------------------------------------- #
# exchangeInfo: filtros de cantidad/precio y universo (cacheado en disco)
# --------------------------------------------------------------------------- #
_info_lock = threading.Lock()
_info_mem: Optional[dict] = None


def exchange_info(ttl_h: float = 24.0) -> dict:
    """exchangeInfo con caché en memoria y en disco (pesa ~1 MB y cambia poco)."""
    global _info_mem
    with _info_lock:
        now = time.time()
        if _info_mem is not None and now - _info_mem["_fetched"] < ttl_h * 3600:
            return _info_mem
        path = os.path.join(CACHE_DIR, "exchange_info.json")
        try:
            with open(path, encoding="utf-8") as f:
                disk = json.load(f)
            if now - disk.get("_fetched", 0) < ttl_h * 3600:
                _info_mem = disk
                return disk
        except (OSError, ValueError):
            pass
        info = _get("/fapi/v1/exchangeInfo", {})
        info["_fetched"] = now
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(info, f)
        _info_mem = info
        return info


@dataclass(frozen=True)
class SymbolFilters:
    tick_size: Decimal      # paso de precio
    step_size: Decimal      # paso de cantidad (órdenes a mercado)
    min_qty: Decimal
    max_qty: Decimal
    min_notional: Decimal


def symbol_filters(symbol: str, ttl_h: float = 24.0) -> SymbolFilters:
    for s in exchange_info(ttl_h).get("symbols", []):
        if s["symbol"] != symbol:
            continue
        f = {x["filterType"]: x for x in s["filters"]}
        lot = f.get("MARKET_LOT_SIZE") or f["LOT_SIZE"]
        return SymbolFilters(
            tick_size=Decimal(f["PRICE_FILTER"]["tickSize"]),
            step_size=Decimal(lot["stepSize"]),
            min_qty=Decimal(lot["minQty"]),
            max_qty=Decimal(lot["maxQty"]),
            min_notional=Decimal(f.get("MIN_NOTIONAL", {}).get("notional", "0")),
        )
    raise DataError(f"{symbol} no existe en Binance Futures USDT-M")


def drop_untradable(df: pd.DataFrame, symbol: str, ttl_h: float = 24.0) -> pd.DataFrame:
    """Quita velas que nadie podría operar: volumen cero y las posteriores al deslistado.

    Binance sigue sirviendo velas de pares retirados (SETTLING) tras su `deliveryDate`, con
    volumen cero y precio congelado; con el precio quieto el RSI da 100 y el ATR tiende a 0,
    así que un backtest "vería" señales falsas con stops minúsculos (encontrado 2026-10-24:
    4,8 % de los trades de la prueba de pares retirados).
    """
    out = df[df["volume"] > 0]
    s = next((x for x in exchange_info(ttl_h).get("symbols", []) if x["symbol"] == symbol), None)
    if s is not None and s.get("status") != "TRADING" and s.get("deliveryDate"):
        out = out[out.index < pd.Timestamp(s["deliveryDate"], unit="ms", tz="UTC")]
    return out


def get_universe(cfg: BaseStrategyConfig, limit: Optional[int] = None) -> List[str]:
    """Pares USDT-M PERPETUAL TRADING que pasan el filtro de universo."""
    info = exchange_info()
    tickers = _get("/fapi/v1/ticker/24hr", {})
    vol_by_symbol = {t["symbol"]: float(t.get("quoteVolume", 0.0)) for t in tickers}

    out = []
    for s in info.get("symbols", []):
        sym = s["symbol"]
        if s.get("contractType") != "PERPETUAL" or s.get("status") != "TRADING":
            continue
        if s.get("quoteAsset") != "USDT":
            continue
        if any(x in sym for x in cfg.exclude_substrings):
            continue
        if sym in cfg.priority_pairs:
            out.append(sym)
            continue
        if vol_by_symbol.get(sym, 0.0) >= cfg.min_volume_24h_usdt:
            out.append(sym)

    # Prioritarios primero, resto por volumen
    out = sorted(set(out),
                 key=lambda x: (x not in cfg.priority_pairs, -vol_by_symbol.get(x, 0.0)))
    return out[:limit] if limit else out
