"""Teclado fixo, rótulos e menu do bot do Telegram. Supabase e Bot API simulados. Sem rede."""
from types import SimpleNamespace

import pytest
import requests

import telegram_bot
import telegram_comandos as tc
import telegram_teclado as tt

TOKEN = "123:TOKEN-SECRETO"
H = {"X-Telegram-Bot-Api-Secret-Token": "webhook-secreto"}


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

    return SimpleNamespace(api=api, supa=supa, chamadas=chamadas, enviar=enviar, mensagem=mensagem)


def _regra(supa, user="u1", **campos):
    return supa.table("alert_rules").insert({
        "user_id": user, "tipo": "preco_cruza", "ticker": "USDBRL=X", "params": {"nivel": 5.8, "direcao": "acima"},
        "canal": "telegram", "cooldown_horas": 24, "ativo": True, **campos}).execute().data[0]


@pytest.fixture
def cotacao(monkeypatch):
    """Substitui /cotacao por um espião: registra as execuções e devolve um texto fixo."""
    chamadas = []

    def fake(user, chat_id, args):
        chamadas.append((user["id"], chat_id))
        return "COTAÇÃO OK", None

    monkeypatch.setitem(tc.COMANDOS, "cotacao", fake)
    return chamadas


def _envios(saida):
    """Mensagens enviadas (sendMessage) como (texto, reply_markup)."""
    return [(c["text"], c.get("reply_markup")) for m, c in saida if m == "sendMessage"]


# ── Rótulos ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("texto, comando", [
    ("Cotação", "cotacao"), ("cotacao", "cotacao"), ("COTAÇÃO", "cotacao"), ("  Posição ", "posicao"),
    ("alertas", "alertas"), ("Briefing", "briefing"), ("Semana", "semana"), ("FIXAR", "fixar"), ("Ajuda", "ajuda"),
])
def test_rotulo_vira_comando(texto, comando):
    assert tt.comando_do_rotulo(texto) == comando


@pytest.mark.parametrize("texto", ["bom dia", "cotação do dia", "/cotacao", "", "Menu", "Cotacao!"])
def test_texto_que_nao_e_rotulo_nao_vira_comando(texto):
    assert tt.comando_do_rotulo(texto) is None


def test_teclado_tem_as_duas_colunas_e_e_fixo():
    linhas = [[b["text"] for b in linha] for linha in tt.TECLADO["keyboard"]]
    assert linhas == [["Cotação", "Posição"], ["Alertas", "Briefing"], ["Semana", "Fixar"], ["Ajuda"]]
    assert tt.TECLADO["resize_keyboard"] is True and tt.TECLADO["is_persistent"] is True


# ── Critérios de aceite ────────────────────────────────────────────────────────

@pytest.mark.parametrize("texto", ["Cotação", "cotacao", "COTAÇÃO"])
def test_rotulo_em_chat_vinculado_executa_o_comando(bot, cotacao, texto):
    saida = bot.mensagem(texto)
    assert cotacao == [("u1", 555)]
    assert _envios(saida) == [("COTAÇÃO OK", tt.TECLADO)]


def test_rotulo_respeita_o_limite_de_comandos(bot, cotacao, monkeypatch):
    monkeypatch.setattr(tc, "LIMITE_COMANDOS", (1, 60))
    bot.mensagem("Cotação")
    saida = bot.mensagem("Cotação")
    assert len(cotacao) == 1
    assert _envios(saida) == [(tc.MSG_LIMITE, None)]


def test_bom_dia_segue_ignorado(bot, cotacao):
    assert bot.mensagem("bom dia") == []
    assert cotacao == []


def test_rotulo_em_grupo_nao_executa(bot, cotacao):
    assert bot.mensagem("Cotação", tipo="group") == []
    assert cotacao == []


def test_rotulo_de_chat_nao_vinculado_recebe_orientacao_sem_teclado(bot, cotacao):
    saida = bot.mensagem("Alertas", chat=999)
    assert cotacao == []
    assert _envios(saida) == [(tc.MSG_VINCULE, None)]


def test_comando_sem_botoes_inline_leva_o_teclado(bot, cotacao):
    saida = bot.mensagem("/cotacao")
    assert _envios(saida) == [("COTAÇÃO OK", tt.TECLADO)]
    assert "inline_keyboard" not in saida[0][1]["reply_markup"]


def test_alertas_com_botoes_inline_continua_igual(bot):
    _regra(bot.supa)
    saida = bot.mensagem("/alertas")
    texto, marcacao = _envios(saida)[0][0], _envios(saida)[0][1]
    assert "Seus alertas:" in texto
    assert set(marcacao) == {"inline_keyboard"}
    assert marcacao["inline_keyboard"][0][0]["callback_data"].startswith("pausar:")


def test_ajuda_mostra_o_menu_e_so_vai_teclado_a_quem_esta_vinculado(bot):
    texto, marcacao = _envios(bot.mensagem("/ajuda"))[0]
    assert "/menu" in texto and marcacao == tt.TECLADO
    assert _envios(bot.mensagem("/ajuda", chat=999)) == [(tc.AJUDA, None)]


def test_update_repetido_com_rotulo_nao_executa_duas_vezes(bot, cotacao):
    corpo = {"update_id": 42, "message": {"text": "Cotação", "chat": {"id": 555, "type": "private"}}}
    bot.enviar(corpo)
    assert bot.enviar(corpo) == []
    assert len(cotacao) == 1


