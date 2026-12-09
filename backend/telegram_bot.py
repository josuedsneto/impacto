"""Canal Telegram (alertas-v2, DEC-23): envio pela Bot API e geração de código de vínculo.

Sem TELEGRAM_BOT_TOKEN o canal fica indisponível: o envio levanta TelegramNaoConfigurado.
"""
import logging
import os
import secrets
import time
from datetime import datetime, timedelta, timezone

import requests

logging.getLogger("urllib3").setLevel(logging.INFO)  # em DEBUG, o urllib3 loga a URL, que contém o token

ALFABETO_CODIGO = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # sem 0/O/1/I, para ditar sem erro
VALIDADE_CODIGO = timedelta(minutes=15)
LIMITE_TEXTO = 4096  # da Bot API, contado em unidades UTF-16 (emoji vale 2)
AVISO_CORTE = "\n[mensagem cortada]"


class TelegramNaoConfigurado(Exception):
    pass


def disponivel() -> bool:
    return bool(os.getenv("TELEGRAM_BOT_TOKEN"))


def novo_codigo() -> tuple[str, datetime]:
    """Código de 8 caracteres e o instante em que expira."""
    codigo = "".join(secrets.choice(ALFABETO_CODIGO) for _ in range(8))
    return codigo, datetime.now(timezone.utc) + VALIDADE_CODIGO


def _cortar(texto: str) -> str:
    """Corta no fim de uma palavra o texto que passa do limite da Bot API."""
    utf16 = texto.encode("utf-16-le")
    if len(utf16) <= 2 * LIMITE_TEXTO:
        return texto
    inicio = utf16[: 2 * (LIMITE_TEXTO - len(AVISO_CORTE))].decode("utf-16-le", "ignore")
    return inicio.rsplit(None, 1)[0] + AVISO_CORTE


def enviar_mensagem(chat_id: int, texto: str, reply_markup: dict | None = None) -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise TelegramNaoConfigurado("Telegram não configurado (TELEGRAM_BOT_TOKEN ausente).")
    r = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": _cortar(texto), **({"reply_markup": reply_markup} if reply_markup else {})},
        timeout=15,
    )
    if r.status_code >= 300:
        raise RuntimeError(f"Telegram respondeu {r.status_code}")


def _chamar(metodo: str, corpo: dict) -> requests.Response:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise TelegramNaoConfigurado("Telegram não configurado (TELEGRAM_BOT_TOKEN ausente).")
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{metodo}", json=corpo, timeout=15)
    except requests.RequestException as exc:  # o texto original traz a URL com o token
        raise RuntimeError(f"Falha ao chamar o Telegram: {type(exc).__name__}") from None
    if r.status_code >= 300:
        raise RuntimeError(f"Telegram respondeu {r.status_code}")
    return r


_username: str | None = None
_username_falhou: float | None = None


def username() -> str | None:
    """@ do próprio bot, em minúsculas, sem o @ (getMe). None se falhar; tenta de novo após um minuto."""
    global _username, _username_falhou
    if _username is None and (_username_falhou is None or time.monotonic() - _username_falhou > 60):
        try:
            _username = _chamar("getMe", {}).json()["result"]["username"].lower()
        except Exception as exc:  # só o tipo: o texto pode trazer a URL com o token
            logging.getLogger(__name__).warning("Telegram: getMe falhou (%s)", type(exc).__name__)
            _username_falhou = time.monotonic()
    return _username


def editar_mensagem(chat_id: int, message_id: int, texto: str, reply_markup: dict) -> None:
    _chamar("editMessageText", {"chat_id": chat_id, "message_id": message_id, "text": texto[:4096],
                                "reply_markup": reply_markup})


def responder_botao(callback_id: str, texto: str = "") -> None:
    _chamar("answerCallbackQuery", {"callback_query_id": callback_id, "text": texto})


def definir_comandos(comandos: list[dict], escopo: dict | None = None) -> None:
    """Lista do menu "/" do Telegram (setMyCommands). Sem escopo, vale para o privado."""
    _chamar("setMyCommands", {"commands": comandos, **({"scope": escopo} if escopo else {})})
