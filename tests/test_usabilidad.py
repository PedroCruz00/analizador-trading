"""Mejoras de uso (2026-10-25): señal repetida, tamaño por perfil, último escaneo y respaldo."""
import json
import tempfile
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from helpers import FakeJev, FakeMuse, app_config, find_snapshot, run_module

from analizador.backtest import open_trade_signal, run_portfolio
from analizador.config import AppConfig, BackupConfig
from analizador.metrics import AnalysisLog, NullLog, load_scan
from analizador.pipeline import Analyzer
from analizador.respaldo import daily
from analizador.strategy_base import Evaluation

CFG = AppConfig().estrategias["momentum_4h"].copy_with(signal_window=10)   # timeout 12


class _Fixed:
    """Estrategia falsa: señal LONG en las filas indicadas, SL/TP a ±5 del cierre."""
    def __init__(self, rows):
        self.rows = set(rows)

    def evaluate_at(self, prepared, t, cfg, stop_early=True):
        ev = Evaluation(price=100.0)
        if t in self.rows:
            ev.signal = {"direction": "LONG", "price": 100.0, "sl": 95.0, "tp1": 105.0, "tp2": 105.0,
                         "rr": 1.0, "score": None, "atr": 3.0, "cost_r": 0.0}
        return ev


def _flat(n=200, spike_at=None):
    """Precio quieto en 100 (no toca SL ni TP); `spike_at`: una vela que toca el stop."""
    df = pd.DataFrame({"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0},
                      index=pd.date_range("2026-01-01", periods=n, freq="4h", tz="UTC"))
    if spike_at is not None:
        df.iloc[spike_at, df.columns.get_loc("low")] = 94.0
    return df


def test_repeated_signal_while_previous_trade_open():
    # Señal en 100 (entra en 101, timeout hasta 112): en 105 esa operación sigue abierta
    assert open_trade_signal(_Fixed([100, 105]), _flat(), 105, CFG, 3) == 100
    # En 120 ya cerró por timeout: el par está libre
    assert open_trade_signal(_Fixed([100, 120]), _flat(), 120, CFG, 3) is None
    # Si salta el stop en 103, en 105 el par está libre
    assert open_trade_signal(_Fixed([100, 105]), _flat(spike_at=103), 105, CFG, 3) is None
    # Señales seguidas: la de 101-104 no abren (bloqueadas por la de 100) y la de 100 sigue abierta
    assert open_trade_signal(_Fixed(range(100, 106)), _flat(), 105, CFG, 3) == 100
    # Sin señales previas
    assert open_trade_signal(_Fixed([105]), _flat(), 105, CFG, 3) is None


def test_portfolio_does_not_free_pair_during_exit_bar():
    # Fallo 2026-10-25: la anterior cerraba DURANTE la vela de entrada de la nueva (exit_time ==
    # entry_time) y el par se liberaba: eso no se sabe al entrar (miraba el futuro).
    h = lambda k: pd.Timestamp("2026-01-01", tz="UTC") + pd.Timedelta(hours=4 * k)  # noqa: E731
    cfg = CFG.copy_with(max_concurrent=100, max_per_symbol=1)
    tr = lambda e, x: {"symbol": "A", "entry_time": h(e), "exit_time": h(x), "score": None, "R": 1.0}  # noqa: E731
    assert len(run_portfolio([tr(0, 3), tr(3, 5)], cfg)) == 1          # cierra durante la vela 3
    assert len(run_portfolio([tr(0, 2), tr(3, 5)], cfg)) == 2          # la vela 2 ya cerró


def test_card_lists_size_per_profile():
    snap = find_snapshot("LONG")
    a = Analyzer(AppConfig(), jev=FakeJev({"compra": 0.7, "venta": 0.1, "esperar": 0.2}),
                 muse=FakeMuse(), fetch=lambda s, c, with_book=True: snap, log=NullLog())
    c = a.analyze("TESTUSDT", profile="conservador").to_dict()
    perf = c["perfiles"]
    assert set(perf) == {"conservador", "moderado", "agresivo"}
    # Misma operación: el riesgo escala con el perfil y el plan mostrado es el del perfil elegido
    assert perf["conservador"]["loss_at_sl"] < perf["moderado"]["loss_at_sl"] < perf["agresivo"]["loss_at_sl"]
    assert abs(perf["conservador"]["qty"] - c["plan"]["qty"]) < 1e-12
    assert perf["agresivo"]["loss_at_sl"] <= 10_000 * 0.02
    json.dumps(c)


def test_scan_saves_last_state():
    snaps = {"AUSDT": find_snapshot("LONG", seed=0, symbol="AUSDT"),
             "BUSDT": find_snapshot(None, seed=1, symbol="BUSDT")}
    with tempfile.TemporaryDirectory() as d:
        log = AnalysisLog(str(Path(d) / "a.jsonl"), str(Path(d) / "scan.json"))
        a = Analyzer(app_config(), jev=FakeJev({"compra": 0.7, "venta": 0.1, "esperar": 0.2}),
                     muse=FakeMuse(), fetch=lambda sym, c, with_book=True: snaps[sym], log=log)
        a.scan(symbols=list(snaps))
        state = load_scan(log.scan_path)
        assert state["stats"]["analizados"] == 2 and state["stats"]["con_senal"] == 1
        assert [c["symbol"] for c in state["cards"]] == ["AUSDT"]
        assert "senal_repetida" in state["cards"][0] and state["strategy"] == "momentum_4h"
    assert load_scan("/no/existe.json") is None


def test_daily_backup_once_per_day_and_prunes():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "logs").mkdir()
        (root / "logs" / "analyses.jsonl").write_text("{}\n")
        b = BackupConfig(enabled=True, carpeta="resp", archivos=["logs/analyses.jsonl", "no/existe.jsonl"],
                         conservar_dias=2)
        made = daily(root, b, date(2026, 10, 25))
        assert [p.name for p in made] == ["analyses.jsonl"]
        assert (root / "resp" / "2026-10-25" / "analyses.jsonl").read_text() == "{}\n"
        assert daily(root, b, date(2026, 10, 25)) == []                    # una vez al día
        (root / "resp" / "notas").mkdir()                                  # ajeno: no se toca
        daily(root, b, date(2026, 10, 28))
        assert not (root / "resp" / "2026-10-25").exists()                 # más de 2 días
        assert (root / "resp" / "2026-10-28").exists() and (root / "resp" / "notas").exists()
        assert daily(root, BackupConfig(enabled=False), date(2026, 10, 29)) == []


