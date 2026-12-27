"""Rutas del proyecto en un único sitio.

En desarrollo todo cuelga de la raíz del repo. Al empaquetar como ejecutable,
basta con cambiar este módulo (p. ej. a la carpeta de usuario) y el resto del
código no se entera.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yaml"
LOCAL_CONFIG_PATH = ROOT / "config.local.yaml"   # ajustes de esta máquina, fuera del repo
CACHE_DIR = ROOT / "cache"
LOG_DIR = ROOT / "logs"
MODELS_DIR = ROOT / "modelos"
STATIC_DIR = Path(__file__).resolve().parent / "ui" / "static"
