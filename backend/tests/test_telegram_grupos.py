"""Bot do Telegram em grupos. Supabase, Yahoo e Bot API simulados. Sem rede."""
import re
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import alertas
import briefing
import market_cache
import telegram_bot
import telegram_comandos as tc
import telegram_grupos as tg
from test_telegram_alertas import AGORA, SAFRA, _armar, _eventos, _silenciar_em, _usina, rodada  # noqa: F401
from test_telegram_comandos import TOKEN, _regra, _regras, bot  # noqa: F401 (fixture)

G, G2 = -100123, -100456
UA = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
UB = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
SIGILO = re.compile(r"fixad|em aberto|Resultado a mercado|Falta fixar|Posição da safra|60,0%|60\.000|40\.000|Usina Secreta")


@pytest.fixture
def grupo(rodada):  # noqa: F811
    """u1 (555) é da usina A, com posição; u2 (777) é da B. G está ligado à A e G2 à B. 999 não tem conta."""
    b = rodada
    _usina(b.supa, "u1", UA, "Usina Secreta")
    _usina(b.supa, "u2", UB, "Outra")
    _ligar(b.supa, G, UA)
    _ligar(b.supa, G2, UB, "u2")

    def falar(texto, de=555, chat=G, tipo="supergroup", **extra):
        msg = {"text": texto, "chat": {"id": chat, "type": tipo}, "from": {"id": de, "is_bot": False}, **extra}
        return [(m, c) for m, c in b.enviar({"message": msg}) if m != "setMyCommands"]  # a lista é outro teste

    def dizer(texto, **kw):
        saida = falar(texto, **kw)
        assert [m for m, _ in saida] == ["sendMessage"], saida
        assert saida[0][1]["chat_id"] == kw.get("chat", G) and "keyboard" not in saida[0][1].get("reply_markup", {})
        return saida[0][1]["text"]

    def tocar(dados, de=555, chat=G):
        return [(m, c) for m, c in b.clicar(dados, chat=chat, de=de, tipo="supergroup") if m != "setMyCommands"]

    b.falar, b.dizer_g, b.tocar = falar, dizer, tocar
    return b


def _ligar(supa, chat, usina, por="u1"):
    supa.table("telegram_grupos").insert({"chat_id": chat, "usina_id": usina, "vinculado_por": por}).execute()


def _grupos(supa):
    return {g["chat_id"]: g["usina_id"] for g in supa.db.get("telegram_grupos", {}).values()}


def _botoes(saida):
    return [b["callback_data"] for linha in saida[-1][1]["reply_markup"]["inline_keyboard"] for b in linha]


def _proibir_banco(monkeypatch):
    def x():
        raise AssertionError("consultou o banco")
    monkeypatch.setattr(market_cache, "supa_client", x)
    monkeypatch.setattr(tc, "_registrar", lambda exc: pytest.fail(repr(exc)))


def _mercado_fixo(monkeypatch):
    monkeypatch.setattr(briefing, "conteudo_comum", lambda hoje: {
        "acucar": None, "dolar": None, "focus": {}, "manchetes": []})


# ── Silêncio ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("texto", ["bom dia", "Cotação", "Alertas", "/xyz", "/", "5/10", "/cotacao@outro_bot", ""])
def test_conversa_comum_nao_responde_nem_consulta(grupo, monkeypatch, texto):
    monkeypatch.setattr(telegram_bot, "_username", "impacto_bot")
    _proibir_banco(monkeypatch)
    assert grupo.falar(texto) == []


@pytest.mark.parametrize("extra", [{"text": None}, {"text": 5}, {"from": None}, {"from": "x"}])
def test_mensagem_malformada_nao_derruba(grupo, extra):
    grupo.enviar({"message": {"chat": {"id": G, "type": "group"}, "text": "/ajuda", **extra}})


def test_canal_e_ignorado(grupo):
    assert grupo.falar("/ajuda", tipo="channel") == []


def test_username_vem_do_getme_com_cache(grupo, monkeypatch):
    monkeypatch.setattr(telegram_bot, "_username", None)
    monkeypatch.setattr(telegram_bot, "_username_falhou", None)
    metodos = []

    def post(url, json=None, **_):
        metodos.append(url.rsplit("/", 1)[1])
        return SimpleNamespace(status_code=200, json=lambda: {"result": {"username": "Impacto_Bot"}})
    monkeypatch.setattr(telegram_bot.requests, "post", post)
    grupo.falar("/ajuda@impacto_BOT")
    grupo.falar("/ajuda@impacto_bot")
    grupo.falar("/ajuda@outro_bot")
    assert metodos == ["getMe", "sendMessage", "sendMessage"]


