"""Archivo de posicionamiento (2026-11-13): incremental, sin mirar el futuro, sin red."""
import os
import tempfile
from pathlib import Path

import pandas as pd
from helpers import app_config, run_module

from analizador.data.binance import DataError
from analizador.posicionamiento import COLUMNS, collect, collect_if_due, load

H = 3_600_000
T0 = 1_790_000_000_000 // H * H          # una hora en punto cualquiera


class _FakeBinance:
    """Series horarias de 0 a `upto` (excluido); el taker, fechado al inicio de la hora."""
    def __init__(self, upto, fail=()):
        self.upto, self.fail, self.calls = upto, set(fail), []

    def __call__(self, symbol, endpoint, period, start):
        self.calls.append((symbol, endpoint, start))
        if symbol in self.fail:
            raise DataError(f"{symbol}: sin datos")
        last = self.upto - (H if endpoint == "takerlongshortRatio" else 0)
        return [{"timestamp": t, "sumOpenInterest": "1", "sumOpenInterestValue": str(t // H),
                 "longShortRatio": "2", "longAccount": "0.6", "buyVol": "3", "sellVol": "4"}
                for t in range(start, last + 1, H)]


def _cfg(**kw):
    return app_config(posicionamiento=dict(enabled=True, archivo="pos.parquet",
                                            max_dias_atras=1.0, **kw))


def test_collect_backfills_then_only_fetches_new_rows():
    with tempfile.TemporaryDirectory() as d:
        root, cfg = Path(d), _cfg()
        now = T0 + 24 * H
        fake = _FakeBinance(upto=now)
        r = collect(cfg, root, fetch=fake, universe=["AAAUSDT", "BBBUSDT"], now_ms=now)
        assert r["pares"] == 2 and r["errores"] == []
        df = load(root / "pos.parquet")
        assert list(df.columns) == ["symbol", "time"] + COLUMNS
        assert len(df) == 2 * 25                                           # series alineadas
        assert df[COLUMNS].isna().sum().sum() == 2 * 2    # solo el taker de la 1.ª hora de cada par
        assert {s for _, _, s in fake.calls} == {T0}                       # 1 día atrás

        fake2 = _FakeBinance(upto=now + 3 * H)
        r2 = collect(cfg, root, fetch=fake2, universe=["AAAUSDT", "BBBUSDT"], now_ms=now + 3 * H)
        assert r2["filas_nuevas"] == 2 * 3
        assert {s for _, _, s in fake2.calls} == {now + H, now}            # taker: desde su hora
        assert not load(root / "pos.parquet").duplicated(["symbol", "time"]).any()


def test_taker_is_stamped_at_the_end_of_its_hour():
    # Sin mirar el futuro: el volumen de [t, t+1h) solo se conoce en t+1h.
    with tempfile.TemporaryDirectory() as d:
        now = T0 + 5 * H
        collect(_cfg(), Path(d), fetch=_FakeBinance(upto=now), universe=["AAAUSDT"], now_ms=now)
        df = load(Path(d) / "pos.parquet").set_index("time")
        assert df.index.max() == pd.Timestamp(now, unit="ms", tz="UTC")
        assert pd.isna(df["taker_compra"].iloc[0]) and df["taker_compra"].iloc[1:].notna().all()


def test_one_failing_pair_does_not_stop_the_rest():
    with tempfile.TemporaryDirectory() as d:
        now = T0 + 2 * H
        r = collect(_cfg(), Path(d), fetch=_FakeBinance(upto=now, fail=["MALUSDT"]),
                    universe=["MALUSDT", "AAAUSDT"], now_ms=now)
        assert len(r["errores"]) == 1 and r["errores"][0].startswith("MALUSDT")
        assert set(load(Path(d) / "pos.parquet")["symbol"]) == {"AAAUSDT"}


def test_history_pages_cover_the_whole_range():
    # Binance sin endTime ignora startTime y da los 500 más recientes (visto el 2026-11-13).
    from analizador.data import binance
    now = T0 + 1200 * H

    def fake_get(path, params, **kw):
        end = params.get("endTime", now)
        start = params["startTime"] if "endTime" in params else end - 499 * H
        return [{"timestamp": t} for t in range(start, min(end, now) + 1, H)][-500:]

    old_get, old_now = binance._get, binance._now_ms
    binance._get, binance._now_ms = fake_get, lambda: now
    try:
        rows = binance.fetch_positioning_history("AAAUSDT", "openInterestHist", "1h", T0 - H // 3)
    finally:
        binance._get, binance._now_ms = old_get, old_now
    ts = [r["timestamp"] for r in rows]
    assert ts == list(range(T0, now + 1, H))       # inicio no alineado: sin huecos ni repetidos


def test_collect_if_due_respects_interval_and_switch():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        assert collect_if_due(app_config(), root) is None                  # desactivado por defecto
        p = root / "pos.parquet"
        pd.DataFrame(columns=["symbol", "time"] + COLUMNS).to_parquet(p, index=False)
        os.utime(p, (1_000_000.0, 1_000_000.0))
        assert collect_if_due(_cfg(cada_horas=24.0), root, now_s=1_000_000.0 + 3600) is None


if __name__ == "__main__":
    run_module(globals())
