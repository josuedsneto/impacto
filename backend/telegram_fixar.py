"""/fixar do bot do Telegram: registra fixação de açúcar, com resumo, Confirmar e Desfazer.

O pedido inteiro viaja no callback_data (o servidor dorme e perde a memória). O id da posição é derivado
da mensagem de confirmação: a mesma mensagem nunca grava duas linhas, mesmo com reenvio ou reinício.
Nada do callback_data é confiável: vínculo, usina e valores são conferidos de novo a cada toque.
"""
import base64
import re
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import ValidationError

import alertas
import briefing
import market_cache
import telegram_bot
import telegram_comandos as tc  # import circular: só usar dentro das funções (e no registro, no fim)
from politica_hedge import situacao
from routers import posicoes
from routers.painel import _safra_atual

OBSERVACAO = "Registrada pelo Telegram"
PRAZO_DESFAZER = timedelta(hours=24)
VALIDADE = 3600        # segundos para confirmar: depois disso os preços do resumo envelheceram
DESVIO = 0.20          # aviso de preço ou câmbio longe do mercado

ARGS_RE = re.compile(r"(\S+?) ?t? (\S+)((?: (?:dolar|safra) \S+)*)")
SAFRA_RE = re.compile(r"(20[0-9]{2})/([0-9]{2})")
ALVO_RE = re.compile(r"[A-Za-z0-9_-]{52}")

USO = (
    "Use: /fixar VOLUME PREÇO [dolar CÂMBIO] [safra AAAA/AA]\n"
    "Volume em toneladas, preço em ¢/lb e câmbio em R$ por US$.\n\n"
    "Ex.: /fixar 500t 18,20\n"
    "Ex.: /fixar 500 t 18,20 dolar 5,60"
)
USO_NUMERO = "Não entendi o número {}. Escreva 1500 ou 1.500,00 (1.500 pode ser milhar ou decimal).\n\n" + USO
USO_CASAS = "{} tem casas decimais demais: volume aceita até 2; preço e câmbio, até 4.\n\n" + USO
MSG_ENCERRADA = "Este pedido foi cancelado ou desfeito e não vale mais. Para registrar, envie /fixar de novo."
MSG_SITE = "Não dá mais para desfazer por aqui (passou de 24 horas ou foi alterada). Use o site."

# Mensagens canceladas ou desfeitas: um Confirmar atrasado delas não grava.
# ponytail: memória por processo; após um reinício, o limite é a VALIDADE (tabela se isso não bastar).
_trava = threading.Lock()
_encerradas: OrderedDict[str, None] = OrderedDict()


# ── Pedido e callback_data ─────────────────────────────────────────────────────

class Invalido(Exception):
    """Texto para o usuário."""


def _inteiro(s: str, casas: int) -> int:
    """Número digitado em unidades de 10^-casas (18,20 com 4 casas = 182000), sem arredondar."""
    x = tc._numero(s)
    if x is None:
        raise Invalido(USO_NUMERO.format(s[:30]))
    decimais = s.split(",")[1] if "," in s else s.split(".")[1] if s.count(".") == 1 else ""
    if len(decimais) > casas:
        raise Invalido(USO_CASAS.format(s[:30]))
    return round(x * 10 ** casas) if x < 1e15 else 10 ** 30  # acima disso, recusado em _posicao


def _ler_args(args: str) -> dict:
    """{ano, volume, preco, cambio} com inteiros exatos (cambio 0 = sem câmbio)."""
    m = ARGS_RE.fullmatch(" ".join(tc._normalizar(args).split()))
    if not m:
        raise Invalido(USO)
    pares = m.group(3).split()
    extras = dict(zip(pares[::2], pares[1::2]))
    if len(extras) * 2 != len(pares):
        raise Invalido(USO)
    safra = extras.get("safra") or _safra_atual(tc._hoje())
    s = SAFRA_RE.fullmatch(safra)
    if not s or (int(s.group(1)) + 1) % 100 != int(s.group(2)):
        raise Invalido("Safra inválida. Escreva como 2026/27.\n\n" + USO)
    return {"ano": int(s.group(1)), "volume": _inteiro(m.group(1), 2), "preco": _inteiro(m.group(2), 4),
            "cambio": _inteiro(extras["dolar"], 4) if "dolar" in extras else 0, "criado": int(time.time())}


