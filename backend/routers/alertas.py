"""CRUD de alertas de mercado (.specs/features/alertas). Todas as consultas filtram user_id (DEC-11)."""
import logging
from datetime import date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, ValidationError

import alertas
import market_cache
from auth import get_current_user

router = APIRouter(prefix="/api/alertas", tags=["alertas"])
from limiter import limiter

logger = logging.getLogger(__name__)


class RegraIn(BaseModel):
    tipo: Literal["preco_cruza", "variacao_diaria", "vol_acima", "prob_cruzar", "posicao_limite", "sinal_tecnico"]
    ticker: str = Field(min_length=1, max_length=20)
    params: dict
    canal: Literal["email", "telegram"] = "email"
    cooldown_horas: int = Field(default=24, ge=24, le=720)


class RegraPatch(BaseModel):
    ativo: bool | None = None
    params: dict | None = None  # rodada 3, DEC-30: só prob_cruzar; reavalia o estado


def _validar_regra(body: RegraIn, db, user: dict) -> tuple[str, dict]:
    if body.tipo not in alertas.TIPOS_DISPONIVEIS:
        raise HTTPException(422, "Tipo de alerta desconhecido.")
    try:
        params = alertas.validar_params(body.tipo, body.params)
    except ValidationError:
        raise HTTPException(422, "Parâmetros inválidos para este tipo de alerta.")
    if body.canal == "telegram" and not alertas._chat_telegram(db, user["id"]):
        raise HTTPException(422, "Vincule o Telegram antes de usar este canal.")
    if body.tipo == "posicao_limite":
        if not _membro(db, user["id"], params["usina_id"]):
            raise HTTPException(403, "Usuário não associado a esta usina.")
        return alertas.TICKER_POSICAO, params  # DEC-22
    ticker = body.ticker.strip().upper()
    if not alertas.TICKER_RE.match(ticker):
        raise HTTPException(422, "Código de ativo inválido. Use letras, números, '=', '.', '^' ou '-' (ex.: SB=F, ^BVSP).")
    if ticker not in alertas.NOME_ATIVO:
        _confirmar_preco(ticker)  # código fora da lista conhecida: precisa ter preço recente no Yahoo
    return ticker, params


def _confirmar_preco(ticker: str) -> None:
    """Criar alerta de código desconhecido: o Yahoo precisa ter um fechamento recente para ele.

    Vazio do Yahoo e Yahoo fora do ar dão o mesmo resultado (market_cache engole a falha), então a
    recusa é uma só e neutra. Esquece a memória de falha do ticker, para a próxima tentativa consultar de novo.
    """
    hoje = datetime.now(alertas.BRT).date()
    try:
        linhas = market_cache.get_prices(ticker, hoje - timedelta(days=alertas.JANELA_DIAS), hoje)
    except Exception:
        logger.exception("Falha ao consultar preço de %s na criação de alerta", ticker)
        raise HTTPException(503, f"Não foi possível consultar o preço de {ticker} agora. Tente de novo em instantes.")
    fech = alertas._fechamentos(linhas)
    if fech and (hoje - date.fromisoformat(fech[-1][0])).days <= alertas.DIAS_DADO_VELHO:
        return
    market_cache.esquecer_falha(ticker)
    raise HTTPException(422, f"Não foi possível confirmar o preço de {ticker} no Yahoo Finance. Confira o código ou tente de novo em alguns minutos.")


def _membro(db, user_id: str, usina_id: str) -> bool:
    return alertas._membro(db, user_id, usina_id)


def _regra_do_usuario(db, rule_id: UUID, user: dict) -> dict:
    linhas = (
        db.table("alert_rules").select("*")
        .eq("id", str(rule_id)).eq("user_id", user["id"]).execute().data or []
    )
    if not linhas:
        raise HTTPException(404, "Alerta não encontrado.")
    return linhas[0]


@router.get("")
def listar(user: Annotated[dict, Depends(get_current_user)]):
    db = market_cache.supa_client()
    return db.table("alert_rules").select("*").eq("user_id", user["id"]).execute().data or []


@router.post("", status_code=201)
@limiter.limit("30/minute")
def criar(request: Request, body: RegraIn, user: Annotated[dict, Depends(get_current_user)]):
    return criar_regra(body, user)


def criar_regra(body: RegraIn, user: dict, grupo_chat_id: int | None = None) -> dict:
    """Regras de criação, as mesmas para a API e para o bot do Telegram (que pode criar para um grupo)."""
    db = market_cache.supa_client()
    ticker, params = _validar_regra(body, db, user)
    atuais = db.table("alert_rules").select("id").eq("user_id", user["id"]).execute().data or []
    if len(atuais) >= alertas.MAX_REGRAS_POR_USUARIO:
        raise HTTPException(400, "Limite de 20 alertas por conta atingido. Apague um alerta para criar outro.")
    if body.tipo == "prob_cruzar":
        msg = alertas.ja_cruzado(ticker, params["direcao"], params["nivel"], datetime.now(alertas.BRT).date())
        if msg:
            raise HTTPException(422, msg)  # DEC-30
    criada = (
        db.table("alert_rules")
        .insert({"user_id": user["id"], "tipo": body.tipo, "ticker": ticker, "params": params,
                 "canal": body.canal, "cooldown_horas": body.cooldown_horas, "ativo": True,
                 **({"grupo_chat_id": grupo_chat_id} if grupo_chat_id is not None else {})})
        .execute().data[0]
    )
    alertas.inicializar_estado(db, criada)  # DEC-04
    return _regra_do_usuario(db, UUID(criada["id"]), user)


