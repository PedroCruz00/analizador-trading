"""Copia local diaria de los registros que no se pueden regenerar.

El forward test vive en logs/analyses.jsonl: si ese archivo se borra o se corrompe, se pierden
semanas de prueba. El scanner llama a `daily` tras cada escaneo: copia cada archivo de
config.respaldo a <carpeta>/<AAAA-MM-DD>/ una vez al día y borra las carpetas más antiguas
que `conservar_dias`. Solo local: ningún servicio externo.
"""
from __future__ import annotations

import shutil
from datetime import date, timedelta
from pathlib import Path
from typing import List, Optional

from .config import BackupConfig


def daily(root: Path, bcfg: BackupConfig, today: Optional[date] = None) -> List[Path]:
    """Devuelve las copias hechas (vacío si hoy ya estaba hecho o está desactivado)."""
    if not bcfg.enabled:
        return []
    today = today or date.today()
    base = Path(bcfg.carpeta)
    base = base if base.is_absolute() else root / base
    dest = base / today.isoformat()
    made: List[Path] = []
    if not dest.exists():
        tmp = base / f".{today.isoformat()}.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        for rel in bcfg.archivos:
            src = root / rel
            if src.exists():
                shutil.copy2(src, tmp / src.name)
                made.append(dest / src.name)
        tmp.rename(dest)            # la carpeta del día solo aparece completa
    limit = today - timedelta(days=bcfg.conservar_dias)
    for old in base.iterdir():
        try:
            if date.fromisoformat(old.name) < limit:
                shutil.rmtree(old)
        except ValueError:          # no es una carpeta de respaldo: no se toca
            continue
    return made
