"""Sellado local del pre-registro (sustituye al commit, sin git ni servicios externos).

  python -m analizador.prereg sellar [--archivo X.md]     # comprueba huecos y guarda el sello
  python -m analizador.prereg verificar [--archivo X.md]  # ¿sigue igual que al sellarlo?

Por defecto, Preregistration.md. Cada documento tiene su propio historial de sellos
(todos en el mismo prereg_sellos.jsonl, distinguidos por nombre de archivo).

Un sello es una línea en `prereg_sellos.jsonl` con la fecha (UTC) y el SHA-256 del
archivo. Si el pre-registro cambia después de sellarlo, `verificar` falla: cualquier
cambio posterior debe ir en el "Registro de cambios" y sellarse de nuevo, quedando
ambos sellos en el historial.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from . import paths

PREREG_PATH = paths.ROOT / "Preregistration.md"
SEALS_PATH = paths.ROOT / "prereg_sellos.jsonl"

_BLANK = re.compile(r"\\_\\_")                 # los huecos "____" del markdown
_PARTITION = re.compile(r"^\s*- \[( |x|X)\] \*\*(Held-out|Walk-forward)", re.MULTILINE)


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def problems(text: str) -> List[str]:
    """Lo que impide sellar: huecos sin rellenar y partición no elegida (exactamente una)."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if _BLANK.search(line):
            out.append(f"línea {n}: hueco sin rellenar → {line.strip()[:80]}")
    marks = [m.group(1) for m in _PARTITION.finditer(text)]
    chosen = sum(1 for m in marks if m.lower() == "x")
    if marks and chosen != 1:
        out.append(f"partición: marca exactamente una opción con [x] (marcadas: {chosen})")
    return out


def last_seal(seals_path: Optional[Path] = None, archivo: Optional[str] = None) -> Optional[dict]:
    """Último sello (del archivo `archivo` si se indica)."""
    seals_path = seals_path or SEALS_PATH
    if not seals_path.exists():
        return None
    records = [json.loads(l) for l in seals_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if archivo is not None:
        records = [r for r in records if r.get("archivo") == archivo]
    return records[-1] if records else None


def first_seal(seals_path: Optional[Path] = None, archivo: Optional[str] = None) -> Optional[dict]:
    """Primer sello de un documento: marca cuándo EMPIEZA a contar una prueba en curso. Re-sellar
    por un cambio registrado no la reinicia (no descarta datos ni mueve su caja de tiempo)."""
    seals_path = seals_path or SEALS_PATH
    if not seals_path.exists():
        return None
    for line in seals_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            if archivo is None or r.get("archivo") == archivo:
                return r
    return None


def seal(prereg: Optional[Path] = None, seals_path: Optional[Path] = None, note: str = "") -> dict:
    # Rutas resueltas al llamar (no al definir): se pueden redirigir en tests
    prereg, seals_path = prereg or PREREG_PATH, seals_path or SEALS_PATH
    found = problems(prereg.read_text(encoding="utf-8"))
    if found:
        raise ValueError("No se puede sellar:\n  - " + "\n  - ".join(found))
    record = {"sellado_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "archivo": prereg.name, "sha256": file_hash(prereg), "nota": note}
    with seals_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def verify(prereg: Optional[Path] = None, seals_path: Optional[Path] = None) -> dict:
    """Devuelve el último sello si el archivo coincide; si no, ValueError."""
    prereg, seals_path = prereg or PREREG_PATH, seals_path or SEALS_PATH
    rec = last_seal(seals_path, prereg.name)
    if rec is None:
        raise ValueError(f"{prereg.name} no está sellado: python -m analizador.prereg sellar "
                         f"--archivo {prereg.name}")
    if file_hash(prereg) != rec["sha256"]:
        raise ValueError(f"El pre-registro cambió después del sello del {rec['sellado_utc']}: "
                         "registra el cambio al final del archivo y vuelve a sellar")
    return rec


def main() -> int:
    ap = argparse.ArgumentParser(description="Sellado local del pre-registro")
    ap.add_argument("accion", choices=["sellar", "verificar"])
    ap.add_argument("--nota", default="", help="motivo (p. ej. 'sello inicial')")
    ap.add_argument("--archivo", default=None, help="documento (por defecto Preregistration.md)")
    args = ap.parse_args()
    path = paths.ROOT / args.archivo if args.archivo else None
    try:
        rec = seal(path, note=args.nota) if args.accion == "sellar" else verify(path)
    except ValueError as e:
        print(e)
        return 1
    verb = "Sellado" if args.accion == "sellar" else "Verificado: sin cambios desde el sello"
    print(f"{verb} · {rec['sellado_utc']} · sha256 {rec['sha256'][:16]}…")
    return 0


if __name__ == "__main__":
    sys.exit(main())
