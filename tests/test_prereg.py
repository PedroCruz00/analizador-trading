"""Tests del sellado local del pre-registro (en una carpeta temporal)."""
import tempfile
from pathlib import Path

from helpers import run_module

from analizador import prereg

FILLED = """Fecha de pre-registro: 2026-10-24 · Commit: sello local
rejilla: 1 combinaciones.
  - [x] **Held-out por pares:** validar solo en los pares nuevos
  - [ ] **Walk-forward temporal** con purga
Presupuesto para esta validación: 1 semana.
"""


def _tmp(text):
    d = Path(tempfile.mkdtemp())
    p = d / "Preregistration.md"
    p.write_text(text, encoding="utf-8")
    return p, d / "sellos.jsonl"


def _raises(fn, fragment):
    try:
        fn()
    except ValueError as e:
        assert fragment in str(e), str(e)
        return
    raise AssertionError("se esperaba ValueError")


def test_blanks_and_partition_block_sealing():
    p, s = _tmp(FILLED.replace("1 semana", "****\\_\\_****"))
    _raises(lambda: prereg.seal(p, s), "hueco")
    p, s = _tmp(FILLED.replace("[x]", "[ ]"))
    _raises(lambda: prereg.seal(p, s), "partición")
    p, s = _tmp(FILLED.replace("[ ] **Walk", "[x] **Walk"))
    _raises(lambda: prereg.seal(p, s), "partición")


def test_seal_then_verify_and_detect_change():
    p, s = _tmp(FILLED)
    _raises(lambda: prereg.verify(p, s), "no está sellado")
    rec = prereg.seal(p, s, note="inicial")
    assert prereg.verify(p, s)["sha256"] == rec["sha256"]
    p.write_text(FILLED.replace("1 semana", "2 semanas"), encoding="utf-8")
    _raises(lambda: prereg.verify(p, s), "cambió")
    prereg.seal(p, s, note="cambio registrado")          # re-sellar deja historial
    assert len(s.read_text().splitlines()) == 2
    prereg.verify(p, s)


def test_seals_are_per_document():
    p, s = _tmp(FILLED)
    other = p.parent / "OTRO.md"
    other.write_text(FILLED.replace("1 semana", "3 días"), encoding="utf-8")
    prereg.seal(p, s)
    _raises(lambda: prereg.verify(other, s), "no está sellado")   # el sello de p no vale para otro
    prereg.seal(other, s)
    prereg.verify(p, s)                                           # cada uno con el suyo
    prereg.verify(other, s)


def test_first_seal_marks_start_of_running_test():
    import tempfile
    from pathlib import Path
    from analizador import prereg
    with tempfile.TemporaryDirectory() as d:
        doc, seals = Path(d) / "P.md", Path(d) / "s.jsonl"
        doc.write_text("v1")
        a = prereg.seal(doc, seals)
        doc.write_text("v1 + cambio registrado")
        b = prereg.seal(doc, seals)
        assert prereg.first_seal(seals, "P.md")["sha256"] == a["sha256"]
        assert prereg.last_seal(seals, "P.md")["sha256"] == b["sha256"]
        assert prereg.first_seal(seals, "otro.md") is None


if __name__ == "__main__":
    run_module(globals())