def test_getme_falhou_ignora_comando_com_arroba_sem_vazar_token(grupo, monkeypatch, caplog):
    monkeypatch.setattr(telegram_bot, "_username", None)
    monkeypatch.setattr(telegram_bot, "_username_falhou", None)

    def post(url, **_):
        raise telegram_bot.requests.ConnectionError(url)
    monkeypatch.setattr(telegram_bot.requests, "post", post)
    assert grupo.falar("/ajuda@impacto_bot") == []
    assert telegram_bot.username() is None and TOKEN not in caplog.text


# ── /start e vínculo ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("chat", [G, -1])
def test_start_com_codigo_nao_vincula_nem_consome(grupo, chat):
    t = grupo.supa.table("telegram_vinculos")
    t.insert({"user_id": "u3", "codigo": "ABCDEFGH", "codigo_expira": "2099-01-01T00:00:00+00:00"}).execute()
    assert grupo.dizer_g("/start ABCDEFGH", de=999, chat=chat) == tg.MSG_START
    (linha,) = [r for r in grupo.supa.db["telegram_vinculos"].values() if r["user_id"] == "u3"]
    assert linha["codigo"] == "ABCDEFGH" and "chat_id" not in linha


# ── Conectar e desconectar ─────────────────────────────────────────────────────

@pytest.mark.parametrize("cmd", sorted(tg.COMANDOS - {"conectar"}))
def test_grupo_nao_ligado_so_ensina_a_conectar(grupo, cmd):
    assert grupo.dizer_g(f"/{cmd}", chat=-1) == tg.MSG_CONECTAR


def test_conectar_com_uma_usina(grupo):
    assert grupo.dizer_g("/conectar", chat=-1).startswith("Grupo ligado à usina")
    assert _grupos(grupo.supa)[-1] == UA


def test_conectar_com_uma_usina_traz_os_botoes_de_consulta(grupo):
    saida = grupo.enviar({"message": {"text": "/conectar", "chat": {"id": -1, "type": "supergroup"},
                                      "from": {"id": 555, "is_bot": False}}})
    assert [m for m, _ in saida] == ["setMyCommands", "setMyCommands", "sendMessage"]
    assert saida[-1][1]["reply_markup"] == {"inline_keyboard": tg.BOTOES_CONSULTA}
    assert [[b["callback_data"] for b in linha] for linha in saida[-1][1]["reply_markup"]["inline_keyboard"]] == [
        ["gconsulta:cotacao", "gconsulta:briefing"], ["gconsulta:semana", "gconsulta:alertas"]]


def test_gcon_atualiza_a_lista_do_grupo(grupo):
    _usina(grupo.supa, "u1", UB, "Outra")
    dados = _botoes(grupo.falar("/conectar", chat=-1))
    saida = grupo.clicar(dados[0], chat=-1, de=555, tipo="supergroup")  # sem o filtro de setMyCommands
    assert [m for m, _ in saida] == ["setMyCommands", "setMyCommands", "editMessageText", "answerCallbackQuery"]
    assert saida[1][1]["scope"] == {"type": "all_group_chats"}


@pytest.mark.parametrize("extra,msg", [
    ({"de": 999}, tg.MSG_VINCULE),
    ({"sender_chat": {"id": -1}}, tg.MSG_ANONIMO),
    ({"from": {"id": 555, "is_bot": True}}, tg.MSG_ANONIMO),
])
def test_quem_nao_e_ninguem_nao_conecta(grupo, extra, msg):
    assert grupo.dizer_g("/conectar", chat=-1, **extra) == msg
    assert -1 not in _grupos(grupo.supa)


def test_chat_do_grupo_nunca_e_a_pessoa(grupo):
    grupo.supa.table("telegram_vinculos").insert({"user_id": "u9", "chat_id": -1}).execute()
    grupo.supa.table("user_usinas").insert({"user_id": "u9", "usina_id": UA}).execute()
    assert grupo.dizer_g("/conectar", chat=-1, de=999) == tg.MSG_VINCULE


