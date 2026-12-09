"""Comandos do bot do Telegram: /cotacao, /alerta, /alertas, /posicao, /briefing, /semana e /ajuda.

O backend usa a service role (ignora o RLS): a pessoa é só o user_id vinculado ao chat_id, e toda
consulta filtra por ele. Tudo aqui roda depois da resposta do webhook e nunca levanta exceção.
"""
import logging
import math
import re
import threading
import time
import traceback
import unicodedata
from collections import OrderedDict
from datetime import datetime
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError

import alertas
import briefing
import market_cache
import telegram_bot
import telegram_teclado
from routers import alertas as rotas_alertas
from routers.painel import secao_posicoes

logger = logging.getLogger(__name__)

COMANDO_RE = re.compile(r"^/([^\s@/]+)(?:@\w+)?(?:\s+(.*))?$", re.DOTALL)
# Como na tela (parseNumero): com vírgula, o ponto é milhar; sem vírgula, o ponto é decimal.
NUMERO_RE = re.compile(r"^(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)(?:,[0-9]+)?$|^[0-9]+\.[0-9]+$")
ALERTA_RE = re.compile(r"^(.+?)\s+(acima|abaixo)\s+(?:de\s+)?(\S+)$", re.IGNORECASE)

NOMES = {
    "SB=F": "Açúcar", "USDBRL=X": "Dólar", "CL=F": "Petróleo WTI", "BZ=F": "Petróleo Brent", "EURBRL=X": "Euro",
    "ZC=F": "Milho", "KC=F": "Café", "ZS=F": "Soja", "ZW=F": "Trigo", "CT=F": "Algodão", "GC=F": "Ouro",
    "NG=F": "Gás natural", "^BVSP": "Ibovespa", "BTC-USD": "Bitcoin",
}
APELIDOS = {
    "acucar": "SB=F", "dolar": "USDBRL=X", "petroleo": "CL=F", "wti": "CL=F", "brent": "BZ=F", "euro": "EURBRL=X",
    "milho": "ZC=F", "cafe": "KC=F", "soja": "ZS=F", "trigo": "ZW=F", "algodao": "CT=F", "ouro": "GC=F",
    "gas": "NG=F", "ibovespa": "^BVSP", "bitcoin": "BTC-USD",
}

AJUDA = (
    "Comandos do bot:\n\n"
    "/cotacao: preço do açúcar, do dólar e do petróleo\n"
    "/alerta: cria um alerta de preço. Ex.: /alerta dolar acima 5,80\n"
    "/alertas: lista os seus alertas, para pausar ou apagar\n"
    "/posicao: % fixado da safra contra a política de cada usina\n"
    "/fixar: registra uma fixação de açúcar. Ex.: /fixar 500t 18,20\n"
    "/briefing: envia o resumo do mercado agora\n"
    "/menu: mostra os botões de atalho\n"
    "/semana: resumo da semana: mercado, posição e quanto falta fixar\n"
    "/ajuda: mostra esta lista\n\n"
    "Em grupos: adicione o bot e envie /conectar no grupo. Posição e fixação ficam só aqui."
)
USO_ALERTA = (
    "Não entendi o alerta. Use: /alerta ativo acima|abaixo nível\n"
    "Ex.: /alerta dolar acima 5,80\n\n"
    "Ativos: " + ", ".join(APELIDOS) + " ou um código do Yahoo (ex.: SB=F)."
)
MSG_VINCULE = (
    "Este Telegram ainda não está vinculado. Entre no Impacto, abra a tela de alertas, "
    "gere um código e envie aqui: /start CODIGO"
)
MSG_FALHA = "Não foi possível concluir agora. Tente novamente em alguns minutos."
MSG_LIMITE = "Muitos comandos seguidos. Aguarde um minuto e tente de novo."
MSG_LIMITE_BRIEFING = "Você acabou de pedir o briefing. Aguarde alguns minutos para pedir de novo."
MSG_DESCONHECIDO = "Não conheço esse comando. Envie /ajuda para ver a lista."

