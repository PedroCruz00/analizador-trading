"""Avisos locales (sin lanzar notificaciones reales)."""
from types import SimpleNamespace

import requests
from helpers import run_module

from analizador import notify as N


def test_command_escapes_quotes():
    cmd = N.build_command('Título "x"', 'Mensaje con \\ y "comillas"', "Glass")
    assert cmd[:2] == ["osascript", "-e"]
    assert '\\"x\\"' in cmd[2] and '\\\\' in cmd[2] and 'sound name "Glass"' in cmd[2]
    assert "sound name" not in N.build_command("t", "m")[2]


def _card(sym, direction, prob, plan=True):
    return SimpleNamespace(symbol=sym, direction=direction, probability=prob, plan={"x": 1} if plan else None)


def test_entries_message():
    assert N.entries_message([_card("AUSDT", "esperar", None)]) is None
    msg = N.entries_message([_card("LTCUSDT", "venta", 0.63), _card("BTCUSDT", "venta", 0.61)])
    assert msg.startswith("2 entrada(s): LTC venta 63%, BTC venta 61%")
    many = [_card(f"P{i}USDT", "compra", 0.6) for i in range(6)]
    assert "(+2)" in N.entries_message(many)


def test_notify_uses_runner_and_survives_errors():
    calls = []
    if N.available():
        assert N.notify("t", "m", None, runner=lambda cmd, **kw: calls.append(cmd))
        assert calls and calls[0][0] == "osascript"
        def boom(cmd, **kw):
            raise OSError("sin osascript")
        assert N.notify("t", "m", None, runner=boom) is False


def test_telegram_sends_text_and_hides_network_errors():
    calls = []

    def post(url, json, timeout):
        calls.append((url, json, timeout))
        return SimpleNamespace(status_code=200)

    assert N.send_telegram("tok", "42", "hola", 3.0, post=post)
    assert calls == [("https://api.telegram.org/bottok/sendMessage", {"chat_id": "42", "text": "hola"}, 3.0)]
    assert not N.send_telegram("tok", "42", "x", 3.0, post=lambda *a, **k: SimpleNamespace(status_code=401))

    def down(*a, **k):
        raise requests.ConnectionError("url con el token")

    assert N.send_telegram("tok", "42", "x", 3.0, post=down) is False


def test_telegram_chats_lists_who_wrote():
    updates = {"result": [{"message": {"chat": {"id": 7, "first_name": "Ana"}}}, {"edited_message": {}}]}
    assert N.telegram_chats("tok", 3.0, get=lambda *a, **k: SimpleNamespace(json=lambda: updates)) == {7: "Ana"}


if __name__ == "__main__":
    run_module(globals())