def test_conectar_com_varias_usinas_botao_so_de_quem_pediu(grupo):
    _usina(grupo.supa, "u1", UB, "Outra")
    dados = _botoes(grupo.falar("/conectar", chat=-1))
    assert sorted(dados) == [f"gcon:{UA}:555", f"gcon:{UB}:555"] and all(len(d) <= 64 for d in dados)
    grupo.tocar(dados[0], de=777, chat=-1)
    grupo.tocar(f"gcon:{UA}:777", de=777, chat=-1)  # adulterado: u2 não é da usina A
    assert -1 not in _grupos(grupo.supa)
    grupo.tocar(f"gcon:{UB}:555", chat=-1)
    assert _grupos(grupo.supa)[-1] == UB
    grupo.tocar(f"gcon:{UA}:555", chat=-1)
    assert _grupos(grupo.supa)[-1] == UB


def test_callback_cabe_com_id_longo():
    assert len(f"gcon:{UA}:{2**52}") <= 64 and len(f"gconfirmar:{UA}") <= 64


@pytest.mark.parametrize("de", [555, 777])
def test_grupo_ligado_nao_troca_de_usina(grupo, de):
    assert grupo.dizer_g("/conectar", de=de) == tg.MSG_JA_LIGADO
    assert _grupos(grupo.supa)[G] == UA


@pytest.mark.parametrize("de", [777, 999])
def test_desconectar_so_por_quem_e_da_usina(grupo, de):
    assert grupo.dizer_g("/desconectar", de=de) in (tg.MSG_OUTRA_USINA, tg.MSG_VINCULE)
    grupo.tocar(f"gdes:{UA}:555", de=de)
    grupo.tocar(f"gdes:{UA}:{de}", de=de)
    grupo.tocar(f"gdes:{UB}:{de}", de=de)
    assert _grupos(grupo.supa) == {G: UA, G2: UB}


def test_desconectar_pede_confirmacao(grupo):
    saida = grupo.falar("/desconectar")
    assert "alertas do grupo serão apagados" in saida[0][1]["text"]
    sim, nao = _botoes(saida)
    grupo.tocar(nao)
    assert G in _grupos(grupo.supa)
    grupo.tocar(sim)
    assert _grupos(grupo.supa) == {G2: UB}


def test_migracao_para_supergrupo_atualiza_o_chat(grupo):
    for extra, chat, novo in (({"migrate_to_chat_id": -7}, G, -7), ({"migrate_from_chat_id": -7}, -8, -8)):
        assert grupo.enviar({"message": {"chat": {"id": chat, "type": "group"}, **extra}}) == []
        assert _grupos(grupo.supa) == {novo: UA, G2: UB}


# ── Consultas e sigilo ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("de", [555, 777, 999])
@pytest.mark.parametrize("cmd", sorted(tg.COMANDOS))
def test_nenhum_comando_mostra_posicao_nem_dado_pessoal(grupo, monkeypatch, cmd, de):
    _mercado_fixo(monkeypatch)
    ontem = briefing.ultimo_dia_util_anterior(date(2026, 12, 8)).isoformat()
    pessoal = _regra(grupo.supa, tipo="posicao_limite", ticker="POSICAO", params={"usina_id": UA, "safra": SAFRA})
    grupo.supa.table("alert_events").insert({"rule_id": pessoal["id"], "user_id": "u1", "dia": ontem,
                                             "mensagem": "60,0% fixado"}).execute()
    texto = grupo.dizer_g(f"/{cmd}", de=de)
    if cmd != "desconectar":
        assert not SIGILO.search(texto), texto
    assert "seu" not in texto.replace("seu Telegram", "")


@pytest.mark.parametrize("cmd", ["posicao", "fixar 500t 18,20", "posição"])
def test_posicao_e_fixar_so_orientam(grupo, cmd):
    antes = len(grupo.supa.db["posicoes"])
    lidas, original = [], grupo.supa.table
    grupo.supa.table = lambda nome: (lidas.append(nome), original(nome))[1]
    assert grupo.dizer_g(f"/{cmd}") == tg.MSG_PRIVADO
    assert lidas == ["telegram_grupos"] and len(grupo.supa.db["posicoes"]) == antes