def _posicao(pedido: dict, usina_id: str) -> posicoes.PosicaoCreate:
    """Valida nos limites da API. Levanta Invalido."""
    ano = pedido["ano"]
    try:
        if not 2000 <= ano <= 2099:
            raise ValueError
        return posicoes.PosicaoCreate(
            usina_id=usina_id, safra=f"{ano}/{(ano + 1) % 100:02d}", instrumento="fixacao_acucar",
            volume=pedido["volume"] / 100, preco_fixado=pedido["preco"] / 10_000,
            cambio_fixado=pedido["cambio"] / 10_000 if pedido["cambio"] else None, observacao=OBSERVACAO)
    except (ValidationError, ValueError):
        raise Invalido("Volume, preço ou câmbio fora do limite aceito.\n\n" + USO) from None


# usina 16 + safra 2 + volume 7 + preço 5 + câmbio 5 + hora 4 = 39 bytes = 52 caracteres em base64url.
CAMPOS = (("ano", 2), ("volume", 7), ("preco", 5), ("cambio", 5), ("criado", 4))


def _empacotar(pedido: dict, usina_id: str) -> str:
    bruto = UUID(usina_id).bytes + b"".join(pedido[c].to_bytes(n, "big") for c, n in CAMPOS)
    return base64.urlsafe_b64encode(bruto).decode()


def _desempacotar(alvo: str) -> tuple[dict, posicoes.PosicaoCreate]:
    if not ALVO_RE.fullmatch(alvo):
        raise Invalido("Botão inválido.")
    bruto = base64.urlsafe_b64decode(alvo)
    pedido, i = {}, 16
    for campo, n in CAMPOS:
        pedido[campo] = int.from_bytes(bruto[i:i + n], "big")
        i += n
    try:
        pos = _posicao(pedido, str(UUID(bytes=bruto[:16])))
    except Invalido:
        raise Invalido("Botão inválido.") from None
    if not -300 <= time.time() - pedido["criado"] <= VALIDADE:
        raise Invalido("Este pedido venceu. Nada foi registrado agora: envie /fixar de novo.")
    return pedido, pos


# ── Banco ──────────────────────────────────────────────────────────────────────

def _id(chat_id: int, message_id: int) -> str:
    return str(uuid5(NAMESPACE_URL, f"impacto:telegram:fixar:{chat_id}:{message_id}"))


def _usinas(user: dict) -> dict[str, str]:
    """usina_id → nome, só as do usuário."""
    linhas = (
        market_cache.supa_client().table("user_usinas").select("usina_id, usinas(id, nome)")
        .eq("user_id", user["id"]).execute().data or []
    )
    return {a["usina_id"]: (a.get("usinas") or {}).get("nome") or "Usina" for a in linhas}


def _gravada(pos_id: str) -> dict | None:
    linhas = market_cache.supa_client().table("posicoes").select("*").eq("id", pos_id).execute().data
    return linhas[0] if linhas else None


# ── Textos ─────────────────────────────────────────────────────────────────────

def _dados(p: dict) -> list[str]:
    cambio = p.get("cambio_fixado")
    return [
        f"Safra: {p['safra']}",
        f"Volume: {tc._nivel(p['volume'])} t",
        f"Preço: {tc._nivel(p['preco_fixado'])} ¢/lb",
        f"Câmbio: R$ {tc._nivel(cambio)} por US$" if cambio else "Câmbio: sem câmbio fixado",
    ]