LIMITE_TEXTO = 2000       # Telegram: 4096 unidades UTF-16; 2000 caracteres cabem mesmo se todos forem emoji
LIMITE_COMANDOS = (20, 60)   # por chat: máximo, janela em segundos
LIMITE_BRIEFING = (2, 300)
MAX_MEMORIA = 2000

# ponytail: memória por processo (produção roda 1 worker); tabela no Supabase se houver mais de um.
_trava = threading.Lock()
_updates: OrderedDict[int, None] = OrderedDict()
_usos: OrderedDict[tuple, list[float]] = OrderedDict()


def repetido(update_id) -> bool:
    """True se este update já chegou (o Telegram reenvia). Sem id inteiro não há como saber."""
    if not isinstance(update_id, int):
        return False
    with _trava:
        if update_id in _updates:
            return True
        _updates[update_id] = None
        if len(_updates) > MAX_MEMORIA:
            _updates.popitem(last=False)
        return False


def _excesso(tipo: str, chat_id: int, limite: tuple[int, int]) -> int:
    """0 se está dentro do limite; 1 no primeiro uso que passou; 2 nos seguintes (já foi avisado)."""
    maximo, janela = limite
    agora = time.monotonic()
    with _trava:
        usos = [t for t in _usos.pop((tipo, chat_id), []) if agora - t < janela]
        n = len(usos)
        if n <= maximo:
            usos.append(agora)
        _usos[(tipo, chat_id)] = usos
        if len(_usos) > MAX_MEMORIA:
            _usos.popitem(last=False)
    return max(0, n - maximo + 1)


# ── Envio ──────────────────────────────────────────────────────────────────────

def _registrar(exc: Exception) -> None:
    """Só tipo e local: o texto da exceção pode trazer a URL da Bot API, que contém o token."""
    quadro = traceback.extract_tb(exc.__traceback__)[-1]
    logger.warning("Telegram: %s em %s:%s", type(exc).__name__, quadro.filename, quadro.lineno)


def _seguro(fn, *args, **kwargs) -> None:
    try:
        fn(*args, **kwargs)
    except Exception as exc:
        _registrar(exc)


def _partes(texto: str) -> list[str]:
    """Divide o texto longo, de preferência em quebras de linha."""
    partes = []
    while len(texto) > LIMITE_TEXTO:
        corte = texto.rfind("\n", 1, LIMITE_TEXTO)
        corte = corte if corte > 0 else LIMITE_TEXTO
        partes.append(texto[:corte])
        texto = texto[corte:].lstrip("\n")
    return [p for p in [*partes, texto] if p.strip()]


def _enviar(chat_id: int, texto: str, botoes: list | None = None, teclado: dict | None = None) -> None:
    partes = _partes(texto)
    for i, parte in enumerate(partes, start=1):
        if botoes and i == len(partes):
            telegram_bot.enviar_mensagem(chat_id, parte, reply_markup={"inline_keyboard": botoes})
        elif teclado and i == len(partes):
            telegram_bot.enviar_mensagem(chat_id, parte, reply_markup=teclado)
        else:
            telegram_bot.enviar_mensagem(chat_id, parte)


# ── Formatação e leitura ───────────────────────────────────────────────────────

def _normalizar(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if not unicodedata.combining(c))


def _numero(s: str) -> float | None:
    """Positivo e finito, em formato brasileiro ou com ponto decimal. None se inválido."""
    if not NUMERO_RE.match(s) or re.match(r"^[0-9]{1,3}\.[0-9]{3}$", s):  # 130.000: milhar ou decimal? recusa
        return None
    x = float(s.replace(".", "").replace(",", ".") if "," in s or s.count(".") > 1 else s)
    return x if math.isfinite(x) and x > 0 else None


def _nivel(x: float) -> str:
    """Duas a quatro casas: 5,80 e 5,8125."""
    inteiro, dec = alertas._num(float(x), 4).split(",")
    return f"{inteiro},{dec.rstrip('0').ljust(2, '0')}"


def _pct(x: float, casas: int = 1) -> str:
    return f"{alertas._num(float(x), casas)}%"