@pytest.mark.parametrize("dados", [
    "verposicao:", "novoalerta:SB=F", "criaralerta:SB=F:acima:30.0000", "silenciar:", "reativaravisos:", "fxnao:",
    "fxdesf:", "fxok:" + "A" * 52, "fxusina:" + "A" * 52, f"pausar:{UA}", f"confirmar:{UA}", f"apagar:{UA}", "", "x",
    f"gcon:{UA}", f"gdes:{UA}:555:1", "gpausar:abc", f"gpausar:{UA}\n",
])
def test_botao_pessoal_ou_invalido_no_grupo_so_orienta(grupo, monkeypatch, dados):
    _proibir_banco(monkeypatch)
    assert grupo.tocar(dados) == [("answerCallbackQuery", {"callback_query_id": "cb1", "text": tg.MSG_PRIVADO})]


def test_cotacao_para_qualquer_participante(grupo):
    for extra in ({"de": 999}, {"sender_chat": {"id": G}}):
        assert grupo.dizer_g("/cotacao", **extra).startswith("Açúcar: 20,00 ¢/lb")


def test_semana_so_mercado(grupo):
    texto = grupo.dizer_g("/semana", de=999)
    assert texto.startswith("Resumo da semana") and len(texto.split("\n")) == 5
    assert "Posição" not in texto and "alerta" not in texto


def test_briefing_so_com_alertas_do_grupo(grupo, monkeypatch):
    _mercado_fixo(monkeypatch)
    ontem = briefing.ultimo_dia_util_anterior(date(2026, 12, 8)).isoformat()

    def evento(msg, **campos):
        r = _regra(grupo.supa, ticker="SB=F", **campos)
        grupo.supa.table("alert_events").insert(
            {"rule_id": r["id"], "user_id": r["user_id"], "dia": ontem, "mensagem": msg}).execute()
    evento("SB=F último preço DO-GRUPO", grupo_chat_id=G)
    evento("SB=F último preço PESSOAL")
    evento("SB=F último preço OUTRO", grupo_chat_id=G2, user="u2")
    evento("SB=F último preço FORJADO", grupo_chat_id=G, user="u2")
    evento("Safra: 60% FIXADO", grupo_chat_id=G)
    evento("SB=F último preço TIPO", grupo_chat_id=G, tipo="posicao_limite")
    texto = grupo.dizer_g("/briefing", de=999)
    assert "DO-GRUPO" in texto
    assert not re.search("PESSOAL|OUTRO|FORJADO|FIXADO|TIPO", texto)


# ── Alertas do grupo ───────────────────────────────────────────────────────────

def test_alerta_cria_regra_do_grupo(grupo):
    assert grupo.dizer_g("/alerta dolar acima 25,80").startswith("Alerta criado: Dólar acima de 25,80")
    (r,) = _regras(grupo.supa)
    assert (r["user_id"], r["tipo"], r["canal"], r["grupo_chat_id"]) == ("u1", "preco_cruza", "telegram", G)
    assert "1. Dólar acima de 25,80 (ativo)" in grupo.dizer_g("/alertas", de=999)


@pytest.mark.parametrize("extra", [{"de": 777}, {"de": 999}, {"sender_chat": {"id": G}}, {"from": {"id": 555, "is_bot": True}}])
def test_quem_nao_e_da_usina_nao_cria_alerta(grupo, extra):
    assert grupo.dizer_g("/alerta dolar acima 25,80", **extra) in (tg.MSG_OUTRA_USINA, tg.MSG_VINCULE, tg.MSG_ANONIMO)
    assert not _regras(grupo.supa)


def test_alerta_do_grupo_conta_no_limite_de_quem_criou(grupo):
    for _ in range(alertas.MAX_REGRAS_POR_USUARIO):
        _regra(grupo.supa)
    assert grupo.dizer_g("/alerta dolar acima 25").startswith("Limite de 20")


def test_lista_so_as_regras_do_grupo_e_marca_sem_efeito(grupo):
    _regra(grupo.supa, ticker="CL=F")
    _regra(grupo.supa, ticker="ZC=F", grupo_chat_id=G2, user="u2")
    _regra(grupo.supa, ticker="KC=F", grupo_chat_id=G, user="u2", created_at="2000-01-01")
    _regra(grupo.supa, ticker="POSICAO", grupo_chat_id=G, tipo="posicao_limite", params={"usina_id": UA, "safra": SAFRA})
    _regra(grupo.supa, grupo_chat_id=G, params={"nivel": float("inf"), "direcao": "acima"})
    _regra(grupo.supa, grupo_chat_id=G, params={"nivel": 5, "direcao": "texto livre"})
    _regra(grupo.supa, grupo_chat_id=G)
    saida = grupo.falar("/alertas", de=999)
    assert saida[0][1]["text"].split("\n")[2:] == [
        "1. Dólar acima de 5,80 (ativo)", "2. Café acima de 5,80 (sem efeito: quem criou saiu da usina)"]
    assert [d.split(":")[0] for d in _botoes(saida)] == ["gpausar", "gapagar", "gapagar"]


