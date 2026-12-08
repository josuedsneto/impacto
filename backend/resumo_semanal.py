"""Resumo semanal pelo Telegram: job de sexta (quem tem briefing_telegram) e comando /semana.

A semana vai de segunda a sexta; no sábado e no domingo vale a que terminou. Datas sempre de Brasília.
"""
import logging
import time
from datetime import date, timedelta

import alertas
import briefing
import market_cache
import telegram_bot
import telegram_comandos as tc  # tc importa este módulo só dentro do /semana (evita import circular)
from exposicao import conta_acucar
from politica_hedge import situacao
from routers.painel import _safra_atual
from routers.posicoes import _carregar_safra, resumo_safra

logger = logging.getLogger(__name__)

ATIVOS = {"SB=F": "{} ¢/lb", "USDBRL=X": "R$ {}", "CL=F": "US$ {}"}
COLUNA = "resumo_semanal_ultimo_envio"
MSG_LIMITE = "Você acabou de pedir o resumo da semana. Aguarde alguns minutos para pedir de novo."


def _semana(hoje: date) -> tuple[date, date]:
    """Segunda-feira da semana e o último dia dela até hoje (no máximo a sexta)."""
    segunda = hoje - timedelta(days=hoje.weekday())
    return segunda, min(hoje, segunda + timedelta(days=4))


# ── Mercado ────────────────────────────────────────────────────────────────────

def _ativo(ticker: str, hoje: date) -> dict | None:
    """Fechamentos da semana e o último anterior a ela (`base`). None sem dado."""
    segunda, fim = _semana(hoje)
    try:
        linhas = market_cache.get_prices(ticker, segunda - timedelta(days=10), fim)
    except Exception:
        logger.exception("Resumo semanal: falha ao obter %s", ticker)
        return None
    # Barra datada de fim de semana (o câmbio às vezes tem) não é fechamento.
    linhas = [r for r in linhas if r.get("close") and date.fromisoformat(r["date"]).weekday() < 5]
    antes = [float(r["close"]) for r in linhas if r["date"] < segunda.isoformat()]
    if not antes:
        return None
    na_semana = [float(r["close"]) for r in linhas if r["date"] >= segunda.isoformat()]
    return {"base": antes[-1], "semana": na_semana, "ultimo": (na_semana or antes)[-1], "data": linhas[-1]["date"]}


def mercado(hoje: date) -> dict:
    return {t: _ativo(t, hoje) for t in ATIVOS}


def _linha_ativo(ticker: str, m: dict | None) -> str:
    nome, formato = tc.NOMES[ticker], ATIVOS[ticker]
    if not m:
        return f"{nome}: {briefing.INDISPONIVEL}"
    preco = f"{nome}: {formato.format(tc._nivel(m['ultimo']))} em {alertas._data_br(m['data'])}"
    if not m["semana"]:
        return f"{preco} (sem fechamento nesta semana)"
    var = round((m["ultimo"] / m["base"] - 1) * 100, 2)
    return (f"{preco}, {'-' if var < 0 else '+'}{tc._pct(abs(var), 2)} na semana "
            f"(mín. {tc._nivel(min(m['semana']))}, máx. {tc._nivel(max(m['semana']))})")


# ── Posição ────────────────────────────────────────────────────────────────────

def _rs(x: float) -> str:
    x = round(x)
    return f"{'-' if x < 0 else '+'}R$ {alertas._num(abs(x), 0)}"


def _t(x: float) -> str:
    return alertas._num(max(x, 0), 2).rstrip("0").rstrip(",") + " t"


