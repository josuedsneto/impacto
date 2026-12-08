"""Alerta enviado ao Telegram: contexto da posição, botões de ação e "Silenciar hoje".

Importado no fim de telegram_comandos (registra os botões) e, na hora do envio, por alertas._enviar.
"""
import re

from fastapi import HTTPException

import alertas
import briefing
import market_cache
import telegram_bot
import telegram_comandos as tc
from exposicao import exposicao_aberta
from routers.painel import _safra_atual
from routers.posicoes import _carregar_safra, _ultimo_fechamento

ERRO_SILENCIADO = "Silenciado pelo usuário"
INVALIDO = "Botão inválido."
CRIAR_RE = re.compile(r"([A-Z0-9=.^-]{1,20}):(acima|abaixo):([0-9]{1,12}\.[0-9]{4})")


# ── Envio do alerta ────────────────────────────────────────────────────────────

def silenciado(db, user_id: str) -> bool:
    """Silenciado hoje (Brasília). Falha na leitura ou migration não aplicada: o alerta sai."""
    try:
        linhas = db.table("preferencias_usuario").select("*").eq("user_id", user_id).execute().data or []
        return bool(linhas) and linhas[0].get("alertas_silenciados_dia") == tc._hoje().isoformat()
    except Exception as exc:
        tc._registrar(exc)
        return False


def _exposicoes(db, user_id: str) -> list[tuple[str, dict]]:
    """(nome, exposição na safra atual) de cada usina do usuário com produção estimada."""
    assoc = db.table("user_usinas").select("usina_id, usinas(nome)").eq("user_id", user_id).execute().data or []
    if not assoc:
        return []
    try:
        sb, _ = _ultimo_fechamento("SB=F")
    except Exception:
        sb = None  # só o dólar em aberto depende do preço
    safra, saida = _safra_atual(tc._hoje()), []
    for a in assoc:
        try:
            posicoes, politica = _carregar_safra(db, a["usina_id"], safra)
            producao = (politica or {}).get("producao_estimada_t")
            if producao:
                nome = (a.get("usinas") or {}).get("nome") or "Usina"
                saida.append((nome, exposicao_aberta(posicoes, producao, sb)))
        except Exception as exc:  # dado ruim numa usina não tira a linha das outras
            tc._registrar(exc)
    return saida


def _contexto(db, regra: dict, cache: dict) -> list[str]:
    ticker, chave = regra["ticker"], ("exposicao", regra["user_id"])
    if ticker not in ("SB=F", "USDBRL=X"):
        return []
    if chave not in cache:  # uma leitura por usuário na rodada, mesmo que falhe
        cache[chave] = []
        cache[chave] = _exposicoes(db, regra["user_id"])
    if ticker == "SB=F":
        return [f"{nome}: {tc._pct(e['pct_fixado'])} da safra fixado, {alertas._num(e['acucar_aberto_t'], 0)} t em aberto."
                for nome, e in cache[chave]]
    return [f"{nome}: US$ {alertas._num(e['usd_aberto'], 0)} em aberto na safra."
            for nome, e in cache[chave] if e["usd_aberto"] is not None]


def montar(db, regra: dict, texto: str, cache: dict) -> tuple[str, dict]:
    """Texto com o contexto da posição e os botões. `cache` vale para a rodada."""
    try:
        linhas = _contexto(db, regra, cache)
    except Exception as exc:
        tc._registrar(exc)
        linhas = []
    if linhas:
        texto += "\n\n" + "\n".join(linhas)
    botoes = [{"text": "Ver posição", "callback_data": "verposicao:"}]
    if regra["ticker"] != alertas.TICKER_POSICAO and alertas.TICKER_RE.fullmatch(regra["ticker"]):
        botoes.append({"text": "Novo alerta", "callback_data": f"novoalerta:{regra['ticker']}"})
    return texto, {"inline_keyboard": [botoes, [{"text": "Silenciar hoje", "callback_data": "silenciar:"}]]}


