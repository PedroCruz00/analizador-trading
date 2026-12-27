---
name: datos-mercado
description: Cómo construir y modificar la ingesta de datos de mercado (velas OHLCV en vivo e histórico) en data/. Usar al trabajar en el paso 2, añadir un par o temporalidad, descargar histórico para backtest o depurar datos raros.
---

# Datos de mercado

## Reglas
- Solo endpoints **públicos** (sin claves). Recomendado: `ccxt` con `enableRateLimit=True`, exchange en config.
- Exchange, par, temporalidad y número de velas: `config.yaml`. Nada fijo en código.
- Todo en **UTC**, timestamps como `pd.Timestamp` tz-aware. Índice ordenado y sin duplicados.
- **Descarta la vela en curso** (no cerrada) antes de calcular features. Es la causa nº1 de señales que
  cambian al refrescar y de backtests demasiado buenos. Marca en el resultado la hora de la última vela cerrada.
- Devuelve un objeto con: `df` (open, high, low, close, volume), `symbol`, `timeframe`, `fetched_at`, `source`.

## Validación (falla ruidosamente, no rellenes en silencio)
- Huecos de velas -> error o aviso explícito que llegue a la tarjeta.
- Datos viejos: si la última vela cerrada tiene más de 2 temporalidades de antigüedad, error "datos obsoletos".
- Valores no positivos o `high < low` -> error.

## Red
- Timeout y reintentos con backoff (parámetros en config). Error claro para la UI si falla, nunca una tarjeta con datos parciales.

## Histórico (para backtest)
- Descarga paginada con `since`, caché local en `data/cache/` (parquet) por `exchange_symbol_timeframe`.
  Añade a la caché sin redescargar. `data/cache/` va en `.gitignore`.
- La misma función de limpieza se usa en vivo y en histórico, para que backtest y vivo vean datos idénticos.

## Tests
Sin red: usa fixtures con velas guardadas (CSV pequeño en `tests/fixtures/`) y un exchange falso.
Prueba: descarte de vela abierta, detección de huecos, datos obsoletos.
