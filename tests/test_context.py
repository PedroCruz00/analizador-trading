"""Contexto para los modelos, preguntas pequeñas de Jev y modo informativo (sin red)."""
import json

from helpers import FakeJev, FakeMuse, app_config, find_snapshot, momentum_cfg, run_module
from test_models_real import FakeResp, _muse_resp, _with_fake, BrokenJev

from analizador.config import AppConfig, JevConfig, MuseConfig
from analizador.jev.real import SIGNAL_QUESTIONS, RealJev
from analizador.metrics import NullLog
from analizador.muse import MuseRequest, build_user_prompt
from analizador.muse.real import RealMuse
from analizador.strategies import STRATEGIES, get_strategy
from analizador.strategy_base import MICRO_LEGEND

WEAK = {"compra": 0.40, "venta": 0.20, "esperar": 0.40}


def _analyzer(cfg, jev, muse=None, snap=None):
    from analizador.pipeline import Analyzer
    snap = snap or find_snapshot("LONG")
    return Analyzer(cfg, jev=jev, muse=muse or FakeMuse(),
                    fetch=lambda s, c, with_book=True: snap, log=NullLog())


def test_every_category_has_a_legend():
    # Todas las categorías que llegan a Jev, en cada estrategia, tienen significado
    from test_momentum import _snapshot_4h
    cases = {"momentum_4h": (momentum_cfg(), _snapshot_4h("LONG"))}
    assert set(cases) == set(STRATEGIES)
    for name, (cfg, snap) in cases.items():
        jev = FakeJev({"compra": 0.7, "venta": 0.1, "esperar": 0.2})
        cats = _analyzer(cfg, jev, snap=snap).analyze("X").categories
        missing = set(cats) - set(get_strategy(name).category_legend) - set(MICRO_LEGEND)
        assert not missing, (name, missing)
        assert set(jev.last_context["significado_categorias"]) == set(cats)
        assert get_strategy(name).description


def test_context_reaches_jev():
    jev = FakeJev({"compra": 0.7, "venta": 0.1, "esperar": 0.2})
    c = _analyzer(AppConfig(), jev).analyze("X")
    ctx = jev.last_context
    assert ctx["estrategia"] == get_strategy("momentum_4h").description
    assert set(ctx["significado_categorias"]) <= set(c.categories)    # solo las presentes


def test_informative_role_does_not_filter():
    cfg = app_config(jev={"role": "informativo"})
    c = _analyzer(cfg, FakeJev(WEAK)).analyze("X")
    assert c.direction == "compra" and abs(c.probability - 0.40) < 1e-9
    assert any("informativo" in r for r in c.reasons)
    # Mismo caso en modo filtro: no se muestra
    assert _analyzer(AppConfig(), FakeJev(WEAK)).analyze("X").direction == "esperar"


def test_informative_role_survives_jev_failure_and_downgrade():
    cfg = app_config(jev={"role": "informativo"}, ui={"historical_win_rate": {}})
    c = _analyzer(cfg, BrokenJev()).analyze("X")
    assert c.direction == "compra" and c.probability is None and c.plan is not None
    assert any("sin probabilidad" in w for w in c.warnings)
    c = _analyzer(cfg, FakeJev({"compra": 0.5, "venta": 0.2, "esperar": 0.3}),
                  muse=FakeMuse("rebaja")).analyze("X")
    assert c.direction == "compra" and abs(c.probability - 0.5 * 0.85) < 1e-9   # rebaja sin bloquear
    assert _analyzer(cfg, FakeJev(WEAK), muse=FakeMuse("veta")).analyze("X").direction == "esperar"


JEV_WITH_NOULS = {"model": "jev-1.13.0", "usage": {"input_tokens": 700, "output_tokens": 60},
                  "answers": {"entrada": {"probabilities": {"compra": 0.55, "venta": 0.15, "esperar": 0.30}},
                              "continuacion": {"type": "noul", "noul": 0.72},
                              "agotamiento": {"type": "noul", "noul": 0.31},
                              "condiciones_normales": {"type": "noul", "noul": 0.88}}}


