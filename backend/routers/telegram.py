"""Vínculo do Telegram por código (alertas-v2, ALE-09, DEC-23).

Usuário gera código na tela e manda `/start CODIGO` ao bot. O webhook valida o secret do header,
consome o código numa única operação e grava o chat_id. Os demais comandos ficam em telegram_comandos.
"""
import hmac
import logging
import os
import re
from datetime import datetime, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.background import BackgroundTask

import market_cache
import telegram_bot
import telegram_comandos
import telegram_grupos
import telegram_teclado
from auth import get_current_user
from limiter import limiter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/telegram", tags=["telegram"])

START_RE = re.compile(r"^/start(?:@\w+)?\s+([A-Za-z0-9]{8})$", re.IGNORECASE)


def _responder(chat_id: int, texto: str, teclado: dict | None = None) -> None:
    """Resposta ao chat. Falha de envio não derruba o webhook (Telegram reenviaria a mensagem)."""
    try:
        telegram_bot.enviar_mensagem(chat_id, texto, reply_markup=teclado)
    except Exception:
        logger.warning("Não foi possível responder ao chat do Telegram")


def vinculado(user_id: str) -> bool:
    db = market_cache.supa_client()
    vinc = db.table("telegram_vinculos").select("chat_id").eq("user_id", user_id).execute().data or []
    return bool(vinc and vinc[0]["chat_id"])


@router.get("/status")
def status(user: Annotated[dict, Depends(get_current_user)]):
    disponivel = telegram_bot.disponivel()
    return {
        "disponivel": disponivel,
        "vinculado": vinculado(user["id"]),
        "username": telegram_bot.username() if disponivel else None,  # sem token, nem chama o Telegram
    }


@router.post("/codigo")
@limiter.limit("5/minute")
def gerar_codigo(request: Request, user: Annotated[dict, Depends(get_current_user)]):
    if not telegram_bot.disponivel():
        raise HTTPException(503, "Telegram indisponível: o bot ainda não está configurado.")
    codigo, expira = telegram_bot.novo_codigo()
    db = market_cache.supa_client()
    db.table("telegram_vinculos").upsert(
        {"user_id": user["id"], "codigo": codigo, "codigo_expira": expira.isoformat()},
        on_conflict="user_id",
    ).execute()
    return {"codigo": codigo, "expira_em": expira.isoformat()}


@router.delete("/vinculo", status_code=204)
def desvincular(user: Annotated[dict, Depends(get_current_user)]):
    db = market_cache.supa_client()
    db.table("telegram_vinculos").delete().eq("user_id", user["id"]).execute()
    return Response(status_code=204)


@router.post("/webhook")
def webhook(
    update: dict,
    x_telegram_bot_api_secret_token: Optional[str] = Header(None),
):
    """Falha fechada: sem TELEGRAM_WEBHOOK_SECRET nada é processado. Responde 200 às mensagens válidas."""
    esperado = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
    if not esperado:
        raise HTTPException(503, "Webhook indisponível: TELEGRAM_WEBHOOK_SECRET não configurado.")
    if not x_telegram_bot_api_secret_token or not hmac.compare_digest(
        x_telegram_bot_api_secret_token.encode(), esperado.encode()
    ):
        raise HTTPException(401, "Segredo do webhook inválido.")

    if telegram_comandos.repetido(update.get("update_id")):
        return {"ok": True}
    callback = update.get("callback_query")
    if isinstance(callback, dict):
        return _depois(telegram_comandos.tratar_botao, callback)

    mensagem = update.get("message")
    chat = mensagem.get("chat") if isinstance(mensagem, dict) else None
    chat_id = chat.get("id") if isinstance(chat, dict) else None
    if not chat_id or not isinstance(chat_id, int):
        return {"ok": True}
    if chat.get("type") != "private":
        return _depois(telegram_grupos.tratar_mensagem, mensagem)

    texto = mensagem.get("text")
    texto = texto.strip() if isinstance(texto, str) else ""
    m = START_RE.match(texto)
    if m:
        try:
            return _vincular(chat_id, m.group(1).upper())
        except Exception as exc:
            logger.warning("Falha ao vincular o Telegram: %s", type(exc).__name__)
            _responder(chat_id, telegram_comandos.MSG_FALHA)
            return {"ok": True}
    rotulo = telegram_teclado.comando_do_rotulo(texto)  # botão do teclado fixo vira o comando
    if rotulo:
        return _depois(telegram_comandos.tratar_comando, chat_id, f"/{rotulo}")
    if telegram_comandos.COMANDO_RE.match(texto):
        return _depois(telegram_comandos.tratar_comando, chat_id, texto)
    return {"ok": True}  # texto que não é comando é ignorado


def _depois(fn, *args) -> JSONResponse:
    """Responde 200 já e executa em seguida (preços e notícias demoram; o Telegram reenviaria)."""
    return JSONResponse({"ok": True}, background=BackgroundTask(fn, *args))


def _vincular(chat_id: int, codigo: str) -> dict:
    db = market_cache.supa_client()
    agora = datetime.now(timezone.utc).isoformat()
    dono = (
        db.table("telegram_vinculos").select("user_id")
        .eq("codigo", codigo).gt("codigo_expira", agora).execute().data or []
    )
    if not dono:
        _responder(chat_id, "Código inválido ou expirado. Gere outro na tela de alertas.")
        return {"ok": True}

    outro = (
        db.table("telegram_vinculos").select("user_id")
        .eq("chat_id", chat_id).neq("user_id", dono[0]["user_id"]).execute().data or []
    )
    if outro:
        _responder(chat_id, "Este Telegram já está vinculado a outra conta.")
        return {"ok": True}

    # Consumo atômico: só grava se o código ainda existe e não expirou.
    try:
        usado = (
            db.table("telegram_vinculos")
            .update({"chat_id": chat_id, "codigo": None, "codigo_expira": None})
            .eq("codigo", codigo).gt("codigo_expira", agora).execute().data or []
        )
    except Exception:  # corrida: outro webhook gravou o mesmo chat_id (UNIQUE)
        _responder(chat_id, "Este Telegram já está vinculado a outra conta.")
        return {"ok": True}
    if usado:
        _responder(chat_id, "Pronto. Alertas por Telegram ativados. Envie /ajuda para ver os comandos.",
                   telegram_teclado.TECLADO)
        return JSONResponse({"ok": True}, background=BackgroundTask(telegram_teclado.atualizar_comandos))
    else:
        _responder(chat_id, "Código inválido ou expirado. Gere outro na tela de alertas.")
    return {"ok": True}
