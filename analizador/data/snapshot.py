"""Foto de mercado para un análisis: todo lo que necesita el pipeline de un par.

fetch_snapshot lanza en paralelo las 4 peticiones (velas de señal, velas de
tendencia, order book y funding): la latencia total es la de la más lenta.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Dict, Optional

import pandas as pd

from ..config import AppConfig
from . import binance
from .binance import BookSummary, DataError, SymbolFilters

# Pool compartido: evita crear hilos en cada análisis.
_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="datos")


@dataclass
class MarketSnapshot:
    symbol: str
    df_signal: pd.DataFrame          # velas cerradas del TF de señal
    df_trend: pd.DataFrame           # velas cerradas del TF de tendencia
    book: Optional[BookSummary]
    funding: Optional[Dict[str, float]]
    filters: Optional[SymbolFilters]
    fetched_at: pd.Timestamp

    @property
    def last_candle_close(self) -> pd.Timestamp:
        return self.df_signal["close_time"].iloc[-1]

    @property
    def live_price(self) -> float:
        """Precio actual: mid del libro si lo hay, si no el último cierre."""
        if self.book is not None:
            return self.book.mid
        return float(self.df_signal["close"].iloc[-1])


def align_trend(df15: pd.DataFrame, df1h: pd.DataFrame) -> pd.DataFrame:
    """Para cada vela de señal, el close y ema_trend de la última vela de tendencia CERRADA.

    Usa merge_asof sobre close_time (dirección backward) para garantizar que la
    vela de tendencia ya cerró cuando cierra la de señal. Devuelve un índice alineado a df15
    con columnas close_1h y ema_trend_1h.
    """
    left = pd.DataFrame({"open_time": df15.index,
                         "close_time": df15["close_time"].to_numpy()}
                        ).sort_values("close_time")
    right = pd.DataFrame({"close_time": df1h["close_time"].to_numpy(),
                          "close_1h": df1h["close"].to_numpy(),
                          "ema_trend_1h": df1h["ema_trend"].to_numpy()}
                         ).sort_values("close_time")
    merged = pd.merge_asof(left, right, on="close_time", direction="backward")
    return merged.set_index("open_time")[["close_1h", "ema_trend_1h"]]


def check_fresh(df: pd.DataFrame, interval: str, max_stale_bars: int, now: pd.Timestamp,
                symbol: str) -> None:
    """Error si la última vela cerrada es más vieja de lo tolerable (par parado, reloj mal)."""
    if df.empty:
        raise DataError(f"{symbol}: sin velas cerradas de {interval}")
    step = pd.Timedelta(milliseconds=binance._INTERVAL_MS[interval])
    age = now - df["close_time"].iloc[-1]
    if age > step * (max_stale_bars + 1):
        raise DataError(f"{symbol}: datos obsoletos (última vela de {interval} cerró hace "
                        f"{int(age.total_seconds() // 60)} min)")


def fetch_snapshot(symbol: str, cfg: AppConfig, with_book: bool = True) -> MarketSnapshot:
    """Velas + libro + funding + filtros de un par, en paralelo.

    El libro y el funding son contexto: si fallan, la tarjeta sale igual con un
    aviso (book/funding = None). Las velas son imprescindibles: si fallan, DataError.
    """
    s, d = cfg.strategy, cfg.datos
    kw = {"timeout": d.timeout_s, "retries": d.retries}
    f_sig = _POOL.submit(binance.fetch_recent, symbol, s.signal_tf, d.live_signal_candles, **kw)
    f_trend = _POOL.submit(binance.fetch_recent, symbol, s.trend_tf, d.live_trend_candles, **kw)
    f_book = _POOL.submit(binance.fetch_book, symbol, d.depth_limit, **kw) if with_book else None
    f_fund = _POOL.submit(binance.fetch_funding, symbol, **kw) if with_book else None
    f_filt = _POOL.submit(binance.symbol_filters, symbol, d.exchange_info_ttl_h)

    def optional(fut):
        if fut is None:
            return None
        try:
            return fut.result()
        except DataError:
            return None

    df_sig, df_trend = f_sig.result(), f_trend.result()
    now = pd.Timestamp.now(tz="UTC")
    check_fresh(df_sig, s.signal_tf, d.max_stale_bars, now, symbol)
    check_fresh(df_trend, s.trend_tf, d.max_stale_bars, now, symbol)
    return MarketSnapshot(
        symbol=symbol, df_signal=df_sig, df_trend=df_trend,
        book=optional(f_book), funding=optional(f_fund), filters=optional(f_filt),
        fetched_at=now,
    )
