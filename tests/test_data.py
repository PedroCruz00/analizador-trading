"""Tests de la caché de klines, sin red (se sustituyen _get y el reloj)."""
import os
import sys
import tempfile

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analizador.data import binance as data

STEP = 3_600_000                      # 1h en ms
LISTING = 1_700_000_000_000 // STEP * STEP
DAY = 24 * STEP


class FakeExchange:
    """Simula /fapi/v1/klines: velas de 1h desde LISTING hasta `now` (incluida la abierta)."""

    def __init__(self, now):
        self.now = now
        self.requests = 0

    def get(self, path, params, retries=4):
        self.requests += 1
        start = max(params["startTime"], LISTING)
        t = -(-start // STEP) * STEP  # primer open_time >= start
        end = min(params.get("endTime", self.now), self.now)
        out = []
        while t <= end and len(out) < params["limit"]:
            out.append([t, 1.0, 2.0, 0.5, 1.5, 10.0, t + STEP - 1])
            t += STEP
        return out


def _with_fake(fn):
    def wrapper():
        orig = (data._get, data._now_ms, data.CACHE_DIR)
        ex = FakeExchange(now=LISTING + 200 * DAY + STEP // 2)
        with tempfile.TemporaryDirectory() as tmp:
            data._get, data._now_ms, data.CACHE_DIR = ex.get, lambda: ex.now, tmp
            try:
                fn(ex)
            finally:
                data._get, data._now_ms, data.CACHE_DIR = orig
    wrapper.__name__ = fn.__name__
    return wrapper


@_with_fake
def test_cache_extends_to_more_months(ex):
    one = data.fetch_klines("BTCUSDT", "1h", months=1)
    two = data.fetch_klines("BTCUSDT", "1h", months=2)
    # Antes, la segunda llamada devolvía la caché de 1 mes sin más.
    span_one = one.index[-1] - one.index[0]
    span_two = two.index[-1] - two.index[0]
    assert span_two > span_one + pd.Timedelta(days=25)


@_with_fake
def test_cache_picks_up_new_candles(ex):
    before = data.fetch_klines("BTCUSDT", "1h", months=1)
    ex.now += 3 * STEP
    after = data.fetch_klines("BTCUSDT", "1h", months=1)
    assert after.index[-1] - before.index[-1] == pd.Timedelta(hours=3)


@_with_fake
def test_cached_call_makes_no_useless_requests(ex):
    data.fetch_klines("BTCUSDT", "1h", months=1)
    ex.now += 5 * 60_000            # 5 minutos después: el inicio pedido cae dentro de la 1ª vela
    ex.requests = 0
    data.fetch_klines("BTCUSDT", "1h", months=1)
    assert ex.requests == 1         # solo la cola (velas nuevas), nada por delante


@_with_fake
def test_only_closed_candles(ex):
    df = data.fetch_klines("BTCUSDT", "1h", months=1)
    now_ts = pd.Timestamp(ex.now, unit="ms", tz="UTC")
    assert (df["close_time"] < now_ts).all()
    assert not df.index.duplicated().any()


def test_drop_untradable_candles():
    import time as _t
    idx = pd.date_range("2025-01-01", periods=6, freq="4h", tz="UTC")
    df = pd.DataFrame({"close": [1, 2, 3, 4, 4, 4.0], "volume": [5, 0, 7, 8, 0, 0]}, index=idx)
    delist_ms = int(idx[4].value // 1_000_000)
    orig = data._info_mem
    data._info_mem = {"_fetched": _t.time(), "symbols": [
        {"symbol": "DEADUSDT", "status": "SETTLING", "deliveryDate": delist_ms},
        {"symbol": "LIVEUSDT", "status": "TRADING", "deliveryDate": 4133404800000}]}
    try:
        dead = data.drop_untradable(df.assign(volume=[5, 0, 7, 8, 9, 9]), "DEADUSDT")
        assert list(dead.index) == [idx[0], idx[2], idx[3]]        # sin volumen 0 ni post-deslistado
        live = data.drop_untradable(df, "LIVEUSDT")
        assert list(live.index) == [idx[0], idx[2], idx[3]]        # solo quita volumen 0
    finally:
        data._info_mem = orig


if __name__ == "__main__":
    import traceback
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = 0
    for fn in fns:
        try:
            fn(); print(f"PASS {fn.__name__}"); passed += 1
        except Exception:
            print(f"FAIL {fn.__name__}"); traceback.print_exc()
    print(f"\n{passed}/{len(fns)} tests OK")