def test_colega_da_usina_pausa_reativa_e_apaga(grupo):
    grupo.supa.table("telegram_vinculos").insert({"user_id": "u3", "chat_id": 888}).execute()
    grupo.supa.table("user_usinas").insert({"user_id": "u3", "usina_id": UA}).execute()
    r = _regra(grupo.supa, grupo_chat_id=G)
    assert _botoes(grupo.tocar(f"gpausar:{r['id']}", de=888)[:1])[0].startswith("greativar")
    assert _regras(grupo.supa)[0]["ativo"] is False
    grupo.tocar(f"greativar:{r['id']}", de=888)
    assert _regras(grupo.supa)[0]["ativo"] is True
    sim, nao = _botoes(grupo.tocar(f"gapagar:{r['id']}", de=888)[:1])
    grupo.tocar(nao, de=888)
    assert len(_regras(grupo.supa)) == 1
    grupo.tocar(sim, de=888)
    assert not _regras(grupo.supa)


@pytest.mark.parametrize("acao", ["gpausar", "greativar", "gapagar", "gconfirmar", "gcancelar"])
def test_botao_nao_age_para_quem_nao_pode_nem_fora_do_seu_grupo(grupo, acao):
    minha = _regra(grupo.supa, grupo_chat_id=G, ativo=acao != "greativar")
    pessoal = _regra(grupo.supa, ativo=acao != "greativar")
    de_g2 = _regra(grupo.supa, grupo_chat_id=G2, user="u2", ativo=acao != "greativar")
    antes = [dict(r) for r in _regras(grupo.supa)]
    for de in (777, 999):  # outra usina, sem conta
        assert [m for m, _ in grupo.tocar(f"{acao}:{minha['id']}", de=de)] == ["answerCallbackQuery"]
    if acao != "gcancelar":
        for r in (pessoal, de_g2):
            assert grupo.tocar(f"{acao}:{r['id']}")[0][1]["text"] == "Alerta não encontrado."
    grupo.clicar(f"{acao}:{minha['id']}")  # botão do grupo levado ao privado
    assert _regras(grupo.supa) == antes


def test_privado_marca_o_alerta_do_grupo_sem_botoes(grupo):
    r = _regra(grupo.supa, grupo_chat_id=G)
    saida = grupo.mensagem("/alertas")
    assert "1. Dólar acima de 5,80 (ativo) (grupo)" in saida[0][1]["text"]
    assert "inline_keyboard" not in saida[0][1]["reply_markup"]
    for acao in ("pausar", "reativar", "apagar", "confirmar"):
        assert "é de um grupo" in grupo.clicar(f"{acao}:{r['id']}")[-1][1]["text"]
    assert len(_regras(grupo.supa)) == 1 and _regras(grupo.supa)[0]["ativo"]


# ── Disparo ────────────────────────────────────────────────────────────────────

def test_alerta_do_grupo_dispara_uma_vez_no_grupo_certo(grupo):
    _armar(grupo.supa, grupo_chat_id=G)
    _silenciar_em(grupo.supa, "2026-12-08")
    [msg] = grupo.rodar()
    assert msg == {"chat_id": G, "text": _eventos(grupo.supa)[0]["mensagem"]}
    assert not SIGILO.search(msg["text"]) and _eventos(grupo.supa)[0]["enviado"] is True
    grupo.supa.table("alert_rules").update({"ultimo_estado": False, "ultimo_disparo": None}).eq("user_id", "u1").execute()
    assert grupo.rodar(AGORA + timedelta(minutes=30)) == []


def test_regra_pessoal_segue_igual(grupo):
    _armar(grupo.supa)
    [msg] = grupo.rodar()
    assert msg["chat_id"] == 555 and "60,0% da safra fixado" in msg["text"] and "reply_markup" in msg


