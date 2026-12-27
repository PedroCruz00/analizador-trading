"""POST JSON a las APIs de modelos, con reintentos y errores legibles (sin exponer la clave)."""
from __future__ import annotations

import threading
import time
from typing import Dict

import requests

RETRY_STATUSES = (429, 500, 502, 503, 529)
_local = threading.local()


class ModelAPIError(RuntimeError):
    pass


def _session() -> requests.Session:
    s = getattr(_local, "session", None)
    if s is None:
        s = _local.session = requests.Session()
    return s


def post_json(url: str, api_key: str, body: Dict, timeout: float, retries: int,
              service: str) -> Dict:
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    for attempt in range(retries + 1):
        last = attempt == retries
        try:
            r = _session().post(url, json=body, headers=headers, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError) as e:
            if not last:
                time.sleep(min(2 ** attempt, 8))
                continue
            raise ModelAPIError(f"{service}: sin respuesta ({type(e).__name__})") from None
        if r.status_code in RETRY_STATUSES and not last:
            wait = r.headers.get("Retry-After")
            time.sleep(min(float(wait) if wait else 2 ** attempt, 10))
            continue
        if r.status_code == 401:
            raise ModelAPIError(f"{service}: clave inválida o ausente (401)")
        if r.status_code >= 400:
            raise ModelAPIError(f"{service}: HTTP {r.status_code}: {r.text[:300]}")
        try:
            return r.json()
        except ValueError:
            raise ModelAPIError(f"{service}: respuesta no es JSON") from None
    raise ModelAPIError(f"{service}: agotados los reintentos")
