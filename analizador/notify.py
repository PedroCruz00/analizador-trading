"""Avisos de entradas dentro de su ventana de 1 h: macOS (osascript) y, opcional, Telegram.

Telegram es el único servicio externo y solo recibe el texto del aviso. Token y chat en `.env`
(TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID). El token va en la URL: los errores de red no se imprimen.

  python -m analizador.notify --chat-id    # muestra el id de los chats que escribieron al bot
  python -m analizador.notify --probar     # envía un mensaje de prueba
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from typing import Dict, List, Optional

import requests

from .apikeys import MissingKeyError, require_key
from .config import load_config

TELEGRAM_API = "https://api.telegram.org"


def _quote(text: str) -> str:
    """Cadena AppleScript segura (escapa barras y comillas)."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_command(title: str, message: str, sound: Optional[str] = None) -> List[str]:
    script = f"display notification {_quote(message)} with title {_quote(title)}"
    if sound:
        script += f" sound name {_quote(sound)}"
    return ["osascript", "-e", script]


def available() -> bool:
    return sys.platform == "darwin" and shutil.which("osascript") is not None


def notify(title: str, message: str, sound: Optional[str] = None, runner=subprocess.run) -> bool:
    if not available():
        return False
    try:
        runner(build_command(title, message, sound), check=False, timeout=10,
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def telegram_keys() -> Dict[str, str]:
    return {"token": require_key("TELEGRAM_BOT_TOKEN", "Telegram"),
            "chat_id": require_key("TELEGRAM_CHAT_ID", "Telegram")}


def send_telegram(token: str, chat_id: str, text: str, timeout_s: float, post=requests.post) -> bool:
    """True si Telegram aceptó el mensaje. Un fallo nunca para el scanner."""
    try:
        r = post(f"{TELEGRAM_API}/bot{token}/sendMessage", json={"chat_id": chat_id, "text": text},
                 timeout=timeout_s)
        return r.status_code == 200
    except requests.RequestException:
        return False


def telegram_chats(token: str, timeout_s: float, get=requests.get) -> Dict[int, str]:
    """{id: nombre} de los chats que han escrito al bot hace poco."""
    r = get(f"{TELEGRAM_API}/bot{token}/getUpdates", timeout=timeout_s)
    chats = [u["message"]["chat"] for u in r.json().get("result", []) if "message" in u]
    return {c["id"]: c.get("title") or c.get("first_name", "") for c in chats}


def entries_message(cards) -> Optional[str]:
    """Texto del aviso, o None si no hay entradas operables."""
    entries = [c for c in cards if c.direction != "esperar" and c.plan]
    if not entries:
        return None
    parts = [f"{c.symbol.replace('USDT', '')} {c.direction}"
             + (f" {c.probability:.0%}" if c.probability is not None else "") for c in entries[:4]]
    more = f" (+{len(entries) - 4})" if len(entries) > 4 else ""
    return f"{len(entries)} entrada(s): " + ", ".join(parts) + more + ". Ventana de 1 h desde el cierre."


def main() -> int:
    ap = argparse.ArgumentParser(description="Configurar y probar los avisos de Telegram")
    ap.add_argument("--chat-id", action="store_true", help="muestra los chats que escribieron al bot")
    ap.add_argument("--probar", action="store_true", help="envía un mensaje de prueba")
    args = ap.parse_args()
    timeout_s = load_config().avisos.telegram_timeout_s
    try:
        if args.chat_id:
            chats = telegram_chats(require_key("TELEGRAM_BOT_TOKEN", "Telegram"), timeout_s)
            for chat_id, name in chats.items():
                print(f"{chat_id}  {name}")
            if not chats:
                print("Sin chats: escribe cualquier mensaje a tu bot y repite.")
        elif args.probar:
            ok = send_telegram(**telegram_keys(), text="Analizador: prueba de avisos", timeout_s=timeout_s)
            print("Enviado" if ok else "No se pudo enviar: revisa el token y el chat")
            return 0 if ok else 1
    except MissingKeyError as e:
        print(e)
        return 1
    except requests.RequestException:
        print("No se pudo contactar con Telegram")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