def _resumo(pos: posicoes.PosicaoCreate, usina: str) -> str:
    atuais, politica = posicoes._carregar_safra(market_cache.supa_client(), pos.usina_id, pos.safra)
    nova = pos.model_dump()
    antes, depois = situacao(atuais or [], politica), situacao([*(atuais or []), nova], politica)

    linhas = ["Confira a fixação antes de confirmar:", "", f"Usina: {usina}", *_dados(nova)]
    if depois["pct_fixado"] is None:
        linhas.append("Fixado: sem produção estimada para calcular o %")
    else:
        linhas.append(f"Fixado: {tc._pct(antes['pct_fixado'], 2)} → {tc._pct(depois['pct_fixado'], 2)}")
    if depois["status"] in ("abaixo", "dentro", "acima"):
        teto = 100 if depois["maximo_pct"] is None else depois["maximo_pct"]
        linhas.append(f"Política: {depois['status']} da faixa "
                      f"({tc._pct(depois['minimo_pct'] or 0)} a {tc._pct(teto)})")
    elif depois["status"] == "sem_politica":
        linhas.append("Política: nenhuma cadastrada para a safra")

    avisos = []
    for nome, ticker, valor, formato in (("Preço", "SB=F", pos.preco_fixado, "{} ¢/lb"),
                                         ("Câmbio", "USDBRL=X", pos.cambio_fixado, "R$ {}")):
        m = briefing._mercado(ticker, tc._hoje()) if valor else None  # None também se o mercado falhar
        if m and abs(valor - m["spot"]) > (DESVIO + 1e-9) * m["spot"]:
            avisos.append(f"{nome} a mais de 20% do mercado ({formato.format(tc._nivel(m['spot']))} "
                          f"em {alertas._data_br(m['data'])}).")
    if (depois["pct_fixado"] or 0) > 100:
        avisos.append("O total fixado passa de 100% da produção estimada.")
    if avisos:
        linhas += ["", *(f"⚠️ {a}" for a in avisos)]
    return "\n".join(linhas)


def _botoes_resumo(alvo: str) -> list:
    return [[{"text": "Confirmar", "callback_data": f"fxok:{alvo}"}, {"text": "Cancelar", "callback_data": "fxnao:"}]]


def _editar(chat_id: int, message_id: int, texto: str, botoes: list | None = None) -> None:
    tc._seguro(telegram_bot.editar_mensagem, chat_id, message_id, texto, {"inline_keyboard": botoes or []})


def _mostrar_registrada(chat_id: int, message_id: int, linha: dict, usina: str) -> None:
    texto = "\n".join(["Fixação registrada.", "", f"Usina: {usina}", *_dados(linha), "",
                       "Para desfazer, use o botão em até 24 horas."])
    _editar(chat_id, message_id, texto, [[{"text": "Desfazer", "callback_data": "fxdesf:"}]])


# ── Comando ────────────────────────────────────────────────────────────────────

def fixar(user: dict, chat_id: int, args: str):
    try:
        pedido = _ler_args(args)
        _posicao(pedido, str(UUID(int=0)))  # limites conferidos antes de escolher a usina
        usinas = _usinas(user)
        if not usinas:
            return "Você não está associado a nenhuma usina.", None
        if len(usinas) > 1:
            botoes = [[{"text": nome, "callback_data": f"fxusina:{_empacotar(pedido, uid)}"}]
                      for uid, nome in sorted(usinas.items(), key=lambda u: u[1])]
            return "Em qual usina?", [*botoes, [{"text": "Cancelar", "callback_data": "fxnao:"}]]
        ((uid, nome),) = usinas.items()
        return _resumo(_posicao(pedido, uid), nome), _botoes_resumo(_empacotar(pedido, uid))
    except Invalido as exc:
        return str(exc), None


# ── Botões ─────────────────────────────────────────────────────────────────────

