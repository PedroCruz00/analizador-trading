"""Ejecuta todos los tests sin depender de pytest: python run_tests.py"""
import importlib
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "tests")]

from helpers import run_module  # noqa: E402


def main() -> int:
    t0 = time.perf_counter()
    ok = True
    for name in sorted(os.listdir(os.path.join(HERE, "tests"))):
        if name.startswith("test_") and name.endswith(".py"):
            print(f"\n== {name}")
            ok &= run_module(vars(importlib.import_module(name[:-3])))
    print(f"\n{'TODO OK' if ok else 'HAY FALLOS'} en {time.perf_counter() - t0:.1f}s")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
