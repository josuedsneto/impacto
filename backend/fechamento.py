"""Fechamento do dia no Telegram (dias úteis, 18h30): mercado e resultado a mercado da posição da safra.

Só no privado, para quem tem briefing_telegram. Mesmo padrão do resumo_semanal, com base no fechamento anterior.
"""
import logging
import time
from datetime import date, timedelta

import alertas
import briefing
import market_cache
import resumo_semanal as rs
import telegram_bot
import telegram_comandos as tc
from exposicao import FATOR
from pregao import FERIADOS_ICE
from routers.painel import _safra_atual
from routers.posicoes import _carregar_safra, resumo_safra

logger = logging.getLogger(__name__)

ATIVOS = {"SB=F": "{} ¢/lb", "USDBRL=X": "R$ {}"}
COLUNA = "fechamento_ultimo_envio"


def _ativo(ticker: str, hoje: date) -> dict | None:
    """Último fechamento até hoje e o anterior (`base`). None sem dado."""
    try:
        linhas = market_cache.get_prices(ticker, hoje - timedelta(days=10), hoje)
    except Exception:
        logger.exception("Fechamento: falha ao obter %s", ticker)
        return None
    linhas = [r for r in linhas if r.get("close") and date.fromisoformat(r["date"]).weekday() < 5]
    if len(linhas) < 2:
        return None
    return {"base": float(linhas[-2]["close"]), "ultimo": float(linhas[-1]["close"]), "data": linhas[-1]["date"]}


def mercado(hoje: date) -> dict:
    return {t: _ativo(t, hoje) for t in ATIVOS}


def _linha_ativo(ticker: str, m: dict | None, hoje: date) -> str:
    nome = tc.NOMES[ticker]
    if not m:
        return f"{nome}: {briefing.INDISPONIVEL}"
    var = round((m["ultimo"] / m["base"] - 1) * 100, 2)
    texto = f"{nome}: {ATIVOS[ticker].format(tc._nivel(m['ultimo']))}, {'-' if var < 0 else '+'}{tc._pct(abs(var), 2)}"
    if m["data"] != hoje.isoformat():
        return f"{texto} em {alertas._data_br(m['data'])} (sem fechamento hoje)"
    return f"{texto} no dia"


def _posicao(db, user_id: str, hoje: date, sb: dict | None, fx: dict | None) -> list[str]:
    """Resultado a mercado por usina com posição na safra. Lista vazia sem posição."""
    safra = _safra_atual(hoje)
    linhas = []
    for a in db.table("user_usinas").select("usina_id, usinas(id, nome)").eq("user_id", user_id).execute().data or []:
        nome = (a.get("usinas") or {}).get("nome") or "Usina"
        try:
            posicoes, politica = _carregar_safra(db, a["usina_id"], safra)
            if not posicoes:
                continue
            if not (sb and fx):
                linhas.append(f"{nome}: {briefing.INDISPONIVEL}")
                continue
            agora = resumo_safra(posicoes, politica, sb["ultimo"], fx["ultimo"])["mtm_total_rs"]
            antes = resumo_safra(posicoes, politica, sb["base"], fx["base"])["mtm_total_rs"]
            linhas.append(f"{nome}: {rs._rs(agora)} a mercado, {rs._rs(agora - antes)} no dia")
        except Exception:
            logger.exception("Fechamento: falha na posição de uma usina")
            linhas.append(f"{nome}: {briefing.INDISPONIVEL}")
    return ["", f"Posição da safra {safra}", *linhas] if linhas else []


def montar(user_id: str, hoje: date, precos: dict) -> str:
    sb, fx = precos["SB=F"], precos["USDBRL=X"]
    linhas = [f"Fechamento de {hoje:%d/%m/%Y}", "", *[_linha_ativo(t, precos[t], hoje) for t in ATIVOS]]
    if sb and fx:
        linhas.append(f"Açúcar em reais: R$ {alertas._num(FATOR * sb['ultimo'] * fx['ultimo'], 0)}/t")
    return "\n".join([*linhas, *_posicao(market_cache.supa_client(), user_id, hoje, sb, fx)])


def _reservar(db, user_id: str, dia: str) -> bool:
    """Marca o dia num update só; False se outra rodada já marcou. Sem a coluna no banco, levanta exceção."""
    return bool(
        db.table("preferencias_usuario").update({COLUNA: dia}).eq("user_id", user_id).eq("briefing_telegram", True)
        .or_(f"{COLUNA}.is.null,{COLUNA}.neq.{dia}").execute().data
    )


def enviar_fechamentos(pausa: float = briefing.PAUSA_ENVIO) -> dict:
    """Devolve só contagens. Fim de semana e feriado do pregão não enviam."""
    hoje = tc._hoje()
    resumo = {"destinatarios": 0, "enviados": 0, "sem_telegram": 0, "erros": 0}
    if hoje.weekday() >= 5 or hoje in FERIADOS_ICE:
        return {**resumo, "sem_pregao": True}
    dia = hoje.isoformat()
    db = market_cache.supa_client()
    prefs = db.table("preferencias_usuario").select("*").eq("briefing_telegram", True).execute().data or []
    prefs = [p for p in prefs if p.get(COLUNA) != dia]
    resumo["destinatarios"] = len(prefs)
    if not prefs:
        return resumo

    precos = mercado(hoje)
    for p in prefs:
        uid, anterior = p["user_id"], p.get(COLUNA)
        try:
            chat = alertas._chat_telegram(db, uid)  # vínculo privado; grupos não recebem
            if not chat:
                resumo["sem_telegram"] += 1
                continue
            texto = montar(uid, hoje, precos)
            if not _reservar(db, uid, dia):
                continue
            try:
                telegram_bot.enviar_mensagem(chat, texto)
            except Exception:
                db.table("preferencias_usuario").update({COLUNA: anterior}).eq("user_id", uid).eq(COLUNA, dia).execute()
                raise
            resumo["enviados"] += 1
        except Exception as exc:
            tc._registrar(exc)  # só tipo e local: o texto pode trazer a URL com o token
            resumo["erros"] += 1
        time.sleep(pausa)
    return resumo