def _linhas_usina(nome: str, posicoes: list[dict], politica: dict | None, sb: dict | None, fx: dict | None) -> list[str]:
    s = situacao(posicoes, politica)
    linhas = []
    if s["status"] == "sem_politica":
        linhas.append(f"{nome}: sem política de hedge cadastrada")
    elif s["status"] == "sem_producao":
        linhas.append(f"{nome}: sem produção estimada na política")
    else:
        minimo = s["minimo_pct"] or 0
        maximo = 100 if s["maximo_pct"] is None else s["maximo_pct"]
        linhas.append(f"{nome}: {tc._pct(s['pct_fixado'])} fixado, {s['status']} da política "
                      f"({tc._pct(minimo)} a {tc._pct(maximo)})")
        producao, fixado = s["producao_estimada_t"], sum(p["volume"] for p in posicoes if conta_acucar(p))
        falta = f"{_t(producao - fixado)} até a produção estimada"
        if s["status"] == "abaixo":
            falta = f"{_t(producao * minimo / 100 - fixado)} até o mínimo da política e {falta}"
        linhas.append(f"Falta fixar: {falta}")

    if not posicoes:
        return linhas
    if not (sb and fx):
        return [*linhas, f"Resultado a mercado das posições: {briefing.INDISPONIVEL}"]
    # Sem o modelo de opções (como no painel): os dois valores saem pelo mesmo método, só os preços mudam.
    agora = resumo_safra(posicoes, politica, sb["ultimo"], fx["ultimo"])["mtm_total_rs"]
    opcoes = any(p["instrumento"].startswith("opcao") for p in posicoes)
    linhas.append(f"Resultado a mercado das posições: {_rs(agora)}{' (opções pelo valor intrínseco)' if opcoes else ''}")
    if sb["semana"] and fx["semana"]:
        antes = resumo_safra(posicoes, politica, sb["base"], fx["base"])["mtm_total_rs"]
        linhas.append(f"Efeito dos preços na semana: {_rs(agora - antes)} "
                      "(as posições atuais aos preços de agora contra os de antes da semana)")
    else:
        linhas.append("Efeito dos preços na semana: ainda sem fechamento do açúcar ou do dólar")
    return linhas


def _usinas(db, user_id: str, hoje: date, precos: dict) -> list[str]:
    assoc = db.table("user_usinas").select("usina_id, usinas(id, nome)").eq("user_id", user_id).execute().data or []
    if not assoc:
        return []
    safra = _safra_atual(hoje)
    linhas = ["", f"Posição da safra {safra}"]
    for a in assoc:
        nome = (a.get("usinas") or {}).get("nome") or "Usina"
        try:
            posicoes, politica = _carregar_safra(db, a["usina_id"], safra)
            bloco = _linhas_usina(nome, posicoes, politica, precos["SB=F"], precos["USDBRL=X"])
        except Exception:
            logger.exception("Resumo semanal: falha na posição de uma usina")
            bloco = [f"{nome}: {briefing.INDISPONIVEL}"]
        linhas += ["", *bloco]
    return linhas


# ── Mensagem ───────────────────────────────────────────────────────────────────

def linhas_mercado(hoje: date, precos: dict) -> list[str]:
    segunda, fim = _semana(hoje)
    return [f"Resumo da semana, {segunda:%d/%m} a {fim:%d/%m/%Y}", "", *[_linha_ativo(t, precos[t]) for t in ATIVOS]]


def montar(user_id: str, hoje: date, precos: dict) -> str:
    db = market_cache.supa_client()
    segunda, _ = _semana(hoje)
    n = len(
        db.table("alert_events").select("id").eq("user_id", user_id)
        .gte("dia", segunda.isoformat()).lte("dia", hoje.isoformat()).execute().data or []
    )
    disparos = {0: "Nenhum alerta seu disparou na semana.", 1: "1 alerta seu disparou na semana."}
    return "\n".join([
        *linhas_mercado(hoje, precos),
        *_usinas(db, user_id, hoje, precos), "",
        disparos.get(n, f"{n} alertas seus dispararam na semana."),
    ])


def comando(user: dict, chat_id: int) -> tuple[str, None]:
    if tc._excesso("semana", chat_id, tc.LIMITE_BRIEFING):
        return MSG_LIMITE, None
    hoje = tc._hoje()
    return montar(user["id"], hoje, mercado(hoje)), None


# ── Job ────────────────────────────────────────────────────────────────────────

def _reservar(db, user_id: str, dia: str) -> bool:
    """Marca o dia num update só; False se outra rodada já marcou. Sem a coluna no banco, levanta exceção."""
    return bool(
        db.table("preferencias_usuario").update({COLUNA: dia}).eq("user_id", user_id).eq("briefing_telegram", True)
        .or_(f"{COLUNA}.is.null,{COLUNA}.neq.{dia}").execute().data
    )


def enviar_resumos(pausa: float = briefing.PAUSA_ENVIO) -> dict:
    """Devolve só contagens: a resposta aparece no log público do GitHub Actions."""
    hoje = tc._hoje()
    dia = hoje.isoformat()
    db = market_cache.supa_client()
    prefs = db.table("preferencias_usuario").select("*").eq("briefing_telegram", True).execute().data or []
    prefs = [p for p in prefs if p.get(COLUNA) != dia]
    resumo = {"destinatarios": len(prefs), "enviados": 0, "sem_telegram": 0, "erros": 0}
    if not prefs:
        return resumo

    precos = mercado(hoje)  # uma vez por rodada
    for p in prefs:
        uid, anterior = p["user_id"], p.get(COLUNA)
        try:
            chat = alertas._chat_telegram(db, uid)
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
