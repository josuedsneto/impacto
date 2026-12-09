"""Comandos do bot do Telegram. Supabase, Yahoo e Bot API simulados. Sem rede."""
import logging
from datetime import date, datetime
from types import SimpleNamespace

import pytest
import requests

import alertas
import briefing
import market_cache
import telegram_bot
import telegram_comandos as tc
from routers import painel

TOKEN = "123:TOKEN-SECRETO"
H = {"X-Telegram-Bot-Api-Secret-Token": "webhook-secreto"}
U1 = "22222222-2222-2222-2222-222222222222"
U2 = "33333333-3333-3333-3333-333333333333"


@pytest.fixture
def bot(api, supa, monkeypatch):
    """Chat 555 é de u1 e chat 777 é de u2. Guarda as chamadas à Bot API em `chamadas`."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "webhook-secreto")
    tc._updates.clear()
    tc._usos.clear()
    supa.table("telegram_vinculos").insert({"user_id": "u1", "chat_id": 555}).execute()
    supa.table("telegram_vinculos").insert({"user_id": "u2", "chat_id": 777}).execute()
    chamadas = []

    def post(url, json=None, **_):
        chamadas.append((url.rsplit("/", 1)[1], json))
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(telegram_bot.requests, "post", post)

    def enviar(corpo):
        antes = len(chamadas)
        r = api.post("/api/telegram/webhook", json=corpo, headers=H)
        assert r.status_code == 200, r.text
        return chamadas[antes:]

    def mensagem(texto, chat=555, tipo="private", **extra):
        return enviar({"message": {"text": texto, "chat": {"id": chat, "type": tipo}}, **extra})

    def dizer(texto, **kw):
        saida = mensagem(texto, **kw)
        assert [m for m, _ in saida] == ["sendMessage"], saida
        assert "parse_mode" not in saida[0][1]
        return saida[0][1]["text"]

    def clicar(dados, chat=555, de=None, tipo="private"):
        saida = enviar({"callback_query": {
            "id": "cb1", "from": {"id": chat if de is None else de}, "data": dados,
            "message": {"message_id": 9, "chat": {"id": chat, "type": tipo}}}})
        assert [m for m, _ in saida].count("answerCallbackQuery") == 1
        return saida

    return SimpleNamespace(api=api, supa=supa, chamadas=chamadas, enviar=enviar, mensagem=mensagem, dizer=dizer, clicar=clicar)


def _regras(supa):
    return list(supa.db.get("alert_rules", {}).values())


def _regra(supa, user="u1", **campos):
    return supa.table("alert_rules").insert({
        "user_id": user, "tipo": "preco_cruza", "ticker": "USDBRL=X", "params": {"nivel": 5.8, "direcao": "acima"},
        "canal": "telegram", "cooldown_horas": 24, "ativo": True, **campos}).execute().data[0]


# ── Ajuda, vínculo e reconhecimento ────────────────────────────────────────────

@pytest.mark.parametrize("texto", ["/ajuda", "/AJUDA", "/help@impacto_bot", "/start", "/start@impacto_bot"])
def test_ajuda_responde_mesmo_sem_vinculo(bot, texto):
    assert bot.dizer(texto, chat=999) == tc.AJUDA


@pytest.mark.parametrize("texto", ["/cotacao", "/alerta dolar acima 5,80", "/alertas", "/posicao", "/briefing", "/xyz"])
def test_chat_sem_vinculo_so_recebe_instrucao(bot, yahoo, texto):
    assert bot.dizer(texto, chat=999) == tc.MSG_VINCULE
    assert not _regras(bot.supa) and not yahoo.chamadas


def test_chat_desvinculado_perde_o_acesso(bot):
    bot.supa.table("telegram_vinculos").delete().eq("user_id", "u1").execute()
    assert bot.dizer("/alertas") == tc.MSG_VINCULE


def test_comando_desconhecido_aponta_ajuda_e_texto_comum_e_ignorado(bot):
    assert "/ajuda" in bot.dizer("/xyz")
    assert bot.mensagem("bom dia") == [] and bot.mensagem("5/10") == [] and bot.mensagem("/") == []


def test_grupo_nao_ligado_nao_executa_comando(bot):
    assert "/conectar" in bot.dizer("/alertas", tipo="group")


def test_segredo_continua_obrigatorio(bot):
    corpo = {"message": {"text": "/ajuda", "chat": {"id": 555, "type": "private"}}}
    assert bot.api.post("/api/telegram/webhook", json=corpo).status_code == 401
    assert bot.chamadas == []


@pytest.mark.parametrize("corpo", [
    {}, {"message": None}, {"message": "x"}, {"message": {"chat": "x"}}, {"message": {"chat": {"id": "x", "type": "private"}}},
    {"message": {"chat": {"id": 555, "type": "private"}, "text": 5}}, {"update_id": [1]}, {"callback_query": "x"},
    {"callback_query": {}}, {"callback_query": {"id": 3, "message": None}},
    {"callback_query": {"from": {"id": 555}, "message": {"message_id": 1, "chat": {"id": 555, "type": "private"}}}},
])
def test_atualizacao_malformada_nao_derruba(bot, corpo):
    assert bot.enviar(corpo) == []


def test_falha_no_banco_durante_o_vinculo_responde_200(bot, monkeypatch):
    monkeypatch.setattr(market_cache, "supa_client", lambda: (_ for _ in ()).throw(RuntimeError("banco fora")))
    assert bot.dizer("/start ABCDEFGH") == tc.MSG_FALHA


# ── /cotacao ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("texto", ["/cotacao", "/Cotação", "/COTACAO@impacto_bot"])
def test_cotacao_em_formato_brasileiro(bot, monkeypatch, texto):
    dados = {"SB=F": {"spot": 19.5, "var": 1.234, "data": "2026-11-18"},
             "USDBRL=X": {"spot": 5.8125, "var": -0.5, "data": "2026-11-18"}, "CL=F": None}
    monkeypatch.setattr(briefing, "_mercado", lambda t, hoje: dados[t])
    assert bot.dizer(texto).split("\n") == [
        "Açúcar: 19,50 ¢/lb (+1,23%) em 18/11/2026",
        "Dólar: R$ 5,8125 (-0,50%) em 18/11/2026",
        "Açúcar em reais: R$ 2.598,75/t (R$ 129,94/saca)",
        "Petróleo WTI: indisponível no momento",
    ]


# ── /alerta ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("args,ticker,direcao,nivel", [
    ("dolar acima 25,80", "USDBRL=X", "acima", 25.8),
    ("Dólar ACIMA 25.80", "USDBRL=X", "acima", 25.8),
    ("açúcar abaixo de 18", "SB=F", "abaixo", 18),
    ("brent acima 1.234,56", "BZ=F", "acima", 1234.56),
    ("milho acima 1.234.567", "ZC=F", "acima", 1234567),
    ("sb=f abaixo 18,5", "SB=F", "abaixo", 18.5),
])
def test_alerta_cria_regra_do_dono_do_chat(bot, args, ticker, direcao, nivel):
    assert bot.dizer(f"/alerta {args}").startswith("Alerta criado: ")
    (r,) = _regras(bot.supa)
    assert (r["user_id"], r["tipo"], r["canal"], r["ativo"]) == ("u1", "preco_cruza", "telegram", True)
    assert (r["ticker"], r["params"]["direcao"], r["params"]["nivel"]) == (ticker, direcao, nivel)
    assert r["ultimo_estado"] is False


@pytest.mark.parametrize("args", [
    "", "dolar", "dolar acima", "dolar sobe 5,80", "acima 5,80", "dolar acima nan", "dolar acima inf", "dolar acima 0",
    "dolar acima 0,00", "dolar acima -5", "dolar acima 1e5", "dolar acima 1,234.56", "dolar acima 5,8,0",
    "dolar acima ٥", "dolar acima 1_000", "dolar acima " + "9" * 400, "x" * 30 + " acima 5",
])
def test_alerta_invalido_responde_uso_e_nao_cria(bot, args):
    texto = bot.dizer(f"/alerta {args}")
    assert texto == tc.USO_ALERTA and "Ex.: /alerta dolar acima 5,80" in texto
    assert not _regras(bot.supa)


def test_alerta_recusa_numero_ambiguo(bot):
    assert bot.dizer("/alerta ibovespa acima 130.000") == tc.USO_ALERTA
    assert not _regras(bot.supa)
    bot.dizer("/alerta dolar acima 25,800")
    assert _regras(bot.supa)[0]["params"]["nivel"] == 25.8


def test_alerta_ja_cruzado_cria_e_avisa(bot):
    texto = bot.dizer("/alerta acucar acima 10")  # o Yahoo simulado devolve 20
    assert "já está acima" in texto and "cruzar de novo" in texto
    assert _regras(bot.supa)[0]["ultimo_estado"] is True


def test_alerta_sem_preco_avisa(bot, yahoo):
    yahoo.vazio = True
    assert "Não foi possível confirmar o preço de BANANA" in bot.dizer("/alerta banana acima 10")


def test_alerta_repassa_as_mensagens_da_api(bot):
    assert "Código de ativo inválido" in bot.dizer("/alerta a/b acima 5")
    for _ in range(alertas.MAX_REGRAS_POR_USUARIO):
        _regra(bot.supa)
    assert bot.dizer("/alerta dolar acima 5").startswith("Limite de 20 alertas")


def test_update_repetido_nao_duplica_alerta(bot):
    assert len(bot.mensagem("/alerta dolar acima 25", update_id=42)) == 1
    assert bot.mensagem("/alerta dolar acima 25", update_id=42) == []
    assert len(_regras(bot.supa)) == 1


def test_memoria_tem_tamanho_limitado(monkeypatch):
    monkeypatch.setattr(tc, "MAX_MEMORIA", 5)
    tc._updates.clear()
    tc._usos.clear()
    for i in range(20):
        assert tc.repetido(i) is False
        tc._excesso("geral", i, (1, 60))
    assert len(tc._updates) == 5 and len(tc._usos) == 5


# ── /alertas e botões ──────────────────────────────────────────────────────────

def test_alertas_lista_so_os_da_pessoa_com_botoes(bot):
    r = _regra(bot.supa)
    _regra(bot.supa, user="u2", params={"nivel": 9.99, "direcao": "acima"})
    ((_, corpo),) = bot.mensagem("/alertas")
    assert "1. Dólar acima de 5,80 (ativo)" in corpo["text"] and "9,99" not in corpo["text"]
    (linha,) = corpo["reply_markup"]["inline_keyboard"]
    assert [b["callback_data"] for b in linha] == [f"pausar:{r['id']}", f"apagar:{r['id']}"]


def test_alertas_descreve_todos_os_tipos(bot):
    for tipo, p in {
        "variacao_diaria": {"pct": 3}, "vol_acima": {"pct": 30}, "posicao_limite": {"usina_id": "x", "safra": "2026/27"},
        "prob_cruzar": {"nivel": 6, "direcao": "acima", "horizonte": 20, "prob": 0.3},
        "sinal_tecnico": {"indicador": "rsi", "sentido": "compra"},
    }.items():
        _regra(bot.supa, tipo=tipo, params=p)
    texto = bot.dizer("/alertas")
    for trecho in ("3,0% ou mais", "volatilidade acima de 30,0%", "Safra 2026/27", "chance de 30,0%", "sinal de compra (RSI)"):
        assert trecho in texto


def test_alertas_vazio(bot):
    assert bot.dizer("/alertas").startswith("Você não tem alertas")


def test_botoes_pausam_e_reativam(bot):
    r = _regra(bot.supa)
    saida = bot.clicar(f"pausar:{r['id']}")
    assert r["ativo"] is False
    edicao = dict(saida)["editMessageText"]
    assert edicao["message_id"] == 9 and "(pausado)" in edicao["text"]
    assert edicao["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == f"reativar:{r['id']}"
    assert dict(saida)["answerCallbackQuery"] == {"callback_query_id": "cb1", "text": "Alerta pausado."}
    bot.clicar(f"reativar:{r['id']}")
    assert r["ativo"] is True


def test_apagar_pede_confirmacao(bot):
    r = _regra(bot.supa)
    corpo = dict(bot.clicar(f"apagar:{r['id']}"))["sendMessage"]
    assert len(_regras(bot.supa)) == 1
    dados = [b["callback_data"] for b in corpo["reply_markup"]["inline_keyboard"][0]]
    assert dados == [f"confirmar:{r['id']}", f"cancelar:{r['id']}"]
    assert all(len(d.encode()) <= 64 for d in dados)
    bot.clicar(dados[1])
    assert len(_regras(bot.supa)) == 1
    bot.clicar(dados[0])
    assert not _regras(bot.supa)


@pytest.mark.parametrize("acao", ["pausar", "reativar", "apagar", "confirmar"])
def test_regra_alheia_se_comporta_como_inexistente(bot, acao):
    alheia = _regra(bot.supa, user="u2", ativo=acao != "reativar")
    antes = dict(alheia)
    alheio = bot.clicar(f"{acao}:{alheia['id']}")
    inexistente = bot.clicar(f"{acao}:11111111-1111-1111-1111-111111111111")
    assert alheio == inexistente == [("answerCallbackQuery", {"callback_query_id": "cb1", "text": "Alerta não encontrado."})]
    assert _regras(bot.supa) == [antes]


@pytest.mark.parametrize("kw", [{"de": 777}, {"tipo": "group"}, {"chat": 999}])
def test_botao_fora_da_conversa_privada_do_dono_nao_age(bot, kw):
    r = _regra(bot.supa)
    bot.clicar(f"confirmar:{r['id']}", **kw)
    assert len(_regras(bot.supa)) == 1


@pytest.mark.parametrize("dados", ["", "pausar", "pausar:abc", "xyz:11111111-1111-1111-1111-111111111111"])
def test_botao_com_dados_invalidos(bot, dados):
    assert bot.clicar(dados)[-1][1]["text"] == "Botão inválido."


# ── /posicao ───────────────────────────────────────────────────────────────────

def test_posicao_so_das_usinas_da_pessoa(bot):
    safra = painel._safra_atual(datetime.now(alertas.BRT).date())
    t = bot.supa.table
    for user, uid, nome in (("u1", U1, "Usina Minha"), ("u2", U2, "Usina Alheia")):
        t("user_usinas").insert({"user_id": user, "usina_id": uid, "usinas": {"id": uid, "nome": nome}}).execute()
        t("politica_hedge").insert({"usina_id": uid, "safra": safra, "minimo_pct": 40, "maximo_pct": 70,
                                    "producao_estimada_t": 1000}).execute()
    for s, v in ((safra, 355), ("2001/02", 500)):
        t("posicoes").insert({"usina_id": U1, "safra": s, "instrumento": "fixacao_acucar", "volume": v,
                              "preco_fixado": 20, "premio": 0}).execute()
    texto = bot.dizer("/posicao")
    assert f"safra {safra}" in texto
    assert "Usina Minha: 35,5% fixado, abaixo da política (40,0% a 70,0%)" in texto
    assert "Alheia" not in texto


def test_posicao_sem_usina_e_sem_politica(bot):
    assert "nenhuma usina" in bot.dizer("/posição")
    bot.supa.table("user_usinas").insert({"user_id": "u1", "usina_id": U1, "usinas": {"nome": "Minha"}}).execute()
    assert "Minha: sem política" in bot.dizer("/posicao")


# ── /briefing ──────────────────────────────────────────────────────────────────

@pytest.fixture
def comum(monkeypatch):
    c = {"acucar": {"spot": 19.5, "var": 1.2, "data": "2026-11-18"}, "dolar": None, "focus": {}, "manchetes": None}
    monkeypatch.setattr(briefing, "conteudo_comum", lambda hoje: c)
    monkeypatch.setattr(tc, "_hoje", lambda: date(2026, 11, 18))
    return c


def test_briefing_so_com_eventos_da_pessoa_e_sem_marcar_envio(bot, comum):
    bot.supa.table("preferencias_usuario").insert({"user_id": "u1", "briefing_email": True}).execute()
    for user, msg in (("u1", "meu alerta"), ("u2", "alerta alheio")):
        bot.supa.table("alert_events").insert({"user_id": user, "dia": "2026-11-17", "mensagem": msg}).execute()
    antes = [dict(p) for p in bot.supa.db["preferencias_usuario"].values()]
    texto = bot.dizer("/briefing")
    assert "meu alerta" in texto and "alheio" not in texto and "+1,20%" in texto
    assert list(bot.supa.db["preferencias_usuario"].values()) == antes


def test_briefing_longo_vai_em_partes(bot, comum):
    comum["manchetes"] = [{"title": "😀" * 5000, "source": "F"}, {"title": "fim", "source": "F"}]
    saida = bot.mensagem("/briefing")
    assert len(saida) > 1
    assert all(0 < len(c["text"].encode("utf-16-le")) // 2 <= 4096 for _, c in saida)
    assert sum(c["text"].count("😀") for _, c in saida) == 5000 and "fim (F)" in saida[-1][1]["text"]


# ── Limite e falhas ────────────────────────────────────────────────────────────

def test_limite_do_briefing_e_por_chat(bot, comum):
    for _ in range(tc.LIMITE_BRIEFING[0]):
        assert bot.dizer("/briefing").startswith("Briefing")
    assert bot.dizer("/briefing") == tc.MSG_LIMITE_BRIEFING
    assert bot.dizer("/briefing", chat=777).startswith("Briefing")
    assert bot.dizer("/ajuda") == tc.AJUDA


def test_limite_geral_avisa_uma_vez_e_passa_com_o_tempo(bot, monkeypatch):
    r = _regra(bot.supa)
    relogio = [1000.0]
    monkeypatch.setattr(tc.time, "monotonic", lambda: relogio[0])
    for _ in range(tc.LIMITE_COMANDOS[0]):
        assert bot.dizer("/ajuda") == tc.AJUDA
    assert bot.dizer("/ajuda") == tc.MSG_LIMITE
    assert bot.mensagem("/ajuda") == []
    assert bot.clicar(f"pausar:{r['id']}")[-1][1]["text"] == tc.MSG_LIMITE and r["ativo"] is True
    assert bot.dizer("/ajuda", chat=777) == tc.AJUDA
    relogio[0] += tc.LIMITE_COMANDOS[1] + 1
    assert bot.dizer("/ajuda") == tc.AJUDA


def test_falha_no_comando_responde_amigavel_sem_vazar(bot, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)

    def quebra(*_):
        raise RuntimeError(f"https://api.telegram.org/bot{TOKEN}/x")

    monkeypatch.setattr(briefing, "_mercado", quebra)
    assert bot.dizer("/cotacao") == tc.MSG_FALHA
    monkeypatch.setattr(tc.rotas_alertas, "alterar", quebra)
    assert bot.clicar("pausar:11111111-1111-1111-1111-111111111111")[-1][1]["text"] == tc.MSG_FALHA
    assert "RuntimeError" in caplog.text and TOKEN not in caplog.text


def test_falha_na_bot_api_nao_vaza_o_token(bot, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)

    def post(url, **_):
        raise requests.ConnectionError(f"falhou {url}")

    monkeypatch.setattr(telegram_bot.requests, "post", post)
    r = _regra(bot.supa)
    for corpo in (
        {"message": {"text": "/ajuda", "chat": {"id": 555, "type": "private"}}},
        {"callback_query": {"id": "cb1", "from": {"id": 555}, "data": f"pausar:{r['id']}",
                            "message": {"message_id": 9, "chat": {"id": 555, "type": "private"}}}},
    ):
        resp = bot.api.post("/api/telegram/webhook", json=corpo, headers=H)
        assert resp.status_code == 200 and TOKEN not in resp.text
    with pytest.raises(RuntimeError) as e:
        telegram_bot.responder_botao("cb1")
    assert TOKEN not in str(e.value)
    assert "Telegram: " in caplog.text and TOKEN not in caplog.text


def test_comando_lento_roda_depois_da_resposta(bot):
    from routers.telegram import webhook
    resp = webhook({"message": {"text": "/ajuda", "chat": {"id": 555, "type": "private"}}}, "webhook-secreto")
    assert resp.status_code == 200 and bot.chamadas == []
    assert resp.background.func is tc.tratar_comando