def _descrever(regra: dict) -> str:
    tipo, p = regra["tipo"], regra["params"]
    ativo = NOMES.get(regra["ticker"], regra["ticker"])
    if tipo == "preco_cruza":
        return f"{ativo} {p['direcao']} de {_nivel(p['nivel'])}"
    if tipo == "variacao_diaria":
        return f"{ativo}: variação no dia de {_pct(p['pct'])} ou mais"
    if tipo == "vol_acima":
        return f"{ativo}: volatilidade acima de {_pct(p['pct'])}"
    if tipo == "prob_cruzar":
        return (f"{ativo}: chance de {_pct(p['prob'] * 100)} ou mais de ir {p['direcao']} de {_nivel(p['nivel'])} "
                f"em até {p['horizonte']} dias úteis")
    if tipo == "posicao_limite":
        return f"Safra {p['safra']}: % fixado fora da política"
    if tipo == "sinal_tecnico":
        return f"{ativo}: sinal de {p['sentido']} ({alertas.NOME_SINAL.get(p['indicador'], p['indicador'])})"
    return ativo


def _hoje():
    return datetime.now(alertas.BRT).date()


# ── Comandos: devolvem (texto, botões) ─────────────────────────────────────────

def _usuario(chat_id: int) -> dict | None:
    linhas = (
        market_cache.supa_client().table("telegram_vinculos").select("user_id")
        .eq("chat_id", chat_id).execute().data or []
    )
    return {"id": linhas[0]["user_id"]} if linhas else None


def _cotacao(user: dict, chat_id: int, args: str):
    linhas = []
    mercados = {t: briefing._mercado(t, _hoje()) for t in ("SB=F", "USDBRL=X", "CL=F")}
    for ticker, formato in (("SB=F", "{} ¢/lb"), ("USDBRL=X", "R$ {}"), ("CL=F", "US$ {}")):
        m = mercados[ticker]
        if not m:
            linhas.append(f"{NOMES[ticker]}: {briefing.INDISPONIVEL}")
            continue
        sinal = "-" if m["var"] < 0 else "+"
        linhas.append(f"{NOMES[ticker]}: {formato.format(_nivel(m['spot']))} "
                      f"({sinal}{_pct(abs(m['var']), 2)}) em {alertas._data_br(m['data'])}")
    sb, fx = mercados["SB=F"], mercados["USDBRL=X"]
    if sb and fx:  # logo após açúcar e dólar
        linhas.insert(2, briefing.texto_acucar_reais(briefing.acucar_em_reais(sb["spot"], fx["spot"])))
    return "\n".join(linhas), None


def _alerta(user: dict, chat_id: int, args: str, grupo_chat_id: int | None = None):
    m = ALERTA_RE.match(args)
    nivel = _numero(m.group(3)) if m else None
    if nivel is None:
        return USO_ALERTA, None
    ativo, direcao = m.group(1), m.group(2).lower()
    return _criar_alerta(user, APELIDOS.get(_normalizar(ativo), ativo), direcao, nivel, grupo_chat_id), None


def _criar_alerta(user: dict, ticker: str, direcao: str, nivel: float, grupo_chat_id: int | None = None) -> str:
    """Cria o alerta de preço pelo Telegram e devolve o texto do resultado."""
    try:
        body = rotas_alertas.RegraIn(tipo="preco_cruza", ticker=ticker,
                                     params={"nivel": nivel, "direcao": direcao}, canal="telegram")
    except ValidationError:
        return USO_ALERTA
    regra = rotas_alertas.criar_regra(body, user, grupo_chat_id)
    texto = f"Alerta criado: {_descrever(regra)}."
    if regra.get("ultimo_estado") is True:
        volta = "abaixo" if direcao == "acima" else "acima"
        texto += (f"\n\nO preço já está {direcao} desse nível. O alerta só dispara quando o preço voltar "
                  f"para {volta} dele e cruzar de novo.")
    elif regra.get("ultimo_estado") is None:
        texto += f"\n\nNão encontrei preço de {regra['ticker']} agora. Confira se o código está certo."
    return texto


