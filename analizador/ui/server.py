"""Servidor local de la interfaz (solo librería estándar).

Rutas:
  GET  /               -> la página (ui/static/index.html)
  GET  /api/options    -> pares, perfiles y modos para rellenar los selectores
  POST /api/analyze    -> {"symbol", "profile"} -> tarjeta
  POST /api/scan       -> {"profile"} -> {"cards": [...], "stats": {...}}
  GET  /api/ultimo_escaneo     -> último escaneo (del scanner en segundo plano o del botón)
  GET  /api/posiciones          -> diario: abiertas, últimas cerradas, resumen y estado de cartera
  POST /api/posiciones/abrir    -> registra una posición que TÚ abriste a mano
  POST /api/posiciones/cerrar   -> {"id", "exit_price"} registra el cierre y su R real
Solo escucha en localhost y rechaza peticiones con Origin ajeno. No hay ninguna
ruta que opere: la API solo analiza.
"""
from __future__ import annotations

import json
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

from .. import paths
from ..data import binance
from ..data.binance import _INTERVAL_MS, DataError
from ..metrics import load_scan
from ..pipeline import Analyzer
from ..portfolio import check as portfolio_check

MAX_BODY = 4096


def make_handler(analyzer: Analyzer):
    cfg = analyzer.cfg
    index_html = (paths.STATIC_DIR / "index.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        server_version = "analizador"

        def log_message(self, fmt, *args):  # silencio: el log útil va a metrics
            pass

        def _send(self, status: int, body: bytes, ctype: str = "application/json"):
            self.send_response(status)
            self.send_header("Content-Type", f"{ctype}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj):
            self._send(status, json.dumps(obj, ensure_ascii=False).encode())

        def _same_origin(self) -> bool:
            origin = self.headers.get("Origin")
            if origin is None:
                return True
            host = self.headers.get("Host", "")
            return origin in (f"http://{host}",)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                return self._send(200, index_html, "text/html")
            if self.path == "/api/options":
                s = cfg.strategy
                return self._json(200, {
                    "pairs": _pairs(),
                    "profiles": {k: vars(v) for k, v in cfg.riesgo.profiles.items()},
                    "default_profile": cfg.riesgo.default_profile,
                    "capital_usdt": cfg.riesgo.capital_usdt,
                    "timeframe": s.signal_tf,
                    "tf_ms": _INTERVAL_MS.get(s.signal_tf),
                    "ventana_min": (cfg.ejecucion.max_minutos_desde_cierre
                                    if cfg.ejecucion.enabled else None),
                    "strategy": cfg.estrategia_activa,
                    "modes": {"jev": f"{cfg.jev.mode} ({cfg.jev.role})",
                              "muse": cfg.muse.mode if cfg.muse.enabled
                              else "desactivado"},
                })
            if self.path == "/api/posiciones":
                return self._json(200, _positions_payload())
            if self.path == "/api/ultimo_escaneo":
                return self._json(200, load_scan(getattr(analyzer.log, "scan_path", None)) or {})
            self._json(404, {"error": "no encontrado"})

        def do_POST(self):
            if not self._same_origin():
                return self._json(403, {"error": "origen no permitido"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > MAX_BODY:
                    return self._json(413, {"error": "petición demasiado grande"})
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._json(400, {"error": "JSON inválido"})
            if self.path.startswith("/api/posiciones/"):
                return self._positions_post(body)
            profile: Optional[str] = body.get("profile") or None
            try:
                if self.path == "/api/analyze":
                    symbol = str(body.get("symbol", "")).strip().upper()
                    if not symbol.isalnum() or len(symbol) > 20:
                        return self._json(400, {"error": "par inválido"})
                    return self._json(200, analyzer.analyze(symbol, profile).to_dict())
                if self.path == "/api/scan":
                    cards = analyzer.scan(profile)
                    return self._json(200, {"cards": [c.to_dict() for c in cards],
                                            "stats": getattr(analyzer, "last_scan_stats", {})})
            except DataError as e:
                return self._json(HTTPStatus.BAD_GATEWAY, {"error": str(e)})
            except ValueError as e:
                return self._json(400, {"error": str(e)})
            except Exception as e:  # noqa: BLE001 - mostrar el error, no tumbar el servidor
                return self._json(500, {"error": f"error interno: {e}"})
            self._json(404, {"error": "no encontrado"})

        def _positions_post(self, body):
            journal = analyzer.journal
            if journal is None:
                return self._json(400, {"error": "la cartera está desactivada en config.yaml"})
            try:
                if self.path == "/api/posiciones/abrir":
                    meta = {k: body.get(k) for k in ("model_score", "candle_time", "profile")
                            if body.get(k) is not None}
                    pos = journal.open(str(body.get("symbol", "")), str(body.get("direction", "")),
                                       float(body["entry"]), float(body["sl"]), float(body["qty"]),
                                       float(body["tp1"]) if body.get("tp1") else None, meta)
                    return self._json(200, {"posicion": pos, **_positions_payload()})
                if self.path == "/api/posiciones/cerrar":
                    pos = journal.close(str(body.get("id", "")), float(body["exit_price"]),
                                        str(body.get("motivo", ""))[:200])
                    return self._json(200, {"posicion": pos, **_positions_payload()})
            except (KeyError, TypeError, ValueError) as e:
                return self._json(400, {"error": str(e) or "datos inválidos"})
            return self._json(404, {"error": "no encontrado"})

    pairs_cache = {}

    def _pairs():
        """Sugerencias del campo Par: el universo del scanner (prioritarios primero). Si Binance
        no responde, los prioritarios. El campo admite cualquier par aunque no esté en la lista."""
        if "v" not in pairs_cache:
            try:
                pairs_cache["v"] = binance.get_universe(cfg.strategy, limit=cfg.datos.scan_universe_limit)
            except DataError:
                return list(cfg.strategy.priority_pairs)
        return pairs_cache["v"]

    def _positions_payload():
        journal = analyzer.journal
        if journal is None:
            return {"activa": False}
        open_pos = journal.open_positions()
        state = portfolio_check("__estado__", "compra", 0.0, open_pos, cfg.cartera,
                                cfg.riesgo.capital_usdt)
        return {"activa": True, "abiertas": open_pos,
                "cerradas": sorted(journal.closed_positions(), key=lambda p: p["closed_at"])[-20:],
                "resumen": journal.summary(),
                "cartera": {k: state[k] for k in ("posiciones_abiertas", "max_posiciones",
                                                  "riesgo_abierto_pct", "riesgo_max_pct",
                                                  "riesgo_restante_pct")}}

    return Handler


def serve(analyzer: Analyzer, open_browser: Optional[bool] = None) -> None:
    ui = analyzer.cfg.ui
    server = None
    for port in range(ui.port, ui.port + 10):   # si el puerto está ocupado, prueba el siguiente
        try:
            server = ThreadingHTTPServer((ui.host, port), make_handler(analyzer))
            break
        except OSError:
            continue
    if server is None:
        raise SystemExit(f"No hay puertos libres entre {ui.port} y {ui.port + 9}")
    url = f"http://{ui.host}:{server.server_address[1]}/"
    print(f"Analizador en {url}  (Ctrl+C para salir)")
    if ui.open_browser if open_browser is None else open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
