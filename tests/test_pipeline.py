"""Tests end-to-end del pipeline (sin red): snapshot sintético -> tarjeta."""
import json
from decimal import Decimal

from helpers import FakeJev, FakeMuse, app_config, find_snapshot, run_module

from analizador.config import AppConfig
from analizador.metrics import NullLog
from analizador.pipeline import Analyzer

CONFIRM_BUY = {"compra": 0.70, "venta": 0.10, "esperar": 0.20}
CONFIRM_SELL = {"compra": 0.10, "venta": 0.70, "esperar": 0.20}
WEAK = {"compra": 0.40, "venta": 0.20, "esperar": 0.40}


def _analyzer(jev=None, muse=None, cfg=None, snap=None):
    snap = snap or find_snapshot("LONG")
    return Analyzer(cfg or AppConfig(), jev=jev or FakeJev(CONFIRM_BUY),
                    muse=muse if muse is not None else FakeMuse(),
                    fetch=lambda sym, cfg, with_book=True: snap, log=NullLog()), snap


def test_entry_when_jev_and_muse_confirm():
    muse = FakeMuse("confirma")
    a, snap = _analyzer(muse=muse)
    c = a.analyze("testusdt")
    assert c.direction == "compra" and c.probability == 0.70
    assert c.plan is not None and c.plan["operable"]
    budget = Decimal("10000") * Decimal("1.0") / 100           # perfil moderado
    assert c.plan["loss_at_sl"] <= budget
    assert c.plan["sl"] < c.plan["entry"] < c.plan["tp1"]
    assert muse.calls == 1 and c.usage["muse_calls"] == 1
    assert c.context["verdict"] == "confirma"
    for stage in ("datos", "estrategia", "features", "jev", "muse", "riesgo", "total"):
        assert stage in c.timings_ms, stage
    json.dumps(c.to_dict())                                     # serializable para la UI
    assert "NO-GO" in c.notice                 # aviso fijo por defecto


def test_notice_can_be_disabled():
    a, _ = _analyzer(cfg=app_config(ui={"strategy_notice": {"momentum_4h": ""}}))
    assert a.analyze("TESTUSDT").notice == ""


def test_short_entry():
    a, _ = _analyzer(jev=FakeJev(CONFIRM_SELL), snap=find_snapshot("SHORT"))
    c = a.analyze("TESTUSDT")
    assert c.direction == "venta"
    assert c.plan["sl"] > c.plan["entry"] > c.plan["tp1"]


def test_jev_below_threshold_waits_and_skips_muse():
    muse = FakeMuse()
    a, _ = _analyzer(jev=FakeJev(WEAK), muse=muse)
    c = a.analyze("TESTUSDT")
    assert c.direction == "esperar" and c.plan is None
    assert c.discarded_setup is not None
    assert muse.calls == 0                                      # sin entrada -> sin tokens
    assert any("Jev no confirma" in r for r in c.reasons)


def test_muse_veto():
    a, _ = _analyzer(muse=FakeMuse("veta"))
    c = a.analyze("TESTUSDT")
    assert c.direction == "esperar" and c.plan is None
    assert c.probability == CONFIRM_BUY["esperar"]


def test_muse_downgrade():
    a, _ = _analyzer(muse=FakeMuse("rebaja"))
    c = a.analyze("TESTUSDT")
    assert c.direction == "compra"
    assert abs(c.probability - 0.70 * 0.85) < 1e-9             # nunca sube, solo baja
    a, _ = _analyzer(jev=FakeJev({"compra": 0.60, "venta": 0.1, "esperar": 0.3}),
                     muse=FakeMuse("rebaja"))
    assert a.analyze("TESTUSDT").direction == "esperar"        # 0.60*0.85 < 0.55


def test_muse_failure_still_gives_card():
    a, _ = _analyzer(muse=FakeMuse(error=RuntimeError("timeout")))
    c = a.analyze("TESTUSDT")
    assert c.direction == "compra"
    assert any("Sin revisión de contexto" in w for w in c.warnings)


def test_no_signal():
    jev, muse = FakeJev(CONFIRM_BUY), FakeMuse()
    a, _ = _analyzer(jev=jev, muse=muse, snap=find_snapshot(None))
    c = a.analyze("TESTUSDT")
    assert c.direction == "esperar" and c.plan is None and c.strategy_score is None
    assert c.reasons[0].startswith("Estrategia sin entrada")
    assert muse.calls == 0 and jev.calls == 1


def test_skip_jev_without_signal_saves_call():
    jev = FakeJev(CONFIRM_BUY)
    cfg = app_config(jev={"skip_without_signal": True})
    a, _ = _analyzer(jev=jev, cfg=cfg, snap=find_snapshot(None))
    c = a.analyze("TESTUSDT")
    assert jev.calls == 0 and c.probs == {} and c.usage["jev_calls"] == 0


def test_stubs_end_to_end():
    # Con los stubs reales (sin fakes) el flujo completo funciona en ambas direcciones
    for direction in ("LONG", "SHORT", None):
        snap = find_snapshot(direction)
        a = Analyzer(AppConfig(), fetch=lambda s, c, with_book=True: snap, log=NullLog())
        c = a.analyze("TESTUSDT")
        assert c.versions["jev"] == "stub-1"
        assert c.direction in ("compra", "venta", "esperar")
        json.dumps(c.to_dict())


def test_unknown_profile():
    a, _ = _analyzer()
    try:
        a.analyze("TESTUSDT", profile="kamikaze")
    except ValueError:
        return
    raise AssertionError("se esperaba ValueError")


def test_scan_ranks_and_limits_muse():
    snaps = {"AUSDT": find_snapshot("LONG", seed=0, symbol="AUSDT"),
             "BUSDT": find_snapshot(None, seed=1, symbol="BUSDT"),
             "CUSDT": find_snapshot("LONG", seed=2, symbol="CUSDT")}
    muse = FakeMuse()
    cfg = app_config(muse={"scan_top_n": 1})
    a = Analyzer(cfg, jev=FakeJev(CONFIRM_BUY), muse=muse,
                 fetch=lambda sym, c, with_book=True: snaps[sym], log=NullLog())
    cards = a.scan(symbols=list(snaps))
    assert {c.symbol for c in cards} == {"AUSDT", "CUSDT"}     # B no tiene setup
    assert all(c.direction == "compra" for c in cards)
    assert muse.calls == 1                                      # solo el top 1


if __name__ == "__main__":
    run_module(globals())