def test_shadow_reviews_each_signal_once_without_touching_card():
    from analizador.sombra import Shadow
    from analizador.strategies import get_strategy
    snap = find_snapshot("LONG")
    a = Analyzer(AppConfig(), jev=FakeJev({"compra": 0.7, "venta": 0.1, "esperar": 0.2}),
                 muse=FakeMuse(), fetch=lambda s, c, with_book=True: snap, log=NullLog())
    card = a.analyze("TESTUSDT")
    before = json.dumps(card.to_dict(), sort_keys=True)
    with tempfile.TemporaryDirectory() as d:
        jev, muse = FakeJev({"compra": 0.6, "venta": 0.2, "esperar": 0.2}), FakeMuse("veta")
        cfg = app_config(sombra={"enabled": True, "archivo": "s.jsonl"})
        pos = lambda sym: {"oi_cambio_pct": 12.0, "largos_cortos": 3.4, "taker_compra_venta": 0.95}  # noqa: E731
        seen = []
        muse.review = (lambda orig: lambda req: (seen.append(req), orig(req))[1])(muse.review)
        sh = Shadow(cfg, Path(d), jev=jev, muse=muse, positioning=pos)
        recs = sh.review([card, card], get_strategy("momentum_4h"))
        assert len(recs) == 1 and jev.calls == 1 and muse.calls == 1        # una vez por (par, vela)
        assert recs[0]["muse"]["veredicto"] == "veta" and recs[0]["jev"]["p_lado"] == 0.6
        # Muse recibe el posicionamiento y el racimo; Jev, las categorías de siempre
        cats = seen[0].categories
        assert (cats["oi_24h"], cats["largos_cortos"], cats["presion_taker"]) == \
            ("sube_fuerte", "largos_extremos", "venta")
        assert cats["senales_misma_direccion"] == "aislada" and seen[0].probability is None
        assert "oi_24h" not in jev.last_context["significado_categorias"]
        assert Shadow(cfg, Path(d), jev=jev, muse=muse, positioning=pos).review(
            [card], get_strategy("momentum_4h")) == []
        def down(sym):
            raise RuntimeError("sin red")
        broken = Shadow(app_config(sombra={"enabled": True, "archivo": "b.jsonl"}), Path(d),
                        jev=jev, muse=FakeMuse(error=RuntimeError("caída")), positioning=down)
        rec = broken.review([card], get_strategy("momentum_4h"))[0]
        assert len(rec["errores"]) == 2                                      # registra y sigue
        assert rec["posicionamiento"]["categorias"]["oi_24h"] == "sin_datos"
        assert rec["cadena"] is None                                         # sin Muse no hay cadena
    assert json.dumps(card.to_dict(), sort_keys=True) == before              # la tarjeta no cambia


