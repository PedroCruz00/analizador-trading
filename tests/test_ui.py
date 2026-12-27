"""Smoke test del servidor local (sin red externa)."""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from helpers import FakeJev, FakeMuse, find_snapshot, run_module

from analizador.config import AppConfig
from analizador.metrics import NullLog
from analizador.pipeline import Analyzer
from analizador.ui.server import make_handler


def _server():
    snap = find_snapshot("LONG")
    quiet = find_snapshot(None)
    a = Analyzer(AppConfig(), jev=FakeJev({"compra": 0.7, "venta": 0.1, "esperar": 0.2}),
                 muse=FakeMuse(), fetch=lambda s, c, with_book=True: quiet if s == "QUIETUSDT" else snap,
                 log=NullLog())
    original_scan = a.scan
    a.scan = lambda profile=None, symbols=None: original_scan(profile, ["TESTUSDT", "QUIETUSDT"])
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(a))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _post(url, body, headers=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_ui_end_to_end():
    srv, base = _server()
    try:
        with urllib.request.urlopen(base + "/") as r:
            assert r.status == 200 and b"Analizar" in r.read()
        with urllib.request.urlopen(base + "/api/options") as r:
            opts = json.loads(r.read())
        assert "moderado" in opts["profiles"] and "BTCUSDT" in opts["pairs"]

        status, card = _post(base + "/api/analyze", {"symbol": "testusdt", "profile": "conservador"})
        assert status == 200, card
        assert card["direction"] == "compra" and card["profile"] == "conservador"
        assert card["plan"]["qty"] > 0 and "disclaimer" in card

        status, err = _post(base + "/api/analyze", {"symbol": "../etc"})
        assert status == 400

        status, err = _post(base + "/api/analyze", {"symbol": "BTCUSDT"},
                            headers={"Origin": "https://web-ajena.example"})
        assert status == 403
    finally:
        srv.shutdown()


def test_scan_returns_cards_and_stats():
    srv, base = _server()
    try:
        status, data = _post(base + "/api/scan", {"profile": "moderado"})
        assert status == 200 and set(data) == {"cards", "stats"}
        assert data["stats"]["analizados"] == 2 and data["stats"]["con_senal"] == 1
    finally:
        srv.shutdown()


if __name__ == "__main__":
    run_module(globals())
