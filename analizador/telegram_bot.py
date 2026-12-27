"""Consultas por Telegram: resumen corto de lo que muestra la interfaz.

  escaneo          último escaneo (lo que dejó el scanner; no analiza nada nuevo)
  btc / BTCUSDT    análisis de un par en este momento

Solo responde al chat de TELEGRAM_CHAT_ID. Corre en un hilo del scanner y un fallo aquí nunca
le afecta. Sus análisis no se registran (NullLog: el forward test solo cuenta lo del scanner) y
van sin Jev ni Muse, así que una consulta no gasta dinero. Informa; no ejecuta nada.
"""
from __future__ import annotations

import dataclasses
import threading
import time
from typing import Callable, Dict, List, Optional

import pandas as pd
import requests

from .config import AppConfig
from .data.binance import DataError
from .metrics import NullLog, load_scan
from .notify import TELEGRAM_API, send_telegram
from .pipeline import Analyzer

QUOTE = "USDT"
MAX_SYMBOL_LEN = 20
SCAN_WORDS = ("escaneo", "scan", "e")
HELP = "Escribe un par (btc o BTCUSDT) para analizarlo ahora, o «escaneo» para ver el último escaneo."


def card_line(card: Dict) -> str:
    """BTCUSDT 58% Compra"""
    prob = card.get("probability")
    parts = [card["symbol"], f"{prob:.0%}" if prob is not None and card["direction"] != "esperar" else "",
             card["direction"].capitalize()]
    return " ".join(p for p in parts if p)


def scan_summary(state: Optional[Dict], max_lines: int) -> str:
    if not state:
        return "Aún no hay ningún escaneo guardado."
    cards = state.get("cards", [])
    entries = [c for c in cards if c["direction"] != "esperar"]
    stats = state.get("stats", {})
    when = pd.Timestamp(state["generated_at"]).strftime("%d/%m %H:%M UTC")
    lines = [f"Escaneo {when}: {len(entries)} entrada(s) de {stats.get('analizados', '?')} pares"]
    lines += [card_line(c) for c in entries[:max_lines]]
    if len(entries) > max_lines:
        lines.append(f"(+{len(entries) - max_lines} más)")
    if len(cards) > len(entries):
        lines.append(f"Descartadas: {len(cards) - len(entries)}")
    return "\n".join(lines)


def normalize_symbol(text: str) -> Optional[str]:
    symbol = text.strip().upper()
    if not symbol.isalnum() or len(symbol) > MAX_SYMBOL_LEN:
        return None
    return symbol if symbol.endswith(QUOTE) else symbol + QUOTE


def answer(text: str, analyze: Callable[[str], Dict], state: Callable[[], Optional[Dict]],
           max_lines: int) -> str:
    word = text.strip().lstrip("/").lower()
    if word in SCAN_WORDS:
        return scan_summary(state(), max_lines)
    symbol = normalize_symbol(word)
    if symbol is None or word in ("start", "ayuda", "help"):
        return HELP
    try:
        card = analyze(symbol)
    except DataError:
        return f"No pude analizar {symbol}: revisa el par o inténtalo en un rato."
    line = card_line(card)
    if card["direction"] == "esperar" and card.get("reasons"):
        line += f"\n{card['reasons'][-1]}"
    return line


class CommandBot:
    def __init__(self, token: str, chat_id: str, reply: Callable[[str], str], poll_s: float,
                 timeout_s: float, get=requests.get, post=requests.post):
        self.token, self.chat_id, self.reply = token, str(chat_id), reply
        self.poll_s, self.timeout_s, self._get, self._post = poll_s, timeout_s, get, post

    def _updates(self, offset: int, wait_s: float) -> List[Dict]:
        r = self._get(f"{TELEGRAM_API}/bot{self.token}/getUpdates",
                      params={"offset": offset, "timeout": wait_s}, timeout=wait_s + self.timeout_s)
        return r.json().get("result", [])

    def skip_backlog(self) -> int:
        """Lo escrito con el scanner parado ya no tiene sentido: se empieza por lo nuevo."""
        pending = self._updates(-1, 0)
        return pending[-1]["update_id"] + 1 if pending else 0

    def poll_once(self, offset: int) -> int:
        for update in self._updates(offset, self.poll_s):
            offset = update["update_id"] + 1
            message = update.get("message") or {}
            text = message.get("text")
            if text and str(message.get("chat", {}).get("id")) == self.chat_id:
                try:
                    out = self.reply(text)
                except Exception as e:  # noqa: BLE001 - una consulta rara no tumba el hilo
                    print(f"  Consulta de Telegram fallida ({type(e).__name__})", flush=True)
                    out = "No pude responder a eso; míralo en la interfaz."
                send_telegram(self.token, self.chat_id, out, self.timeout_s, post=self._post)
        return offset

    def run(self, retry_s: float) -> None:
        offset = None
        while True:
            try:
                offset = self.skip_backlog() if offset is None else self.poll_once(offset)
            except (requests.RequestException, ValueError, KeyError):   # sin imprimir: la URL lleva el token
                time.sleep(retry_s)


def start(cfg: AppConfig, token: str, chat_id: str) -> threading.Thread:
    quiet = dataclasses.replace(cfg, jev=dataclasses.replace(cfg.jev, enabled=False),
                                muse=dataclasses.replace(cfg.muse, enabled=False))
    analyzer, a = Analyzer(quiet, log=NullLog()), cfg.avisos
    bot = CommandBot(token, chat_id,
                     lambda text: answer(text, lambda s: analyzer.analyze(s).to_dict(), load_scan,
                                         a.telegram_max_lineas),
                     a.telegram_poll_s, a.telegram_timeout_s)
    thread = threading.Thread(target=bot.run, args=(a.telegram_reintento_s,), daemon=True,
                              name="telegram")
    thread.start()
    return thread