def _alertas(user: dict, chat_id: int, args: str):
    regras = sorted(rotas_alertas.listar(user), key=lambda r: r.get("created_at") or "")
    if not regras:
        return "Você não tem alertas. Para criar um: /alerta dolar acima 5,80", None
    linhas, botoes = ["Seus alertas:", ""], []
    for i, r in enumerate(regras, start=1):
        do_grupo = r.get("grupo_chat_id") is not None
        linhas.append(f"{i}. {_descrever(r)} ({'ativo' if r['ativo'] else 'pausado'}){' (grupo)' if do_grupo else ''}")
        if do_grupo:
            continue  # pausar e apagar, só no grupo ou no site
        botoes.append([
            {"text": f"{'Pausar' if r['ativo'] else 'Reativar'} {i}",
             "callback_data": f"{'pausar' if r['ativo'] else 'reativar'}:{r['id']}"},
            {"text": f"Apagar {i}", "callback_data": f"apagar:{r['id']}"},
        ])
    return "\n".join(linhas), botoes


def _posicao(user: dict, chat_id: int, args: str):
    usinas = secao_posicoes(user, _hoje())  # a mesma seção do painel: filtra por user_usinas
    if not usinas:
        return "Você não está associado a nenhuma usina.", None
    linhas = [f"Posição da safra {usinas[0]['safra']}", ""]
    for u in usinas:
        faixa = (f"da política ({_pct(u['minimo_pct'] or 0)} a "
                 f"{_pct(100 if u['maximo_pct'] is None else u['maximo_pct'])})")
        if u["status"] in ("abaixo", "dentro", "acima"):
            texto = f"{_pct(u['pct_fixado'])} fixado, {u['status']} {faixa}"
        elif u["status"] == "sem_politica":
            texto = "sem política de hedge cadastrada"
        elif u["status"] == "sem_producao":
            texto = "sem produção estimada na política"
        else:
            texto = briefing.INDISPONIVEL
        linhas.append(f"{u['usina_nome'] or 'Usina'}: {texto}")
    return "\n".join(linhas), None


def _briefing(user: dict, chat_id: int, args: str):
    if _excesso("briefing", chat_id, LIMITE_BRIEFING):
        return MSG_LIMITE_BRIEFING, None
    hoje = _hoje()
    ontem = briefing.ultimo_dia_util_anterior(hoje)
    eventos = (
        market_cache.supa_client().table("alert_events").select("mensagem")
        .eq("user_id", user["id"]).eq("dia", ontem.isoformat()).execute().data or []
    )
    return _texto_briefing(eventos, hoje, ontem), None


def _texto_briefing(eventos: list[dict], hoje, ontem, comum: dict | None = None) -> str:
    texto, _ = briefing.montar(comum or briefing.conteudo_comum(hoje), eventos, hoje, ontem)
    return re.sub(r"([+-]\d+)\.(\d+%)", r"\1,\2", texto)  # variação sai com ponto decimal em montar


def _semana(user: dict, chat_id: int, args: str):
    import resumo_semanal  # ele importa este módulo
    return resumo_semanal.comando(user, chat_id)


COMANDOS = {
    "cotacao": _cotacao, "alerta": _alerta, "alertas": _alertas, "posicao": _posicao, "briefing": _briefing,
    "menu": telegram_teclado.menu,
    "semana": _semana,
}


def _executar(chat_id: int, nome: str, args: str):
    """(texto, botoes, vinculado). O teclado fixo só vai a quem está vinculado."""
    user = _usuario(chat_id)
    if nome in ("ajuda", "help", "start"):
        return AJUDA, None, user is not None
    if not user:
        return MSG_VINCULE, None, False
    comando = COMANDOS.get(nome)
    if not comando:
        return MSG_DESCONHECIDO, None, True
    return (*comando(user, chat_id, args), True)