# ── /menu e lista de comandos ──────────────────────────────────────────────────

def test_menu_mostra_teclado_e_atualiza_a_lista(bot):
    saida = bot.mensagem("/menu")
    assert _envios(saida) == [(tt.MSG_MENU, tt.TECLADO)]
    lista = [c for m, c in saida if m == "setMyCommands"]
    assert len(lista) == 2  # privado (sem escopo) e grupos
    nomes = [c["command"] for c in lista[0]["commands"]]
    assert nomes == ["menu", "cotacao", "alerta", "alertas", "posicao", "briefing", "semana", "fixar", "ajuda"]
    assert all(c["description"] for c in lista[0]["commands"]) and "scope" not in lista[0]
    assert lista[1]["scope"] == {"type": "all_group_chats"}


def test_menu_sem_vinculo_nao_manda_teclado(bot):
    saida = bot.mensagem("/menu", chat=999)
    assert _envios(saida) == [(tc.MSG_VINCULE, None)]
    assert not [m for m, _ in saida if m == "setMyCommands"]


def test_falha_em_setmycommands_nao_afeta_o_menu(bot, monkeypatch, caplog):
    def falha(url, json=None, **_):
        bot.chamadas.append((url.rsplit("/", 1)[1], json))
        if url.endswith("/setMyCommands"):
            raise requests.ConnectionError(f"https://api.telegram.org/bot{TOKEN}/setMyCommands")
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(telegram_bot.requests, "post", falha)
    with caplog.at_level("WARNING"):
        saida = bot.mensagem("/menu")
    assert _envios(saida) == [(tt.MSG_MENU, tt.TECLADO)]
    assert "RuntimeError" in caplog.text  # _chamar converte o erro de rede sem o texto original
    assert TOKEN not in caplog.text


def test_setmycommands_com_erro_http_nao_vaza_o_token(monkeypatch, caplog):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setattr(telegram_bot.requests, "post",
                        lambda url, json=None, **_: SimpleNamespace(status_code=400))
    with caplog.at_level("WARNING"):
        tt.atualizar_comandos()
    assert "RuntimeError" in caplog.text
    assert TOKEN not in caplog.text


def test_setmycommands_sem_token_nao_levanta(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    tt.atualizar_comandos()  # não pode levantar


@pytest.mark.parametrize("falha_no_grupo", [False, True])
def test_falha_de_uma_lista_nao_impede_a_outra(monkeypatch, caplog, falha_no_grupo):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    enviados = []

    def post(url, json=None, **_):
        enviados.append(json)
        if ("scope" in json) == falha_no_grupo:
            raise requests.Timeout(f"https://api.telegram.org/bot{TOKEN}/setMyCommands")
        return SimpleNamespace(status_code=200)
    monkeypatch.setattr(telegram_bot.requests, "post", post)
    with caplog.at_level("WARNING"):
        tt.atualizar_comandos()
    assert len(enviados) == 2
    assert enviados[1] == {"commands": tt.COMANDOS_GRUPO, "scope": {"type": "all_group_chats"}}
    assert "scope" not in enviados[0] and enviados[0]["commands"] == tt.COMANDOS_TELEGRAM
    assert caplog.text.count("RuntimeError") == 1 and TOKEN not in caplog.text  # só o tipo, sem a URL


def test_lista_do_grupo_sem_posicao_nem_fixar():
    nomes = [c["command"] for c in tt.COMANDOS_GRUPO]
    assert nomes == ["menu", "cotacao", "briefing", "semana", "alerta", "alertas", "conectar", "desconectar", "ajuda"]
    assert not {"posicao", "fixar"} & set(nomes)


def test_vinculo_concluido_leva_teclado_e_atualiza_comandos(bot, monkeypatch):
    codigo = bot.api.post("/api/telegram/codigo").json()["codigo"]
    saida = bot.enviar({"message": {"text": f"/start {codigo}", "chat": {"id": 888, "type": "private"}}})
    assert [m for m, _ in saida] == ["sendMessage", "setMyCommands", "setMyCommands"]
    assert _envios(saida)[0][1] == tt.TECLADO


def test_vinculo_com_setmycommands_falhando_ainda_confirma(bot, monkeypatch):
    codigo = bot.api.post("/api/telegram/codigo").json()["codigo"]

    def falha(url, json=None, **_):
        bot.chamadas.append((url.rsplit("/", 1)[1], json))
        if url.endswith("/setMyCommands"):
            raise requests.Timeout("timeout")
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(telegram_bot.requests, "post", falha)
    saida = bot.enviar({"message": {"text": f"/start {codigo}", "chat": {"id": 888, "type": "private"}}})
    assert _envios(saida)[0][0].startswith("Pronto.")
    assert _envios(saida)[0][1] == tt.TECLADO


# ── Divisão de textos longos ───────────────────────────────────────────────────

def test_teclado_vai_so_na_ultima_parte(monkeypatch):
    enviados = []
    monkeypatch.setattr(telegram_bot, "enviar_mensagem",
                        lambda chat, texto, reply_markup=None: enviados.append((texto, reply_markup)))
    tc._enviar(555, "a" * 1500 + "\n" + "b" * 1500, None, tt.TECLADO)
    assert len(enviados) == 2
    assert enviados[0][1] is None and enviados[1][1] == tt.TECLADO