@pytest.mark.parametrize("campos", [
    {"user": "u2"}, {"user": "u9"}, {"user": "u2", "canal": "email"}, {"grupo_chat_id": -999},
    {"tipo": "posicao_limite", "ticker": "POSICAO", "params": {"usina_id": UA, "safra": SAFRA}},
    {"tipo": "variacao_diaria", "params": {"pct": 1}},
])
def test_regra_forjada_nao_envia_nada(grupo, campos):
    grupo.supa.table("politica_hedge").update({"maximo_pct": 10}).eq("usina_id", UA).execute()
    _regra(grupo.supa, **{"ticker": "SB=F", "params": {"nivel": 18.0, "direcao": "acima"}, "ultimo_estado": False,
                          "grupo_chat_id": G, **campos})
    assert grupo.rodar() == [] and grupo.emails == []
    (ev,) = _eventos(grupo.supa)
    assert ev["enviado"] is False and ev["erro"] == tg.ERRO_REGRA


def test_falha_de_envio_ao_grupo_registra_e_nao_cai_para_outro_canal(grupo, monkeypatch, caplog):
    tentativas = []

    def post(url, json=None, **_):
        tentativas.append(json["chat_id"])
        raise telegram_bot.requests.ConnectionError(url)
    monkeypatch.setattr(telegram_bot.requests, "post", post)
    _armar(grupo.supa, grupo_chat_id=G)
    grupo.rodar()
    (ev,) = _eventos(grupo.supa)
    assert (ev["enviado"], ev["erro"]) == (False, tg.ERRO_ENVIO)
    assert tentativas == [G] and grupo.emails == [] and TOKEN not in caplog.text


# ── Menu e botões de consulta ──────────────────────────────────────────────────

CONSULTAS = ["cotacao", "briefing", "semana", "alertas"]


@pytest.mark.parametrize("cmd", ["menu", "ajuda", "help", "start"])
def test_menu_do_grupo_traz_ajuda_e_botoes_de_consulta(grupo, cmd):
    saida = grupo.falar(f"/{cmd}")
    assert [m for m, _ in saida] == ["sendMessage"]
    texto, marcacao = saida[0][1]["text"], saida[0][1]["reply_markup"]
    assert texto == tg.AJUDA and set(marcacao) == {"inline_keyboard"}
    assert [[b["text"] for b in linha] for linha in marcacao["inline_keyboard"]] == [
        ["Cotação", "Briefing"], ["Semana", "Alertas"]]
    assert _botoes(saida) == [f"gconsulta:{n}" for n in ("cotacao", "briefing", "semana", "alertas")]


def test_menu_do_grupo_atualiza_a_lista_do_grupo(grupo):
    saida = grupo.enviar({"message": {"text": "/menu", "chat": {"id": G, "type": "supergroup"},
                                      "from": {"id": 555, "is_bot": False}}})
    (lista,) = [c for m, c in saida if m == "setMyCommands" and "scope" in c]  # a do privado também sai
    assert lista["scope"] == {"type": "all_group_chats"}
    assert [c["command"] for c in lista["commands"]] == [c["command"] for c in tg.telegram_teclado.COMANDOS_GRUPO]
    assert not {"posicao", "fixar"} & {c["command"] for c in lista["commands"]}


def test_falha_na_lista_nao_impede_o_menu_do_grupo(grupo, monkeypatch):
    original = telegram_bot.requests.post

    def post(url, json=None, **kw):
        if url.endswith("/setMyCommands"):
            raise telegram_bot.requests.ConnectionError(url)
        return original(url, json=json, **kw)
    monkeypatch.setattr(telegram_bot.requests, "post", post)
    assert [c["text"] for m, c in grupo.enviar({"message": {"text": "/menu", "chat": {"id": G, "type": "supergroup"},
                                                           "from": {"id": 555, "is_bot": False}}})
            if m == "sendMessage"] == [tg.AJUDA]


def test_conectar_em_grupo_atualiza_a_lista_do_grupo(grupo):
    saida = grupo.enviar({"message": {"text": "/conectar", "chat": {"id": -1, "type": "supergroup"},
                                      "from": {"id": 555, "is_bot": False}}})
    assert [m for m, _ in saida] == ["setMyCommands", "setMyCommands", "sendMessage"]
    assert saida[1][1]["scope"] == {"type": "all_group_chats"}


