"""Teclado fixo do bot do Telegram: os botões mandam o texto do rótulo, e o webhook o trata como comando.

Também cuida da lista do menu "/" (setMyCommands). Essa chamada é melhor esforço: falha só é registrada
pelo tipo do erro, porque o texto da exceção pode trazer a URL da Bot API, que contém o token.
"""
import logging
import unicodedata

import telegram_bot

logger = logging.getLogger(__name__)

TECLADO = {
    "keyboard": [
        [{"text": "Cotação"}, {"text": "Posição"}],
        [{"text": "Alertas"}, {"text": "Briefing"}],
        [{"text": "Semana"}, {"text": "Fixar"}],
        [{"text": "Ajuda"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}

# Rótulo normalizado (minúsculo, sem acento) → comando, sem a barra.
ROTULOS = {
    "cotacao": "cotacao", "posicao": "posicao", "alertas": "alertas", "briefing": "briefing",
    "semana": "semana", "fixar": "fixar", "ajuda": "ajuda",
}

COMANDOS_TELEGRAM = [
    {"command": "menu", "description": "mostra os botões de atalho"},
    {"command": "cotacao", "description": "preço do açúcar, dólar e petróleo"},
    {"command": "alerta", "description": "cria um alerta de preço"},
    {"command": "alertas", "description": "lista e gerencia seus alertas"},
    {"command": "posicao", "description": "% fixado da safra por usina"},
    {"command": "briefing", "description": "resumo do mercado agora"},
    {"command": "semana", "description": "resumo da semana"},
    {"command": "fixar", "description": "registra uma fixação de açúcar"},
    {"command": "ajuda", "description": "lista de comandos"},
]

MSG_MENU = "Menu ativado. Use os botões abaixo ou envie / para ver os comandos."


def _normalizar(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if not unicodedata.combining(c))


def comando_do_rotulo(texto: str) -> str | None:
    """Nome do comando (sem barra) se o texto for exatamente um rótulo do teclado. Senão None."""
    return ROTULOS.get(_normalizar(texto.strip()))


def atualizar_comandos() -> None:
    """Melhor esforço: nunca levanta exceção."""
    try:
        telegram_bot.definir_comandos(COMANDOS_TELEGRAM)
    except Exception as exc:
        logger.warning("Telegram: não foi possível atualizar a lista de comandos (%s)", type(exc).__name__)


def menu(user: dict, chat_id: int, args: str):
    """Comando /menu: mostra o teclado (o webhook o anexa) e atualiza a lista do menu "/"."""
    atualizar_comandos()
    return MSG_MENU, None
