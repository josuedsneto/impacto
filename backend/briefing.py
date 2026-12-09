"""Briefing diário por e-mail e Telegram (alertas-v2, BRF-01 a BRF-03, DEC-24 a DEC-26).

Só recebe quem optou (preferencias_usuario.briefing_email e briefing_telegram). Seções que falham saem como "indisponível".
"""
import html
import logging
import time
from datetime import date, datetime, timedelta, timezone

import alertas
import constantes
import market_cache
import telegram_bot
from focus import fetch_indicator
from market_cache import get_prices
from noticias import buscar_manchetes
from pregao import FERIADOS_ICE

logger = logging.getLogger(__name__)

PAUSA_ENVIO = 0.6  # DEC-24: Resend aceita ~2 req/s no plano gratuito
INDISPONIVEL = "indisponível no momento"
SACAS_POR_T = 20  # saca de 50 kg
# Opt-in de cada canal → coluna com o dia do último envio. Os canais são independentes.
CANAIS = {"briefing_email": "briefing_ultimo_envio", "briefing_telegram": "briefing_telegram_ultimo_envio"}


def ultimo_dia_util_anterior(hoje: date) -> date:
    """DEC-26: segunda pega sexta. Pula fins de semana e feriados do pregão (pregao.FERIADOS_ICE)."""
    d = hoje - timedelta(days=1)
    while d.weekday() >= 5 or d in FERIADOS_ICE:
        d -= timedelta(days=1)
    return d


def _mercado(ticker: str, hoje: date) -> dict | None:
    try:
        linhas = [r for r in get_prices(ticker, hoje - timedelta(days=10), hoje) if r.get("close") is not None]
    except Exception:
        logger.exception("Briefing: falha ao obter %s", ticker)
        return None
    if len(linhas) < 2:
        return None
    (_, anterior), (data, ultimo) = [(r["date"], float(r["close"])) for r in linhas[-2:]]
    return {"spot": ultimo, "var": (ultimo / anterior - 1) * 100, "data": data}


def acucar_em_reais(sb: float, fx: float) -> dict:
    """SB=F (¢/lb) × dólar × fator → R$/t, e R$/saca de 50 kg. Fator: fator_conversao_mtm (22,0462 × 1,04).
    O breakeven_fator_conversao (1,12045) dá R$/saca, por isso não serve aqui."""
    fator = constantes._ler_constantes("fator_conversao_mtm")["fator_conversao_mtm"]
    tonelada = sb * fx * fator
    return {"t": tonelada, "saca": tonelada / SACAS_POR_T}


def texto_acucar_reais(r: dict) -> str:
    return f"Açúcar em reais: R$ {alertas._num(r['t'], 2)}/t (R$ {alertas._num(r['saca'], 2)}/saca)"


def conteudo_comum(hoje: date) -> dict:
    """Seções iguais para todos os destinatários. Montado uma vez por rodada."""
    focus = {}
    for nome in ("Câmbio", "Selic"):
        try:
            focus[nome] = fetch_indicator(nome, str(hoje.year), hoje).get("value")
        except Exception:
            focus[nome] = None
    acucar, dolar = _mercado("SB=F", hoje), _mercado("USDBRL=X", hoje)
    return {
        "acucar": acucar,
        "dolar": dolar,
        "acucar_reais": acucar_em_reais(acucar["spot"], dolar["spot"]) if acucar and dolar else None,
        "focus": focus,
        "manchetes": buscar_manchetes(3),
    }


def _linha_mercado(rotulo: str, m: dict | None) -> str:
    if not m:
        return f"{rotulo}: {INDISPONIVEL}"
    return f"{rotulo}: {alertas._num(m['spot'], 4)} ({m['var']:+.2f}%), último preço de {alertas._data_br(m['data'])}"


def montar(comum: dict, eventos: list[dict], hoje: date, ontem: date) -> tuple[str, str]:
    """Texto simples e HTML simples, com as mesmas seções."""
    f = comum["focus"]
    focus_txt = (
        f"Focus (fim de {hoje.year}): câmbio {alertas._num(f['Câmbio'], 2) if f.get('Câmbio') is not None else INDISPONIVEL}, "
        f"Selic {alertas._num(f['Selic'], 2) + '%' if f.get('Selic') is not None else INDISPONIVEL}"
    )
    manch = comum["manchetes"]
    manch_txt = [f"- {m['title']} ({m['source']})" for m in manch] if manch else [f"Manchetes: {INDISPONIVEL}"]
    alert_txt = [f"- {e['mensagem']}" for e in eventos] or ["Nenhum alerta disparou no último pregão."]

    reais = [texto_acucar_reais(comum["acucar_reais"])] if comum.get("acucar_reais") else []
    linhas = (
        [f"Briefing do mercado, {hoje.strftime('%d/%m/%Y')}", "",
         _linha_mercado("Açúcar (SB=F)", comum["acucar"]),
         _linha_mercado("Dólar (USDBRL=X)", comum["dolar"]),
         *reais,
         focus_txt, "", "Manchetes:", *manch_txt, "",
         f"Alertas de {ontem.strftime('%d/%m/%Y')}:", *alert_txt, "",
         "Faixa de possibilidades e notícias não são recomendação de operação."]
    )
    texto = "\n".join(linhas)

    def li(s: str) -> str:
        return f"<li>{html.escape(s)}</li>"

    html_corpo = (
        f"<h2>Briefing do mercado, {hoje.strftime('%d/%m/%Y')}</h2>"
        f"<p>{html.escape(_linha_mercado('Açúcar (SB=F)', comum['acucar']))}<br>"
        f"{html.escape(_linha_mercado('Dólar (USDBRL=X)', comum['dolar']))}<br>"
        + "".join(f"{html.escape(t)}<br>" for t in reais)
        + f"{html.escape(focus_txt)}</p>"
        f"<h3>Manchetes</h3><ul>{''.join(li(m['title'] + ' (' + m['source'] + ')') for m in manch) if manch else li('Manchetes: ' + INDISPONIVEL)}</ul>"
        f"<h3>Alertas de {ontem.strftime('%d/%m/%Y')}</h3><ul>"
        f"{''.join(li(e['mensagem']) for e in eventos) or li('Nenhum alerta disparou no último pregão.')}</ul>"
        "<p><small>Faixa de possibilidades e notícias não são recomendação de operação.</small></p>"
    )
    return texto, html_corpo