@pytest.mark.parametrize("de", [555, 777, 999])
@pytest.mark.parametrize("nome", CONSULTAS)
def test_botao_de_consulta_manda_mensagem_nova_com_o_resultado_do_comando(grupo, monkeypatch, nome, de):
    _mercado_fixo(monkeypatch)
    esperado = grupo.dizer_g(f"/{nome}", de=de)
    saida = grupo.tocar(f"gconsulta:{nome}", de=de)
    assert [m for m, _ in saida] == ["sendMessage", "answerCallbackQuery"]  # sem editMessageText: o menu fica
    envio = saida[0][1]
    assert envio["chat_id"] == G and envio["text"] == esperado and not SIGILO.search(envio["text"])
    assert saida[1][1] == {"callback_query_id": "cb1", "text": ""}


def test_falha_no_envio_do_botao_de_consulta_avisa_quem_tocou(grupo, monkeypatch, caplog):
    original = telegram_bot.requests.post

    def post(url, json=None, **kw):
        if url.endswith("/sendMessage"):
            raise telegram_bot.requests.ConnectionError(url)  # a URL traz o token
        return original(url, json=json, **kw)
    monkeypatch.setattr(telegram_bot.requests, "post", post)
    saida = grupo.tocar("gconsulta:cotacao")
    assert saida == [("answerCallbackQuery", {"callback_query_id": "cb1", "text": tc.MSG_FALHA})]
    assert TOKEN not in caplog.text


def test_botao_de_consulta_em_grupo_nao_ligado_so_ensina_a_conectar(grupo):
    saida = grupo.tocar("gconsulta:cotacao", chat=-1)
    assert [(m, c.get("text")) for m, c in saida] == [("sendMessage", tg.MSG_CONECTAR), ("answerCallbackQuery", "")]


@pytest.mark.parametrize("dados", ["gconsulta:posicao", "gconsulta:fixar", "gconsulta:desconectar",
                                   "gconsulta:COTACAO", "gconsulta:cotacao ", "gconsulta:cotacao:1", "gconsulta:"])
def test_botao_de_consulta_fora_da_lista_nao_executa_nada(grupo, monkeypatch, dados):
    _proibir_banco(monkeypatch)
    antes = dict(_grupos(grupo.supa))
    assert grupo.tocar(dados) == [("answerCallbackQuery", {"callback_query_id": "cb1", "text": tg.MSG_PRIVADO})]
    assert _grupos(grupo.supa) == antes


def test_toque_no_botao_gasta_um_so_limite(grupo, monkeypatch):
    monkeypatch.setattr(tg, "LIMITE_PESSOA", (100, 60))
    monkeypatch.setattr(tg, "LIMITE_GRUPO", (2, 60))
    contagem = [[m for m, _ in grupo.tocar("gconsulta:cotacao", de=999)].count("sendMessage") for _ in range(2)]
    assert contagem == [1, 1]
    assert grupo.tocar("gconsulta:cotacao", de=999) == [("answerCallbackQuery", {"callback_query_id": "cb1",
                                                                                 "text": tc.MSG_LIMITE})]


@pytest.mark.parametrize("erro,aviso", [
    (HTTPException(503, "Serviço indisponível agora."), "Serviço indisponível agora."),
    (RuntimeError("falha interna"), tc.MSG_FALHA),
])
def test_erro_no_botao_vira_aviso_pelo_fluxo_existente(grupo, monkeypatch, erro, aviso):
    def falha(user, chat_id, args):
        raise erro
    monkeypatch.setattr(tc, "_cotacao", falha)
    assert grupo.tocar("gconsulta:cotacao") == [("answerCallbackQuery", {"callback_query_id": "cb1", "text": aviso})]


def test_gcon_traz_os_botoes_de_consulta_na_mensagem_editada(grupo):
    _usina(grupo.supa, "u1", UB, "Outra")
    dados = _botoes(grupo.falar("/conectar", chat=-1))
    saida = grupo.tocar(dados[0], chat=-1)
    (edicao,) = [c for m, c in saida if m == "editMessageText"]
    assert edicao["text"].startswith("Grupo ligado à usina") and edicao["reply_markup"] == {
        "inline_keyboard": tg.BOTOES_CONSULTA}
    assert _grupos(grupo.supa)[-1] in (UA, UB)


# ── Limites e ajuda ────────────────────────────────────────────────────────────