@router.patch("/{rule_id}")
def alterar(rule_id: UUID, body: RegraPatch, user: Annotated[dict, Depends(get_current_user)]):
    db = market_cache.supa_client()
    regra = _regra_do_usuario(db, rule_id, user)
    if body.ativo is None and body.params is None:
        raise HTTPException(422, "Informe 'ativo' ou 'params'.")
    if body.params is not None:
        # DEC-30: editar parâmetros só para prob_cruzar. Mudou o nível, o estado antigo não vale mais.
        if regra["tipo"] != "prob_cruzar":
            raise HTTPException(422, "Só é possível editar os parâmetros de chance de cruzar um nível.")
        try:
            params = alertas.validar_params(regra["tipo"], body.params)
        except ValidationError:
            raise HTTPException(422, "Parâmetros inválidos para este tipo de alerta.")
        msg = alertas.ja_cruzado(regra["ticker"], params["direcao"], params["nivel"], datetime.now(alertas.BRT).date())
        if msg:
            raise HTTPException(422, msg)
        regra = {**regra, "params": params, "ultimo_estado": None}
        db.table("alert_rules").update({"params": params, "ultimo_estado": None}).eq("id", regra["id"]).eq("user_id", user["id"]).execute()
    if body.ativo is not None:
        db.table("alert_rules").update({"ativo": body.ativo}).eq("id", regra["id"]).eq("user_id", user["id"]).execute()
        if body.ativo and not regra["ativo"]:
            db.table("alert_rules").update({"ultimo_estado": None}).eq("id", regra["id"]).eq("user_id", user["id"]).execute()
            regra = {**regra, "ultimo_estado": None}
            alertas.inicializar_estado(db, {**regra, "ativo": True})  # DEC-04: reativar reavalia, sem disparar
            return _regra_do_usuario(db, rule_id, user)
    if body.params is not None and (body.ativo if body.ativo is not None else regra.get("ativo")):
        alertas.inicializar_estado(db, {**regra, "ativo": True})  # DEC-04: novo nível, reavalia sem disparar
    return _regra_do_usuario(db, rule_id, user)


@router.delete("/{rule_id}", status_code=204)
def apagar(rule_id: UUID, user: Annotated[dict, Depends(get_current_user)]):
    db = market_cache.supa_client()
    regra = _regra_do_usuario(db, rule_id, user)
    db.table("alert_rules").delete().eq("id", regra["id"]).eq("user_id", user["id"]).execute()
    return Response(status_code=204)


@router.get("/eventos")
def eventos(user: Annotated[dict, Depends(get_current_user)], rule_id: UUID | None = None):
    db = market_cache.supa_client()
    if rule_id:
        _regra_do_usuario(db, rule_id, user)
    consulta = db.table("alert_events").select("*").eq("user_id", user["id"])
    if rule_id:
        consulta = consulta.eq("rule_id", str(rule_id))
    return consulta.order("created_at", desc=True).limit(100).execute().data or []


@router.post("/{rule_id}/testar")
@limiter.limit("20/minute")
def testar(request: Request, rule_id: UUID, user: Annotated[dict, Depends(get_current_user)]):
    """DEC-08: avalia agora, sem gravar estado, evento nem e-mail."""
    db = market_cache.supa_client()
    regra = _regra_do_usuario(db, rule_id, user)
    hoje = datetime.now(alertas.BRT).date()
    if regra["tipo"] == "posicao_limite":
        try:
            condicao, valor, msg = alertas._avaliar_posicao_regra(db, regra)
        except alertas.PermissaoPerdida:
            raise HTTPException(403, "Usuário não associado a esta usina.")
        except alertas.DadosInsuficientes:
            raise HTTPException(400, "Sem política de hedge ou produção estimada para esta safra.")
        return {"condicao": condicao, "valor": valor, "mensagem": msg, "ultimo_dado": None}
    try:
        linhas = market_cache.get_prices(regra["ticker"], hoje - timedelta(days=alertas.JANELA_DIAS), hoje)
    except Exception:
        raise HTTPException(503, f"Não foi possível obter os preços de {regra['ticker']} agora. Tente novamente em alguns minutos.")
    try:
        condicao, valor, msg = alertas.avaliar(regra, linhas, hoje)
    except alertas.DadosInsuficientes:
        raise HTTPException(400, f"Dados insuficientes para {regra['ticker']}.")
    return {"condicao": condicao, "valor": valor, "mensagem": msg, "ultimo_dado": linhas[-1]["date"]}
