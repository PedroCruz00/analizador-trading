"""Diario de posiciones y capa de cartera (sin red)."""
import dataclasses
import json
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from helpers import FakeJev, FakeMuse, find_snapshot, run_module

from analizador.config import AppConfig, PortfolioConfig
from analizador.journal import Journal, realized, risk_usdt
from analizador.metrics import NullLog
from analizador.pipeline import Analyzer
from analizador.portfolio import check
from analizador.ui.server import make_handler

FEE = 0.0007
P = PortfolioConfig(enabled=True)          # 3 posiciones, 2 por dirección, 3 % de riesgo total


def _journal():
    return Journal(Path(tempfile.mkdtemp()) / "posiciones.jsonl", FEE)


def _raises(fn, fragment):
    try:
        fn()
    except ValueError as e:
        assert fragment in str(e), str(e)
        return
    raise AssertionError("se esperaba ValueError")


# --------------------------------- diario ---------------------------------
def test_journal_open_close_and_r():
    j = _journal()
    pos = j.open("btcusdt", "compra", entry=100.0, sl=95.0, qty=2.0, tp1=105.0)
    assert pos["symbol"] == "BTCUSDT" and abs(pos["risk_usdt"] - risk_usdt(100, 95, 2, FEE)) < 1e-12
    assert len(j.open_positions()) == 1
    closed = j.close(pos["id"], 95.0)                               # salta el SL exacto
    assert abs(closed["R"] + 1.0) < 1e-9                            # pérdida en SL = -1 R con comisiones
    assert not j.open_positions() and j.summary()["cerradas"] == 1
    # Estado reconstruido desde el archivo (otra instancia)
    assert Journal(j.path, FEE).closed_positions()[0]["exit_price"] == 95.0


def test_journal_short_r_and_validations():
    pos = {"direction": "venta", "entry": 100.0, "qty": 1.0, "risk_usdt": risk_usdt(100, 105, 1, FEE)}
    assert realized(pos, 90.0, FEE)["R"] > 1.8                      # corto que gana 2 R brutos
    j = _journal()
    _raises(lambda: j.open("X", "compra", 100, 101, 1), "stop")
    _raises(lambda: j.open("X", "lateral", 100, 99, 1), "direction")
    j.open("X", "compra", 100, 99, 1)
    _raises(lambda: j.open("X", "compra", 100, 99, 1), "Ya hay")
    _raises(lambda: j.close("inexistente", 100), "No hay posición")


# --------------------------------- reglas ---------------------------------
def _pos(sym, side, risk):
    return {"symbol": sym, "direction": side, "risk_usdt": risk}


def test_portfolio_rules():
    cap = 10_000                                                    # presupuesto 3 % = 300 USDT
    assert check("A", "compra", 100, [], P, cap)["escala"] == 1.0
    assert "ya tienes" in check("A", "compra", 100, [_pos("A", "venta", 50)], P, cap)["motivo"]
    two_short = [_pos("A", "venta", 100), _pos("B", "venta", 100)]
    assert not check("C", "venta", 100, two_short, P, cap)["permitido"]          # máx. 2 por dirección
    assert check("C", "compra", 100, two_short, P, cap)["permitido"]             # la otra dirección sí
    full = two_short + [_pos("C", "compra", 50)]
    assert "cartera llena" in check("D", "compra", 10, full, P, cap)["motivo"]
    spent = [_pos("A", "venta", 300)]
    assert "agotado" in check("B", "compra", 10, spent, P, cap)["motivo"]
    partial = check("B", "compra", 100, [_pos("A", "venta", 250)], P, cap)       # quedan 50 de 100
    assert partial["permitido"] and abs(partial["escala"] - 0.5) < 1e-12
    strict = dataclasses.replace(P, reducir_para_encajar=False)
    assert not check("B", "compra", 100, [_pos("A", "venta", 250)], strict, cap)["permitido"]


# ------------------------------ en la tarjeta ------------------------------
def _cfg():
    base = AppConfig()
    return dataclasses.replace(base, cartera=dataclasses.replace(base.cartera, enabled=True))


def _analyzer(journal, muse=None, snaps=None):
    snap = find_snapshot("LONG")
    fetch = (lambda s, c, with_book=True: snaps[s]) if snaps else (lambda s, c, with_book=True: snap)
    return Analyzer(_cfg(), jev=FakeJev({"compra": 0.7, "venta": 0.1, "esperar": 0.2}),
                    muse=muse or FakeMuse(), fetch=fetch, log=NullLog(), journal=journal)


def test_card_respects_full_portfolio_and_skips_muse():
    j = _journal()
    for s in ("A", "B", "C"):
        j.open(s, "venta", 100, 105, 1)
    muse = FakeMuse()
    c = _analyzer(j, muse).analyze("TESTUSDT")
    assert c.direction == "esperar" and c.plan is None and c.discarded_setup is not None
    assert c.cartera["permitido"] is False and "cartera llena" in c.cartera["motivo"]
    assert muse.calls == 0                                          # no se gasta Muse en lo que no cabe


def test_card_scales_down_to_fit_budget():
    j = _journal()
    full_size = _analyzer(_journal()).analyze("TESTUSDT").plan
    # Riesgo abierto de 250 USDT: quedan 50 de los 300 de presupuesto (la operación pide ~100)
    j.open("A", "venta", 100, 105, 250 / (5 + 205 * FEE))
    c = _analyzer(j).analyze("TESTUSDT")
    assert c.direction == "compra" and c.cartera["escala"] < 1
    assert c.plan["loss_at_sl"] <= 50.0 + 1e-6 and c.plan["qty"] < full_size["qty"]
    assert any("tamaño reducido" in w for w in c.warnings)


def test_scan_allocates_slots_by_quality():
    snaps = {s: find_snapshot("LONG", seed=i, symbol=s) for i, s in enumerate(["AUSDT", "BUSDT", "CUSDT"])}
    a = _analyzer(_journal(), snaps=snaps)
    cards = a.scan(symbols=list(snaps))
    entries = [c for c in cards if c.direction != "esperar"]
    blocked = [c for c in cards if c.cartera and c.cartera["permitido"] is False]
    assert len(entries) == 2 and len(blocked) == 1                  # 3 compras, máximo 2 por dirección
    assert "compra" in blocked[0].cartera["motivo"]


# ------------------------------- servidor ---------------------------------
def test_server_journal_endpoints():
    j = _journal()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(_analyzer(j)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    try:
        st, d = post("/api/posiciones/abrir", {"symbol": "ETHUSDT", "direction": "venta",
                                              "entry": 3000, "sl": 3100, "qty": 0.5, "tp1": 2900})
        assert st == 200 and d["cartera"]["posiciones_abiertas"] == 1
        st, d = post("/api/posiciones/abrir", {"symbol": "X", "direction": "compra", "entry": 1, "sl": 2, "qty": 1})
        assert st == 400                                            # stop en el lado equivocado
        pid = d.get("posicion", {}).get("id") if st == 200 else j.open_positions()[0]["id"]
        st, d = post("/api/posiciones/cerrar", {"id": pid, "exit_price": 2900})
        assert st == 200 and d["posicion"]["R"] > 0.9 and d["resumen"]["cerradas"] == 1
        with urllib.request.urlopen(base + "/api/posiciones") as r:
            assert json.loads(r.read())["cartera"]["posiciones_abiertas"] == 0
    finally:
        srv.shutdown()


if __name__ == "__main__":
    run_module(globals())
