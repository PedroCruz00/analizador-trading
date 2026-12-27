"""Registro de análisis (JSONL): tarjeta completa + valores crudos + tiempos + tokens.

Sirve para: medir latencia por capa, vigilar el consumo de tokens de los modelos
y, más adelante, comparar la probabilidad mostrada con lo que pasó después
(calibración real). Nunca contiene claves.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Dict, Optional

from . import paths

SCAN_FILE = "ultimo_escaneo.json"


class AnalysisLog:
    def __init__(self, path: Optional[str] = None, scan_path: Optional[str] = None):
        self.path = path or str(paths.LOG_DIR / "analyses.jsonl")
        self.scan_path = scan_path or str(paths.LOG_DIR / SCAN_FILE)
        self._lock = threading.Lock()

    def append(self, record: Dict) -> None:
        line = json.dumps(record, ensure_ascii=False, default=str)
        with self._lock:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def save_scan(self, state: Dict) -> None:
        """Último escaneo (lo sobrescribe): lo lee la interfaz. Escritura atómica (rename)."""
        tmp = self.scan_path + ".tmp"
        with self._lock:
            os.makedirs(os.path.dirname(self.scan_path), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, default=str)
            os.replace(tmp, self.scan_path)


def load_scan(path: Optional[str] = None) -> Optional[Dict]:
    path = path or str(paths.LOG_DIR / SCAN_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


class NullLog:
    def append(self, record: Dict) -> None:
        pass

    def save_scan(self, state: Dict) -> None:
        pass