def test_real_jev_sends_context_and_small_questions_only_with_signal():
    ctx = get_strategy("momentum_4h").model_context({"rsi": "sobrecompra", "funding": "neutral"})
    cats = {"senal_estrategia": "compra", "rsi": "sobrecompra", "funding": "neutral"}
    fake, restore = _with_fake([FakeResp(200, JEV_WITH_NOULS), FakeResp(200, JEV_WITH_NOULS)])
    try:
        jev = RealJev(JevConfig(mode="real"), "k")
        d = jev.decide(cats, ctx)
        body = fake.calls[0]["json"]
        assert body["state"]["estrategia"].startswith("Momentum en velas de 4 horas")
        assert set(body["state"]["significado_categorias"]) == {"rsi", "funding"}
        assert body["state"]["categorias"] == cats
        assert set(body["questions"]) == {"entrada", *SIGNAL_QUESTIONS}
        assert d.extras == {"continuacion": 0.72, "agotamiento": 0.31, "condiciones_normales": 0.88}
        jev.decide({**cats, "senal_estrategia": "ninguna"}, ctx)
        assert set(fake.calls[1]["json"]["questions"]) == {"entrada"}      # sin señal: solo la choice
    finally:
        restore()


def test_card_carries_jev_signals():
    class JevExtras(FakeJev):
        def decide(self, categories, context=None):
            from dataclasses import replace
            return replace(super().decide(categories, context), extras={"continuacion": 0.7})
    c = _analyzer(app_config(jev={"role": "informativo"}), JevExtras(WEAK)).analyze("X")
    assert c.jev_signals == {"continuacion": 0.7}
    assert any("continuación 70%" in r for r in c.reasons)
    json.dumps(c.to_dict())


def test_muse_prompt_carries_strategy_and_cache_key_per_strategy():
    note_m, note_s = get_strategy("momentum_4h").description, "otra estrategia"
    req = MuseRequest("BTCUSDT", "4h", "compra", None, "t", {"rsi": "sobrecompra"}, note_m)
    assert "p=n/d" in build_user_prompt(req)
    content = json.dumps({"v": "confirma", "r": "tendencia", "n": "ok", "k": []})
    fake, restore = _with_fake([_muse_resp(content), _muse_resp(content)])
    try:
        muse = RealMuse(MuseConfig(mode="real"), "k")
        muse.review(req)
        muse.review(MuseRequest("BTCUSDT", "15m", "compra", 0.6, "t", {"rsi": "fuerte"}, note_s))
    finally:
        restore()
    b1, b2 = fake.calls[0]["json"], fake.calls[1]["json"]
    assert note_m in b1["messages"][0]["content"] and note_s in b2["messages"][0]["content"]
    assert b1["prompt_cache_key"] != b2["prompt_cache_key"]



def test_jev_disabled_uses_historical_win_rate():
    import dataclasses
    from test_momentum import _snapshot_4h
    from analizador.config import load_config
    from analizador.jev import make_jev
    from analizador.pipeline import Analyzer
    assert load_config().jev.enabled is False                      # config del repo: Jev fuera
    assert make_jev(JevConfig(enabled=False)) is None
    base = momentum_cfg()
    cfg = dataclasses.replace(base, jev=dataclasses.replace(base.jev, enabled=False))
    snap = _snapshot_4h("LONG")
    for muse, expected_dir in ((FakeMuse("confirma"), "compra"), (FakeMuse("rebaja"), "compra"),
                               (FakeMuse("veta"), "esperar")):
        a = Analyzer(cfg, muse=muse, fetch=lambda s, c, with_book=True: snap, log=NullLog())
        assert a.jev is None
        c = a.analyze("X")
        assert c.direction == expected_dir, (muse.verdict, c.reasons)
        if expected_dir == "compra":
            assert c.probability == 0.496 and c.probability_source == "historica"   # rebaja no la toca
            assert any("Acierto histórico" in r for r in c.reasons) and c.usage["jev_calls"] == 0


def test_no_historical_rate_means_no_invented_probability():
    from analizador.pipeline import Analyzer
    cfg = app_config(jev={"enabled": False}, ui={"historical_win_rate": {}})
    snap = find_snapshot("LONG")
    c = Analyzer(cfg, muse=FakeMuse(), fetch=lambda s, c, with_book=True: snap, log=NullLog()).analyze("X")
    assert c.direction == "compra" and c.probability is None and c.probability_source == ""


if __name__ == "__main__":
    run_module(globals())
