"""Tests de carga y validación de config.yaml."""
import dataclasses
import os
import tempfile
import typing

import yaml
from helpers import run_module

from analizador import paths
from analizador.config import AppConfig, ConfigError, MomentumConfig, STRATEGY_CONFIGS, load_config


def _load_text(text):
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        f.write(text)
    try:
        return load_config(f.name)
    finally:
        os.unlink(f.name)


def _expect_error(text, fragment):
    try:
        _load_text(text)
    except ConfigError as e:
        assert fragment in str(e), str(e)
        return
    raise AssertionError("se esperaba ConfigError")


def test_config_yaml_loads():
    assert isinstance(load_config(), AppConfig)


def _missing(cls, raw, where):
    """Campos del esquema ausentes en el YAML (recursivo)."""
    if getattr(cls, "_flat_sections", False):
        raw = {k: v for section in raw.values() for k, v in section.items()}
    hints = typing.get_type_hints(cls)
    out = []
    for f in dataclasses.fields(cls):
        if f.name not in raw:
            out.append(f"{where}.{f.name}")
            continue
        typ = hints[f.name]
        if dataclasses.is_dataclass(typ):
            out += _missing(typ, raw[f.name], f"{where}.{f.name}")
        elif typing.get_origin(typ) is dict and dataclasses.is_dataclass(typing.get_args(typ)[1]):
            for k, v in raw[f.name].items():
                out += _missing(typing.get_args(typ)[1], v, f"{where}.{f.name}.{k}")
    return out


def test_config_yaml_lists_every_field():
    # Principio: todo parámetro vive en config.yaml, no solo en el código.
    with open(paths.CONFIG_PATH, encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    comun = raw.pop("estrategia_comun")
    blocks = raw.pop("estrategias")
    raw["estrategias"] = {}
    missing = []
    for name, cls in STRATEGY_CONFIGS.items():
        assert name in blocks, f"falta el bloque de la estrategia {name}"
        # comun + bloque propio deben cubrir todos los campos de la estrategia
        merged = {"comun": {k: v for sec in comun.values() for k, v in sec.items()},
                  "propio": {k: v for sec in blocks[name].values() for k, v in sec.items()}}
        missing += _missing(cls, merged, f"estrategias.{name}")
    missing += [m for m in _missing(AppConfig, raw, "config") if "estrategias" not in m]
    assert not missing, f"faltan en config.yaml: {missing}"


def test_momentum_matches_preregistration():
    # PREREGISTRATION.md: RSI >= 70 / <= 30, SL = TP = 1.5 ATR, timeout 12, 4h, costes estándar.
    m = load_config().estrategias["momentum_4h"]
    assert (m.signal_tf, m.rsi_period, m.rsi_threshold, m.atr_period, m.k_atr, m.timeout_bars) == \
        ("4h", 14, 70.0, 14, 1.5, 12)
    assert m.exit_mode == "tp1" and not m.recheck_rr_on_entry
    assert (m.commission_per_side, m.slippage_per_side) == (0.0005, 0.0002)


MOM = "estrategias:\n  momentum_4h:\n"


def test_values_reach_config():
    cfg = _load_text(MOM + "    senal:\n      timeout_bars: 7\n      k_atr: 2\n"
                     "riesgo:\n  capital_usdt: 2500\n")
    assert cfg.strategy.timeout_bars == 7
    assert cfg.strategy.k_atr == 2.0 and isinstance(cfg.strategy.k_atr, float)
    assert cfg.riesgo.capital_usdt == 2500.0
    assert cfg.strategy.rsi_period == MomentumConfig().rsi_period  # ausente -> valor por defecto


def test_common_block_applies_to_every_strategy():
    cfg = _load_text("estrategia_comun:\n  costes:\n    commission_per_side: 0.0002\n")
    assert all(s.commission_per_side == 0.0002 for s in cfg.estrategias.values())


def test_active_strategy_switch():
    cfg = _load_text("estrategia_activa: momentum_4h\n")
    assert cfg.strategy.strategy_name == "momentum_4h" and cfg.strategy.signal_tf == "4h"
    _expect_error("estrategia_activa: inventada\n", "inventada")


def test_unknown_key_rejected():
    _expect_error(MOM + "    senal:\n      k_atrr: 7\n", "k_atrr")
    _expect_error("jev:\n  modo: stub\n", "modo")
    _expect_error("estrategias:\n  scalping_magico: {a: {b: 1}}\n", "scalping_magico")


def test_keys_in_the_right_block():
    # Lo que depende de la estrategia no puede ir en el bloque común...
    _expect_error("estrategia_comun:\n  sim:\n    timeout_bars: 3\n", "timeout_bars")
    # ...y lo compartido no puede sobrescribirse por estrategia
    _expect_error(MOM + "    costes:\n      commission_per_side: 0.0\n", "estrategia_comun")


def test_wrong_type_rejected():
    _expect_error(MOM + "    senal:\n      k_atr: alto\n", "k_atr")
    _expect_error(MOM + "    sim:\n      recheck_rr_on_entry: 1\n", "recheck_rr_on_entry")


def test_duplicate_key_rejected():
    _expect_error(MOM + "    a:\n      k_atr: 1\n    b:\n      k_atr: 2\n", "repetida")


def test_risk_capped_at_2_pct():
    _expect_error("estrategia_comun:\n  r:\n    risk_per_trade: 0.05\n", "risk_per_trade")
    _expect_error("riesgo:\n  profiles:\n    loco: {risk_pct: 5, max_leverage: 3}\n"
                  "  default_profile: loco\n", "risk_pct")


def test_default_profile_must_exist():
    _expect_error("riesgo:\n  default_profile: inexistente\n", "default_profile")


def test_bins_validated():
    _expect_error("features:\n  spread_bps: {edges: [30, 70], labels: [a, b]}\n", "labels")
    _expect_error("features:\n  spread_bps: {edges: [70, 30], labels: [a, b, c]}\n", "creciente")


def test_invalid_timeframe_rejected():
    _expect_error(MOM + "    t:\n      signal_tf: 7m\n", "signal_tf")


def test_momentum_params_validated():
    M = "estrategias:\n  momentum_4h:\n    s:\n"
    _expect_error(M + "      rsi_threshold: 40\n", "rsi_threshold")
    _expect_error(M + "      exit_mode: scaled\n", "exit_mode")


def test_local_config_overrides_but_cannot_touch_strategy():
    # config.local.yaml (fuera del repo): ajustes de la máquina; la estrategia no se toca.
    from analizador.pipeline import _hash
    with tempfile.TemporaryDirectory() as d:
        local = os.path.join(d, "local.yaml")
        with open(local, "w") as f:
            f.write("sombra:\n  enabled: true\nmuse:\n  timeout_s: 33.0\n")
        base = load_config(str(paths.CONFIG_PATH))
        cfg = load_config(str(paths.CONFIG_PATH), local_path=local)
        assert cfg.sombra.enabled and cfg.muse.timeout_s == 33.0
        assert cfg.muse.mode == base.muse.mode                     # el resto de la sección se queda
        assert _hash(cfg.strategy) == _hash(base.strategy)
        for bad in ("estrategias:\n  momentum_4h: {}\n", "estrategia_activa: momentum_4h\n"):
            with open(local, "w") as f:
                f.write(bad)
            try:
                load_config(str(paths.CONFIG_PATH), local_path=local)
            except ConfigError as e:
                assert "solo se cambian en config.yaml" in str(e)
            else:
                raise AssertionError("se esperaba ConfigError")


if __name__ == "__main__":
    run_module(globals())
