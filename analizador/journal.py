"""Diario local de posiciones abiertas y cerradas a mano (la herramienta nunca opera).

Formato: un archivo JSONL de eventos que solo se amplía ("abrir" / "cerrar"); el estado se
reconstruye leyéndolo. Así un corte a mitad nunca corrompe el historial, y queda registrado
cómo ejecutaste de verdad frente a lo que proponía la tarjeta.
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

SIDES = ("compra", "venta")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def risk_usdt(entry: float, sl: float, qty: float, fee_per_side: float) -> float:
    """Pérdida si salta el SL, comisiones incluidas (mismo criterio que risk.py)."""
    return qty * (abs(entry - sl) + (entry + sl) * fee_per_side)


def realized(pos: Dict, exit_price: float, fee_per_side: float) -> Dict[str, float]:
    sign = 1.0 if pos["direction"] == "compra" else -1.0
    pnl = sign * (exit_price - pos["entry"]) * pos["qty"] - (pos["entry"] + exit_price) * pos["qty"] * fee_per_side
    r = pnl / pos["risk_usdt"] if pos["risk_usdt"] > 0 else 0.0
    return {"pnl_usdt": pnl, "R": r}


class Journal:
    def __init__(self, path: Path, fee_per_side: float = 0.0007):
        self.path, self.fee = Path(path), fee_per_side
        self._lock = threading.Lock()

    # ---- lectura ----
    def _events(self) -> List[Dict]:
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]

    def _state(self) -> Dict[str, Dict]:
        positions: Dict[str, Dict] = {}
        for ev in self._events():
            if ev["tipo"] == "abrir":
                positions[ev["id"]] = {k: v for k, v in ev.items() if k != "tipo"}
            elif ev["tipo"] == "cerrar" and ev["id"] in positions:
                positions[ev["id"]].update({k: v for k, v in ev.items() if k not in ("tipo", "id")})
        return positions

    def open_positions(self) -> List[Dict]:
        return [p for p in self._state().values() if "closed_at" not in p]

    def closed_positions(self) -> List[Dict]:
        return [p for p in self._state().values() if "closed_at" in p]

    # ---- escritura ----
    def _append(self, event: Dict) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")

    def open(self, symbol: str, direction: str, entry: float, sl: float, qty: float,
             tp1: Optional[float] = None, meta: Optional[Dict] = None) -> Dict:
        if direction not in SIDES:
            raise ValueError("direction debe ser 'compra' o 'venta'")
        if not (entry > 0 and sl > 0 and qty > 0):
            raise ValueError("entrada, stop y cantidad deben ser positivos")
        if (direction == "compra" and sl >= entry) or (direction == "venta" and sl <= entry):
            raise ValueError("el stop debe quedar en contra de la dirección")
        symbol = symbol.upper()
        if any(p["symbol"] == symbol for p in self.open_positions()):
            raise ValueError(f"Ya hay una posición abierta en {symbol}")
        ev = {"tipo": "abrir", "id": uuid.uuid4().hex[:10], "symbol": symbol, "direction": direction,
              "entry": float(entry), "sl": float(sl), "tp1": float(tp1) if tp1 else None,
              "qty": float(qty), "risk_usdt": risk_usdt(entry, sl, qty, self.fee),
              "opened_at": _now(), **(meta or {})}
        self._append(ev)
        return {k: v for k, v in ev.items() if k != "tipo"}

    def close(self, pos_id: str, exit_price: float, motivo: str = "") -> Dict:
        pos = next((p for p in self.open_positions() if p["id"] == pos_id), None)
        if pos is None:
            raise ValueError(f"No hay posición abierta con id {pos_id}")
        if not exit_price > 0:
            raise ValueError("el precio de salida debe ser positivo")
        res = realized(pos, float(exit_price), self.fee)
        ev = {"tipo": "cerrar", "id": pos_id, "exit_price": float(exit_price), "closed_at": _now(),
              "motivo": motivo, **res}
        self._append(ev)
        return {**pos, **{k: v for k, v in ev.items() if k != "tipo"}}

    def summary(self) -> Dict:
        closed = self.closed_positions()
        rs = [p["R"] for p in closed]
        return {"abiertas": len(self.open_positions()), "cerradas": len(closed),
                "R_total": round(sum(rs), 3), "R_medio": round(sum(rs) / len(rs), 3) if rs else None,
                "pnl_usdt": round(sum(p["pnl_usdt"] for p in closed), 2)}
