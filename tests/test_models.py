"""Tests de los clientes Jev y Muse (stubs, caché, validación y presupuesto de tokens)."""
from helpers import FakeJev, run_module

from analizador.config import JevConfig, MuseConfig
from analizador.jev import CachedJev, make_jev, validate_categories
from analizador.muse import (SYSTEM_PROMPT, CachedMuse, MuseError, MuseRequest,
                             build_user_prompt, estimate_tokens, make_muse, parse_review)

CATS = {"senal_estrategia": "compra", "score_estrategia": "alto", "tendencia_1h": "alcista",
        "estructura": "alcista", "ruptura": "bos_alcista", "order_block": "alcista",
        "fvg": "ninguno", "nivel": "soporte", "barrido": "ninguno", "rsi": "debil",
        "adx": "fuerte", "volumen": "normal", "volatilidad": "media", "emas": "alcistas",
        "macd": "positivo", "bollinger": "dentro", "spread": "estrecho",
        "presion_libro": "compra", "funding": "neutral"}


def _raises(fn, exc):
    try:
        fn()
    except exc:
        return
    raise AssertionError(f"se esperaba {exc.__name__}")


def test_jev_rejects_numbers():
    _raises(lambda: validate_categories({"rsi": 41.2}), TypeError)
    _raises(lambda: validate_categories({"rsi": "41.2"}), TypeError)
    validate_categories(CATS)


def test_jev_stub_probs_and_determinism():
    jev = make_jev(JevConfig())
    a, b = jev.decide(CATS), jev.decide(dict(CATS))
    assert abs(sum(a.probs.values()) - 1) < 1e-3
    assert a.probs == b.probs
    assert a.prob("compra") > a.prob("venta")
    assert b.cached and not a.cached


def test_jev_cache_saves_calls():
    inner = FakeJev({"compra": 0.6, "venta": 0.1, "esperar": 0.3})
    jev = CachedJev(inner, size=2)
    for _ in range(5):
        jev.decide(CATS)
    assert inner.calls == 1


def test_real_mode_requires_key():
    import os
    from analizador import apikeys
    from analizador.apikeys import MissingKeyError
    saved = {k: os.environ.pop(k, None) for k in ("TYPESAFE_API_KEY", "MODEL_API_KEY")}
    orig = apikeys.load_dotenv
    apikeys.load_dotenv = lambda path=None: None       # aislar del .env real del usuario
    try:
        _raises(lambda: make_jev(JevConfig(mode="real")), MissingKeyError)
        _raises(lambda: make_muse(MuseConfig(mode="real")), MissingKeyError)
    finally:
        apikeys.load_dotenv = orig
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v


def _req(**kw):
    base = dict(symbol="BTCUSDT", timeframe="15m", direction="compra", probability=0.7,
                candle_time="2026-10-23T21:00:00+00:00", categories=CATS)
    base.update(kw)
    return MuseRequest(**base)


def test_muse_prompt_is_compact():
    user = build_user_prompt(_req())
    # Los valores neutros no se envían
    for neutral in ("fvg=ninguno", "bollinger=dentro", "funding=neutral", "volumen=normal"):
        assert neutral not in user
    assert "\n" not in user
    # Presupuesto: el de usuario es una línea corta; el de sistema (v4: guía de criterio) es un
    # prefijo fijo que el proveedor cachea (~50 veces más barato), así que puede ser más largo
    assert estimate_tokens(user) < 80, estimate_tokens(user)
    assert estimate_tokens(SYSTEM_PROMPT + user) < 700, estimate_tokens(SYSTEM_PROMPT + user)


def test_muse_parse_validates():
    r = parse_review('{"v":"rebaja","r":"rango","n":"x","k":["a","b","c","d"]}', "m", "1")
    assert r.verdict == "rebaja" and len(r.risks) == 3
    r = parse_review('texto previo {"v":"confirma"} fin', "m", "1")
    assert r.verdict == "confirma"
    _raises(lambda: parse_review('{"v":"compra ya"}', "m", "1"), MuseError)
    _raises(lambda: parse_review("no es json", "m", "1"), MuseError)
    assert parse_review('{"v":"confirma","p":0.53}', "m", "4").prob == 0.53       # v4: probabilidad
    assert parse_review('{"v":"confirma","p":1.7}', "m", "4").prob == 1.0        # acotada a [0, 1]
    assert parse_review('{"v":"confirma"}', "m", "3").prob is None               # v3: sin p
    _raises(lambda: parse_review('{"v":"veta","p":"alta"}', "m", "4"), MuseError)
    f = '"f":{"saturacion":"alta","agotamiento":"no","btc":"neutral","flujo":"en_contra"}'
    assert parse_review('{"v":"rebaja","p":0.47,' + f + '}', "m", "5").factors["saturacion"] == "alta"
    _raises(lambda: parse_review('{"v":"veta","f":{"saturacion":"mucha"}}', "m", "5"), MuseError)


def test_muse_stub_vetoes_against_trend():
    muse = make_muse(MuseConfig())
    cats = dict(CATS, tendencia_1h="bajista", estructura="rango", barrido="ninguno")
    assert muse.review(_req(categories=cats)).verdict == "veta"
    assert muse.review(_req()).verdict == "confirma"
    risky = dict(CATS, volatilidad="extrema")
    assert muse.review(_req(categories=risky)).verdict == "rebaja"


def test_muse_cache_same_candle_is_free():
    muse = make_muse(MuseConfig())
    first = muse.review(_req())
    second = muse.review(_req())
    assert first.input_tokens > 0 and not first.cached
    assert second.cached and second.input_tokens == 0
    other_candle = muse.review(_req(candle_time="2026-10-23T21:15:00+00:00"))
    assert not other_candle.cached


def test_muse_disabled():
    assert make_muse(MuseConfig(enabled=False)) is None


if __name__ == "__main__":
    run_module(globals())