def test_scanner_wait_uses_wall_clock():
    from analizador.scanner import next_scan_at, wait_until
    step = 4 * 3600
    assert next_scan_at(10 * step + 100, step, 5) == 11 * step + 5
    assert next_scan_at(11 * step, step, 5) == 12 * step + 5           # justo en el cierre: el siguiente
    # El reloj de pared salta (Mac en reposo): la espera termina enseguida, sin dormir de más
    now = {"t": 0.0}
    slept = []
    def sleeper(s):
        slept.append(s)
        now["t"] += s + (5000 if len(slept) == 1 else 0)               # 1er tramo: reposo de 5000 s
    wait_until(1000.0, 30.0, clock=lambda: now["t"], sleeper=sleeper)
    assert slept == [30.0] and now["t"] >= 1000.0
    wait_until(now["t"] - 1, 30.0, clock=lambda: now["t"], sleeper=sleeper)   # ya pasó: no duerme
    assert len(slept) == 1


def test_chain_muse_factors_feed_jev_and_cap_keeps_positioning():
    import dataclasses
    from analizador.jev import CachedJev
    from analizador.jev.stub import StubJev
    from analizador.muse import MuseReview
    from analizador.sombra import Shadow
    from analizador.strategies import get_strategy

    class MuseWithFactors(FakeMuse):
        def review(self, req):
            self.calls += 1
            self.last = req
            return MuseReview(verdict="confirma", regime="tendencia", note="n", risks=(),
                              model_version="fake-muse", prompt_version="5", prob=0.53,
                              factors={"saturacion": "no", "agotamiento": "no", "btc": "a_favor",
                                       "flujo": "a_favor"})

    cards = [dataclasses.replace(find_snapshot_card(), symbol=s) for s in ("AUSDT", "BUSDT", "CUSDT")]
    pos_calls = []
    def pos(sym):
        pos_calls.append(sym)
        return {"oi_cambio_pct": 1.0, "largos_cortos": 1.5, "taker_compra_venta": 1.0}
    jev, muse = CachedJev(StubJev(), 16), MuseWithFactors()
    with tempfile.TemporaryDirectory() as d:
        cfg = app_config(sombra={"enabled": True, "archivo": "s.jsonl", "max_senales_por_escaneo": 2})
        recs = Shadow(cfg, Path(d), jev=jev, muse=muse, positioning=pos).review(
            cards, get_strategy("momentum_4h"))
    assert len(recs) == 3 and pos_calls == ["AUSDT", "BUSDT", "CUSDT"]     # posicionamiento: todas
    assert [r["revisada"] for r in recs] == [True, True, False] and muse.calls == 2   # modelos: tope
    assert recs[2]["muse"] is None and recs[2]["cadena"] is None and recs[2]["posicionamiento"]["crudo"]
    assert recs[0]["muse"]["factores"]["flujo"] == "a_favor"
    ch = recs[0]["cadena"]
    assert ch["p"] > 0.5 and abs(ch["confianza"] - abs(2 * ch["p"] - 1)) < 1e-3   # factores a favor
    assert recs[0]["posicionamiento"]["categorias"]["senales_misma_direccion"] == "pocas"   # 3 a la vez
    off = app_config(sombra={"enabled": True, "archivo": "t.jsonl", "cadena": False})
    with tempfile.TemporaryDirectory() as d:
        r = Shadow(off, Path(d), jev=jev, muse=MuseWithFactors(), positioning=pos).review(
            cards[:1], get_strategy("momentum_4h"))
    assert r[0]["cadena"] is None


def find_snapshot_card():
    snap = find_snapshot("LONG")
    a = Analyzer(AppConfig(), jev=FakeJev({"compra": 0.7, "venta": 0.1, "esperar": 0.2}),
                 muse=FakeMuse(), fetch=lambda s, c, with_book=True: snap, log=NullLog())
    return a.analyze("TESTUSDT")


if __name__ == "__main__":
    run_module(globals())