def tratar_comando(chat_id: int, texto: str) -> None:
    excesso = _excesso("geral", chat_id, LIMITE_COMANDOS)
    if excesso:
        if excesso == 1:  # avisa uma vez; depois fica em silêncio
            _seguro(_enviar, chat_id, MSG_LIMITE)
        return
    nome, args = COMANDO_RE.match(texto).groups()
    resposta, botoes, vinculado = MSG_FALHA, None, False
    try:
        resposta, botoes, vinculado = _executar(chat_id, _normalizar(nome), (args or "").strip())
    except HTTPException as exc:  # texto em português, pensado para o usuário
        resposta = str(exc.detail)
    except Exception as exc:
        _registrar(exc)
    teclado = telegram_teclado.TECLADO if vinculado and not botoes else None
    _seguro(_enviar, chat_id, resposta, botoes, teclado)


# ── Botões (callback_query) ────────────────────────────────────────────────────

# ação → função(user, chat_id, message_id, alvo) que devolve o aviso curto. callback_data: "ação:alvo", até 64 bytes.
BOTOES = {}

def _acao_botao(chat_id: int, message_id, dados: str) -> str:
    """Executa o botão e devolve o aviso curto. Regra de outra pessoa dá o mesmo 404 de uma inexistente."""
    user = _usuario(chat_id)
    if not user:
        return MSG_VINCULE
    acao, _, alvo = dados.partition(":")
    if acao in BOTOES:
        return BOTOES[acao](user, chat_id, message_id, alvo)
    try:
        rule_id = UUID(alvo)
    except ValueError:
        return "Botão inválido."

    if acao in ("pausar", "reativar", "apagar", "confirmar"):
        minhas = [r for r in rotas_alertas.listar(user) if r["id"] == str(rule_id)]
        if minhas and minhas[0].get("grupo_chat_id") is not None:
            return "Este alerta é de um grupo. Use /alertas no grupo ou o site."
    if acao in ("pausar", "reativar"):
        rotas_alertas.alterar(rule_id, rotas_alertas.RegraPatch(ativo=acao == "reativar"), user)
        texto, botoes = _alertas(user, chat_id, "")
        aviso = "Alerta pausado." if acao == "pausar" else "Alerta reativado."
    elif acao == "apagar":
        regra = rotas_alertas._regra_do_usuario(market_cache.supa_client(), rule_id, user)
        _enviar(chat_id, f"Apagar este alerta?\n{_descrever(regra)}", [[
            {"text": "Sim, apagar", "callback_data": f"confirmar:{rule_id}"},
            {"text": "Cancelar", "callback_data": f"cancelar:{rule_id}"},
        ]])
        return ""
    elif acao == "confirmar":
        rotas_alertas.apagar(rule_id, user)
        texto, botoes, aviso = "Alerta apagado.", [], "Alerta apagado."
    elif acao == "cancelar":
        texto, botoes, aviso = "Nada foi apagado.", [], ""
    else:
        return "Botão inválido."
    _seguro(telegram_bot.editar_mensagem, chat_id, message_id, texto, {"inline_keyboard": botoes or []})
    return aviso


def tratar_botao(callback: dict) -> None:
    aviso = MSG_FALHA
    try:
        mensagem = callback["message"]
        chat, chat_id = mensagem["chat"], mensagem["chat"]["id"]
        if chat["type"] in telegram_grupos.TIPOS_CHAT:
            aviso = telegram_grupos.tratar_botao(callback)
        elif chat["type"] != "private" or callback["from"]["id"] != chat_id:
            aviso = "Use o bot em conversa privada."
        elif _excesso("geral", chat_id, LIMITE_COMANDOS):
            aviso = MSG_LIMITE
        else:
            aviso = _acao_botao(chat_id, mensagem["message_id"], callback["data"])
    except HTTPException as exc:
        aviso = str(exc.detail)
    except Exception as exc:
        _registrar(exc)
    if isinstance(callback.get("id"), str):
        _seguro(telegram_bot.responder_botao, callback["id"], aviso[:200])


import telegram_alertas  # noqa: E402,F401 (no fim: importa este módulo e registra os botões do alerta)
import telegram_fixar  # noqa: E402,F401  (no fim: registra-se em COMANDOS e BOTOES)
import telegram_grupos  # noqa: E402,F401  (no fim: importa este módulo)