def _ja_usada(user: dict, chat_id: int, message_id: int) -> str | None:
    """Aviso se esta mensagem já registrou uma fixação ou foi encerrada; None se ainda vale."""
    pos_id = _id(chat_id, message_id)
    linha = _gravada(pos_id)
    if linha:
        usina = _usinas(user).get(linha["usina_id"])
        if linha.get("criado_por") != user["id"] or usina is None:
            _editar(chat_id, message_id, MSG_ENCERRADA)
            return MSG_ENCERRADA
        _mostrar_registrada(chat_id, message_id, linha, usina)
        return "Esta fixação já estava registrada. Nada foi duplicado."
    if pos_id in _encerradas:
        _editar(chat_id, message_id, MSG_ENCERRADA)
        return MSG_ENCERRADA
    return None


def _encerrar(pos_id: str) -> None:
    _encerradas[pos_id] = None
    if len(_encerradas) > tc.MAX_MEMORIA:
        _encerradas.popitem(last=False)


def _com_pedido(fn):
    """Trava (1 worker), confere mensagem, pedido e usina, e chama fn com eles."""
    def botao(user: dict, chat_id: int, message_id, alvo: str) -> str:
        with _trava:
            aviso = _ja_usada(user, chat_id, message_id)
            if aviso:
                return aviso
            try:
                pedido, pos = _desempacotar(alvo)
            except Invalido as exc:
                return str(exc)
            usina = _usinas(user).get(pos.usina_id)
            if usina is None:
                _editar(chat_id, message_id, f"{posicoes.MSG_SEM_ACESSO} Nada foi registrado.")
                return posicoes.MSG_SEM_ACESSO
            return fn(user, chat_id, message_id, alvo, pos, usina)
    return botao


@_com_pedido
def _escolher(user, chat_id, message_id, alvo, pos, usina) -> str:
    _editar(chat_id, message_id, _resumo(pos, usina), _botoes_resumo(alvo))
    return ""


@_com_pedido
def _confirmar(user, chat_id, message_id, alvo, pos, usina) -> str:
    try:
        posicoes.inserir_posicao(pos, user, _id(chat_id, message_id))
    except Exception:
        # Só é "já registrada" se a linha está mesmo no banco (conflito de chave, ou resposta perdida).
        aviso = _ja_usada(user, chat_id, message_id)
        if aviso:
            return aviso
        raise
    _mostrar_registrada(chat_id, message_id, pos.model_dump(), usina)
    return "Fixação registrada."


def _cancelar(user: dict, chat_id: int, message_id, alvo: str) -> str:
    with _trava:
        aviso = _ja_usada(user, chat_id, message_id)
        if aviso:
            return aviso
        _encerrar(_id(chat_id, message_id))
        _editar(chat_id, message_id, "Pedido cancelado. Nada foi registrado.")
        return ""


def _desfazer(user: dict, chat_id: int, message_id, alvo: str) -> str:
    pos_id = _id(chat_id, message_id)  # só alcança a posição criada por esta mensagem, nunca a de um id recebido
    with _trava:
        linha = _gravada(pos_id)
        if not linha or linha.get("criado_por") != user["id"]:
            _encerrar(pos_id)
            _editar(chat_id, message_id, "Esta fixação já foi desfeita ou apagada.")
            return "Fixação não encontrada."
        if linha["usina_id"] not in _usinas(user):
            return posicoes.MSG_SEM_ACESSO
        limite = (datetime.now(timezone.utc) - PRAZO_DESFAZER).isoformat()
        (market_cache.supa_client().table("posicoes").delete().eq("id", pos_id).eq("criado_por", user["id"])
         .eq("observacao", OBSERVACAO).gte("created_at", limite).execute())
        if _gravada(pos_id):
            return MSG_SITE
        _encerrar(pos_id)
        _editar(chat_id, message_id, "Fixação desfeita: a posição foi apagada.")
        return "Fixação desfeita."


tc.COMANDOS["fixar"] = fixar
tc.BOTOES.update({"fxusina": _escolher, "fxok": _confirmar, "fxnao": _cancelar, "fxdesf": _desfazer})