def test_limite_por_pessoa_e_por_grupo(grupo, monkeypatch):
    monkeypatch.setattr(tg, "LIMITE_PESSOA", (2, 60))
    monkeypatch.setattr(tg, "LIMITE_GRUPO", (3, 60))
    assert [grupo.dizer_g("/ajuda") for _ in range(3)] == [tg.AJUDA, tg.AJUDA, tc.MSG_LIMITE]
    assert grupo.falar("/ajuda") == []
    assert grupo.dizer_g("/ajuda", de=777) == tg.AJUDA       # outra pessoa, o terceiro do grupo
    assert grupo.dizer_g("/ajuda", de=999) == tc.MSG_LIMITE  # o grupo passou do limite
    assert grupo.falar("/ajuda", de=888) == []
    assert grupo.dizer_g("/ajuda", de=888, chat=G2) == tg.AJUDA
    assert grupo.dizer("/ajuda") == tc.AJUDA                  # o privado não é afetado


def test_ajuda_do_privado_fala_de_grupos():
    assert "/conectar" in tc.AJUDA


def test_migration_fecha_a_tabela_e_apaga_em_cascata():
    raiz = Path(__file__).resolve().parents[2]
    sql = (raiz / "supabase/migrations/20261209000001_telegram_grupos.sql").read_text(encoding="utf-8")
    assert "ENABLE ROW LEVEL SECURITY" in sql and "FROM anon, authenticated" in sql and "POLICY" not in sql
    assert "ON DELETE CASCADE ON UPDATE CASCADE" in sql


def test_briefing_diario_nos_grupos_uma_vez_por_dia(grupo, monkeypatch):
    _mercado_fixo(monkeypatch)
    ontem = briefing.ultimo_dia_util_anterior(date(2026, 12, 8)).isoformat()
    r = _regra(grupo.supa, ticker="SB=F", grupo_chat_id=G)
    grupo.supa.table("alert_events").insert(
        {"rule_id": r["id"], "user_id": "u1", "dia": ontem, "mensagem": "SB=F último preço DO-GRUPO"}).execute()
    enviados = []
    monkeypatch.setattr(telegram_bot, "enviar_mensagem", lambda chat, texto, **_: enviados.append((chat, texto)))
    agora = AGORA.replace(year=2026, month=12, day=8)
    assert briefing.enviar_briefings(agora, pausa=0)["grupos"] == {"enviados": 2, "erros": 0}
    textos = dict(enviados)
    assert set(textos) == {G, G2} and "DO-GRUPO" in textos[G] and "DO-GRUPO" not in textos[G2]
    assert not any(SIGILO.search(t) for t in textos.values())
    enviados.clear()
    assert "grupos" not in briefing.enviar_briefings(agora, pausa=0) and enviados == []


def test_briefing_nos_grupos_rodadas_simultaneas_enviam_uma_vez(grupo, monkeypatch):
    _mercado_fixo(monkeypatch)
    enviados = []
    monkeypatch.setattr(telegram_bot, "enviar_mensagem", lambda chat, texto, **_: enviados.append(chat))
    agora = AGORA.replace(year=2026, month=12, day=8)
    original, outra = tc._texto_briefing, []

    def texto(*args):
        if not outra:  # a outra rodada roda inteira depois desta ler os grupos e antes de reservar
            outra.append(None)
            outra[0] = briefing.enviar_briefings(agora, pausa=0)
        return original(*args)

    monkeypatch.setattr(tc, "_texto_briefing", texto)
    assert briefing.enviar_briefings(agora, pausa=0)["grupos"] == {"enviados": 0, "erros": 0}
    assert outra[0]["grupos"] == {"enviados": 2, "erros": 0} and sorted(enviados) == sorted([G, G2])


def test_briefing_nos_grupos_falha_libera_o_dia(grupo, monkeypatch):
    _mercado_fixo(monkeypatch)
    enviados = []

    def enviar(chat, texto, **_):
        if chat == G:
            raise RuntimeError("falha")
        enviados.append(chat)

    monkeypatch.setattr(telegram_bot, "enviar_mensagem", enviar)
    agora = AGORA.replace(year=2026, month=12, day=8)
    assert briefing.enviar_briefings(agora, pausa=0)["grupos"] == {"enviados": 1, "erros": 1}
    monkeypatch.setattr(telegram_bot, "enviar_mensagem", lambda chat, texto, **_: enviados.append(chat))
    assert briefing.enviar_briefings(agora, pausa=0)["grupos"] == {"enviados": 1, "erros": 0}
    assert enviados == [G2, G]
