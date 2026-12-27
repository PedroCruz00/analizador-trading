"""Consultas por Telegram (sin red)."""
from types import SimpleNamespace

from helpers import find_snapshot, momentum_cfg, run_module

from analizador import telegram_bot as B
from analizador.data.binance import DataError
from analizador.metrics import NullLog
from analizador.pipeline import Analyzer

ENTRY = {"symbol": "BTCUSDT", "direction": "compra", "probability": 0.58, "reasons": ["a"]}
WAIT = {"symbol": "ETHUSDT", "direction": "esperar", "probability": 0.2, "reasons": ["a", "Modelo: descartada"]}
STATE = {"generated_at": "2026-11-04T00:00:09+00:00", "stats": {"analizados": 80}, "cards": [ENTRY, WAIT]}


def _answer(text, card=ENTRY, state=STATE):
    seen = []
    out = B.answer(text, lambda s: (seen.append(s), card)[1], lambda: state, 10)
    return out, seen


def test_card_line_format():
    assert B.card_line(ENTRY) == "BTCUSDT 58% Compra"
    assert B.card_line(WAIT) == "ETHUSDT Esperar"              # sin % que parezca de la entrada
    assert B.card_line({**ENTRY, "probability": None}) == "BTCUSDT Compra"


def test_scan_summary_is_short_and_reads_saved_state():
    out, seen = _answer("/escaneo")
    assert out.splitlines() == ["Escaneo 04/11 00:00 UTC: 1 entrada(s) de 80 pares",
                                "BTCUSDT 58% Compra", "Descartadas: 1"]
    assert seen == []                                           # no analiza nada nuevo
    assert "(+1 más)" in B.scan_summary({**STATE, "cards": [ENTRY, ENTRY]}, 1)
    assert "Aún no" in _answer("escaneo", state=None)[0]


def test_pair_is_normalized_and_waiting_gives_reason():
    for text in ("btc", "BTCUSDT", " btcusdt "):
        assert _answer(text)[1] == ["BTCUSDT"]
    assert _answer("eth", card=WAIT)[0] == "ETHUSDT Esperar\nModelo: descartada"


def test_unknown_text_and_bad_pair():
    assert _answer("hola qué tal")[0] == B.HELP and _answer("/start")[0] == B.HELP

    def bad(symbol):
        raise DataError("x")

    assert "No pude analizar NOPEUSDT" in B.answer("nope", bad, lambda: None, 10)


def _update(uid, chat, text):
    return {"update_id": uid, "message": {"chat": {"id": chat}, "text": text}}


def _bot(updates, reply=lambda t: f"r:{t}"):
    sent = []

    def post(url, json, timeout):
        sent.append(json)
        return SimpleNamespace(status_code=200)

    bot = B.CommandBot("tok", "42", reply, 0, 1.0, get=lambda *a, **k: SimpleNamespace(json=lambda: {"result": updates}),
                       post=post)
    return bot, sent


def test_only_answers_own_chat_and_advances_offset():
    bot, sent = _bot([_update(5, 42, "btc"), _update(6, 999, "btc")])
    assert bot.poll_once(0) == 7
    assert sent == [{"chat_id": "42", "text": "r:btc"}]


def test_reply_failure_does_not_stop_the_bot():
    def boom(text):
        raise RuntimeError("secreto")

    bot, sent = _bot([_update(1, 42, "btc")], boom)
    assert bot.poll_once(0) == 2 and "secreto" not in sent[0]["text"]


def test_backlog_is_skipped():
    assert _bot([_update(9, 42, "viejo")])[0].skip_backlog() == 10
    assert _bot([])[0].skip_backlog() == 0


def test_real_card_goes_through_without_logging():
    snap = find_snapshot("LONG")
    a = Analyzer(momentum_cfg(jev=False), fetch=lambda s, c, with_book=True: snap, log=NullLog())
    out = B.answer("test", lambda s: a.analyze(s).to_dict(), lambda: None, 10)
    assert out.startswith("TESTUSDT") and "Compra" in out


if __name__ == "__main__":
    run_module(globals())