def reservar(db, tabela: str, chave: str, valor, coluna: str, dia: str) -> bool:
    """Marca o dia num update só, antes de enviar. False se outra rodada já marcou: ela é quem envia."""
    return bool(
        db.table(tabela).update({coluna: dia}).eq(chave, valor)
        .or_(f"{coluna}.is.null,{coluna}.neq.{dia}").execute().data
    )


def liberar(db, tabela: str, chave: str, valor, coluna: str, dia: str, anterior) -> None:
    """Desfaz a reserva quando o envio falha, para a próxima rodada tentar de novo."""
    db.table(tabela).update({coluna: anterior}).eq(chave, valor).eq(coluna, dia).execute()


def enviar_briefings(agora: datetime | None = None, pausa: float = PAUSA_ENVIO) -> dict:
    agora = agora or datetime.now(timezone.utc)
    hoje = agora.astimezone(alertas.BRT).date()
    if hoje in FERIADOS_ICE:
        return {"destinatarios": 0, "enviados": 0, "sem_email": 0, "sem_telegram": 0, "erros": 0, "feriado": True}
    ontem = ultimo_dia_util_anterior(hoje)
    db = market_cache.supa_client()
    # select("*"): sem a migration do Telegram aplicada, o e-mail continua funcionando.
    # ponytail: o PostgREST devolve até 1000 linhas; pagine se houver mais usuários que isso
    prefs = db.table("preferencias_usuario").select("*").execute().data or []
    # Idempotente por canal: quem já recebeu hoje não recebe de novo (retry do cron ou disparo manual).
    envios = [
        (p["user_id"], canal, p.get(ultimo)) for p in prefs for canal, ultimo in CANAIS.items()
        if p.get(canal) and p.get(ultimo) != hoje.isoformat()
    ]
    # Um envio por pessoa e canal: quem quer os dois conta duas vezes.
    resumo = {"destinatarios": len(envios), "enviados": 0, "sem_email": 0, "sem_telegram": 0, "erros": 0}
    grupos = [g for g in db.table("telegram_grupos").select("*").execute().data or []
              if g.get("briefing_ultimo_envio") != hoje.isoformat()]
    if not envios and not grupos:
        return resumo

    comum = conteudo_comum(hoje)  # uma vez por rodada (DEC-24)
    if grupos:
        import telegram_grupos  # tardio: telegram_grupos importa este módulo
        resumo["grupos"] = telegram_grupos.enviar_briefings(db, grupos, comum, hoje, ontem)
    emails: dict = {}
    for uid, canal, anterior in envios:
        telegram = canal == "briefing_telegram"
        try:
            destino = alertas._chat_telegram(db, uid) if telegram else alertas._email_do_usuario(db, emails, uid)
            if not destino:
                resumo["sem_telegram" if telegram else "sem_email"] += 1
                continue
            eventos = (
                db.table("alert_events").select("mensagem").eq("user_id", uid)
                .eq("dia", ontem.isoformat()).execute().data or []
            )
            texto, corpo = montar(comum, eventos, hoje, ontem)
            dia, coluna = hoje.isoformat(), CANAIS[canal]
            if not reservar(db, "preferencias_usuario", "user_id", uid, coluna, dia):
                continue  # outra rodada já enviou ou está enviando
            try:
                if telegram:
                    telegram_bot.enviar_mensagem(destino, texto)
                else:
                    alertas.enviar_email(destino, f"Briefing do mercado, {hoje.strftime('%d/%m/%Y')}", texto, corpo)
            except Exception:
                liberar(db, "preferencias_usuario", "user_id", uid, coluna, dia, anterior)
                raise
            resumo["enviados"] += 1
        except Exception as exc:
            if telegram:  # sem traceback: a URL da Bot API leva o token nos logs
                logger.warning("Briefing: falha no envio pelo Telegram: %s", type(exc).__name__)
            else:
                logger.exception("Briefing: falha para um destinatário")
            resumo["erros"] += 1
        time.sleep(pausa)
    return resumo
