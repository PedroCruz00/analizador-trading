"""Claves de API: solo desde variables de entorno o el archivo local `.env`.

Nunca se leen de config.yaml ni se escriben en logs, tarjetas o mensajes de error.
`.env` (formato CLAVE=valor, una por línea, # para comentarios) no sobrescribe
variables ya definidas en el entorno.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from . import paths


class MissingKeyError(RuntimeError):
    pass


def load_dotenv(path: Optional[Path] = None) -> None:
    path = path or (paths.ROOT / ".env")
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value:
            os.environ.setdefault(key, value)


# Nombres antiguos que se propusieron al principio del proyecto: se siguen aceptando
ALIASES = {"TYPESAFE_API_KEY": ("JEV_API_KEY",), "MODEL_API_KEY": ("MUSE_API_KEY",)}


def require_key(name: str, service: str) -> str:
    load_dotenv()
    for candidate in (name, *ALIASES.get(name, ())):
        value = os.environ.get(candidate, "").strip()
        if value:
            return value
    alias = f" (o {', '.join(ALIASES[name])})" if name in ALIASES else ""
    raise MissingKeyError(f"Falta {name}{alias} para {service}: añádela a .env en la carpeta del "
                          f"proyecto (ver .env.example) o como variable de entorno.")
