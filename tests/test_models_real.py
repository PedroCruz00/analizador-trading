"""Clientes reales de Jev y Muse contra un servidor simulado (sin red, sin gasto)."""
import json
import os
import tempfile
from pathlib import Path

from helpers import FakeMuse, find_snapshot, run_module

from analizador import apikeys, model_http
from analizador.config import AppConfig, JevConfig, MuseConfig
from analizador.jev.real import RealJev
from analizador.metrics import NullLog
from analizador.model_http import ModelAPIError
from analizador.muse import MuseError, MuseRequest
from analizador.muse.real import RealMuse
from analizador.pipeline import Analyzer

CATS = {"senal_estrategia": "compra", "rsi": "sobrecompra", "tendencia": "alcista",
        "spread": "estrecho", "presion_libro": "compra", "funding": "neutral"}


class FakeResp:
    def __init__(self, status, body, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}
        self.text = json.dumps(body)

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "json": json, "headers": headers})
        return self.responses.pop(0)


def _with_fake(responses):
    fake = FakeSession(responses)
    orig_s, orig_sleep = model_http._session, model_http.time.sleep
    model_http._session = lambda: fake
    model_http.time.sleep = lambda s: None
    return fake, lambda: (setattr(model_http, "_session", orig_s),
                          setattr(model_http.time, "sleep", orig_sleep))


JEV_OK = {"model": "jev-1.13.0", "usage": {"input_tokens": 300, "output_tokens": 20},
          "answers": {"entrada": {"type": "choice", "choice": "compra", "confidence": 0.6,
                                  "probabilities": {"compra": 0.6, "venta": 0.1, "esperar": 0.3}}}}


def test_jev_request_and_response():
    fake, restore = _with_fake([FakeResp(200, JEV_OK)])
    try:
        d = RealJev(JevConfig(mode="real"), "sk-secreto").decide(CATS)
    finally:
        restore()
    call = fake.calls[0]
    assert call["url"] == "https://api.typesafe.ai/v1/systemone"
    assert call["headers"]["Authorization"] == "Bearer sk-secreto"
    body = call["json"]
    assert body["model"] == "jev-latest" and body["state"] == {"categorias": CATS}
    q = body["questions"]["entrada"]
    assert q["type"] == "choice" and set(q["criteria"]) == {"compra", "venta", "esperar"}
    assert all(isinstance(v, str) for v in body["state"]["categorias"].values())   # sin números
    assert abs(d.prob("compra") - 0.6) < 1e-9 and d.model_version == "jev-1.13.0"
    assert d.usage == {"input_tokens": 300, "output_tokens": 20}


def test_jev_retries_then_errors_clearly():
    fake, restore = _with_fake([FakeResp(429, {}), FakeResp(529, {}), FakeResp(200, JEV_OK)])
    try:
        RealJev(JevConfig(mode="real", retries=2), "k").decide(CATS)
        assert len(fake.calls) == 3
        fake.responses = [FakeResp(401, {"error": "bad key"})]
        try:
            RealJev(JevConfig(mode="real"), "sk-secreto").decide(CATS)
            raise AssertionError("debía fallar")
        except ModelAPIError as e:
            assert "401" in str(e) and "sk-secreto" not in str(e)
        fake.responses = [FakeResp(200, {"answers": {}})]
        try:
            RealJev(JevConfig(mode="real"), "k").decide(CATS)
            raise AssertionError("debía fallar")
        except ModelAPIError:
            pass
    finally:
        restore()


def _muse_resp(content, finish="stop"):
    return FakeResp(200, {"model": "muse-spark-1.3", "choices": [
        {"message": {"role": "assistant", "content": content}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 250, "completion_tokens": 120,
                  "prompt_tokens_details": {"cached_tokens": 200},
                  "completion_tokens_details": {"reasoning_tokens": 90}}})


REQ = MuseRequest("BTCUSDT", "4h", "compra", 0.62, "2026-10-24T00:00:00+00:00", CATS)


def test_muse_request_and_response():
    content = json.dumps({"v": "rebaja", "r": "tendencia alcista", "n": "funding alto", "k": ["funding"]})
    fake, restore = _with_fake([_muse_resp(content)])
    try:
        cfg = MuseConfig(mode="real")
        r = RealMuse(cfg, "k").review(REQ)
    finally:
        restore()
    body = fake.calls[0]["json"]
    assert fake.calls[0]["url"] == "https://api.meta.ai/v1/chat/completions"
    assert body["model"] == "muse-spark-1.3" and body["reasoning_effort"] == "minimal"
    assert body["max_completion_tokens"] == 1024 and body["prompt_cache_key"].startswith("analizador-muse")
    assert body["messages"][0]["role"] == "system"                     # prefijo fijo primero
    schema = body["response_format"]["json_schema"]
    assert schema["strict"] and schema["schema"]["additionalProperties"] is False
    assert set(schema["schema"]["required"]) == set(schema["schema"]["properties"])
    assert r.verdict == "rebaja" and r.risks == ("funding",)
    assert (r.input_tokens, r.output_tokens, r.cached_tokens, r.reasoning_tokens) == (250, 120, 200, 90)
    expected = (50 * 1.25 + 200 * 0.15 + 120 * 4.25) / 1e6
    assert abs(r.cost_usd - expected) < 1e-12


def test_muse_truncated_or_invalid():
    fake, restore = _with_fake([_muse_resp('{"v": "confirma"', finish="length"),
                                _muse_resp('{"v": "comprar ya", "r": "", "n": "", "k": []}')])
    try:
        for _ in range(2):
            try:
                RealMuse(MuseConfig(mode="real"), "k").review(REQ)
                raise AssertionError("debía fallar")
            except MuseError:
                pass
    finally:
        restore()


class BrokenJev:
    def decide(self, categories, context=None):
        raise ModelAPIError("Jev: sin respuesta (Timeout)")


def test_card_survives_jev_failure():
    snap = find_snapshot("LONG")
    a = Analyzer(AppConfig(), jev=BrokenJev(), muse=FakeMuse(),
                 fetch=lambda s, c, with_book=True: snap, log=NullLog())
    c = a.analyze("TESTUSDT")
    assert c.direction == "esperar" and c.plan is None
    assert any("Jev no disponible" in w for w in c.warnings)


def test_old_key_names_still_work():
    saved = {k: os.environ.pop(k, None) for k in ("TYPESAFE_API_KEY", "JEV_API_KEY")}
    orig = apikeys.load_dotenv
    apikeys.load_dotenv = lambda path=None: None
    os.environ["JEV_API_KEY"] = "clave-antigua"
    try:
        assert apikeys.require_key("TYPESAFE_API_KEY", "Jev") == "clave-antigua"
    finally:
        apikeys.load_dotenv = orig
        os.environ.pop("JEV_API_KEY", None)
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v


def test_dotenv_loader():
    d = Path(tempfile.mkdtemp())
    (d / ".env").write_text("# comentario\nPRUEBA_A=valor_a\nPRUEBA_B='valor b'\nPRUEBA_VACIA=\n")
    os.environ.pop("PRUEBA_A", None)
    os.environ["PRUEBA_B"] = "ya_definida"
    try:
        apikeys.load_dotenv(d / ".env")
        assert os.environ["PRUEBA_A"] == "valor_a"
        assert os.environ["PRUEBA_B"] == "ya_definida"          # no pisa el entorno
        assert "PRUEBA_VACIA" not in os.environ
    finally:
        for k in ("PRUEBA_A", "PRUEBA_B"):
            os.environ.pop(k, None)


if __name__ == "__main__":
    run_module(globals())
