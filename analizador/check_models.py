"""Comprueba la conexión con Jev y Muse reales con UNA llamada a cada uno (gasta muy poco).

  python -m analizador.check_models

Usa un caso de prueba fijo (categorías, sin números) e informa de la respuesta, la
latencia, los tokens y el coste estimado. No toca la config ni los logs.
"""
from __future__ import annotations

import sys
import time

from .apikeys import MissingKeyError, require_key
from .config import load_config
from .jev.real import RealJev
from .muse import MuseRequest
from .muse.real import RealMuse

SAMPLE = {"senal_estrategia": "compra", "rsi": "sobrecompra", "tendencia": "alcista",
          "spread": "estrecho", "presion_libro": "compra", "funding": "neutral"}


def main() -> int:
    cfg = load_config()
    ok = True
    try:
        jev = RealJev(cfg.jev, require_key("TYPESAFE_API_KEY", "Jev (TypeSafe)"))
        t0 = time.perf_counter()
        d = jev.decide(SAMPLE)
        print(f"Jev ✓  modelo {d.model_version} · {(time.perf_counter() - t0) * 1000:.0f} ms · "
              f"probabilidades {({k: round(v, 3) for k, v in d.probs.items()})} · tokens {d.usage}")
    except (MissingKeyError, RuntimeError) as e:
        ok = False
        print(f"Jev ✗  {e}")
    try:
        muse = RealMuse(cfg.muse, require_key("MODEL_API_KEY", "Muse (Meta Model API)"))
        t0 = time.perf_counter()
        r = muse.review(MuseRequest("BTCUSDT", "4h", "compra", 0.62, "check", SAMPLE))
        print(f"Muse ✓ modelo {r.model_version} · {(time.perf_counter() - t0) * 1000:.0f} ms · "
              f"veredicto {r.verdict} ({r.regime}: {r.note}) · tokens {r.input_tokens}+{r.output_tokens} "
              f"(razonamiento {r.reasoning_tokens}, caché {r.cached_tokens}) · ~${r.cost_usd:.5f}")
    except (MissingKeyError, RuntimeError) as e:
        ok = False
        print(f"Muse ✗ {e}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