# ── Botões ─────────────────────────────────────────────────────────────────────

def _ver_posicao(user: dict, chat_id: int, message_id, alvo: str) -> str:
    tc._enviar(chat_id, *tc.COMANDOS["posicao"](user, chat_id, ""))
    return ""


def _novo_alerta(user: dict, chat_id: int, message_id, alvo: str) -> str:
    if not alertas.TICKER_RE.fullmatch(alvo) or alvo == alertas.TICKER_POSICAO:
        return INVALIDO
    nome = tc.NOMES.get(alvo, alvo)
    comando = f"/alerta {next((a for a, t in tc.APELIDOS.items() if t == alvo), alvo)} acima"
    m = briefing._mercado(alvo, tc._hoje())
    spot = m["spot"] if m else 0
    if spot < 0.01:  # sem preço, ou pequeno demais para níveis de quatro casas
        tc._enviar(chat_id, f"Não encontrei o preço de {nome} agora. Para criar um alerta, envie o nível. "
                            f"Ex.: {comando} 10,00")
        return ""
    niveis = {pct: round(spot * (1 + pct / 100), 2 if spot >= 10 else 4) for pct in (2, 5, -2, -5)}
    botoes = [{"text": f"{pct:+d}% ({tc._nivel(nivel)})",
               "callback_data": f"criaralerta:{alvo}:{'acima' if pct > 0 else 'abaixo'}:{nivel:.4f}"}
              for pct, nivel in niveis.items()]
    tc._enviar(
        chat_id,
        f"{nome}: {tc._nivel(spot)} em {alertas._data_br(m['data'])}.\n"
        f"Toque para criar um alerta ou envie o nível. Ex.: {comando} {tc._nivel(niveis[2])}",
        [botoes[:2], botoes[2:]],
    )
    return ""


def _criar_alerta(user: dict, chat_id: int, message_id, alvo: str) -> str:
    m = CRIAR_RE.fullmatch(alvo)
    if not m:
        return INVALIDO
    ticker, direcao, nivel = m.groups()
    try:
        texto = tc._criar_alerta(user, ticker, direcao, float(nivel))
    except HTTPException as exc:  # limite de regras, código sem preço: texto pensado para o usuário
        texto = str(exc.detail)
    tc._seguro(telegram_bot.editar_mensagem, chat_id, message_id, texto, {"inline_keyboard": []})
    return texto.split("\n")[0]


def _silenciar(user: dict, chat_id: int, message_id, alvo: str) -> str:
    try:
        market_cache.supa_client().table("preferencias_usuario").upsert(  # só esta coluna: as preferências ficam
            {"user_id": user["id"], "alertas_silenciados_dia": tc._hoje().isoformat()}, on_conflict="user_id",
        ).execute()
    except Exception as exc:
        tc._registrar(exc)
        return "Não foi possível silenciar os avisos agora."
    tc._seguro(
        tc._enviar, chat_id,
        "Avisos silenciados até o fim do dia. Os alertas de hoje não chegam aqui, mas ficam no histórico do site "
        "e no briefing do dia seguinte.",
        [[{"text": "Reativar avisos", "callback_data": "reativaravisos:"}]],
    )
    return "Avisos silenciados por hoje."


def _reativar(user: dict, chat_id: int, message_id, alvo: str) -> str:
    try:
        market_cache.supa_client().table("preferencias_usuario").update(
            {"alertas_silenciados_dia": None}).eq("user_id", user["id"]).execute()
    except Exception as exc:
        tc._registrar(exc)
        return "Não foi possível reativar os avisos agora."
    tc._seguro(telegram_bot.editar_mensagem, chat_id, message_id, "Avisos reativados.", {"inline_keyboard": []})
    return "Avisos reativados."


tc.BOTOES.update({
    "verposicao": _ver_posicao, "novoalerta": _novo_alerta, "criaralerta": _criar_alerta,
    "silenciar": _silenciar, "reativaravisos": _reativar,
})
