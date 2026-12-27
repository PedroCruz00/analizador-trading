"""Capa de datos: Binance Futures público (sin claves) y foto de mercado por análisis."""
from .binance import DataError, fetch_klines, get_universe, symbol_filters  # noqa: F401
from .snapshot import MarketSnapshot, align_trend, fetch_snapshot  # noqa: F401
