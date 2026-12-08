"""/fixar pelo Telegram: resumo, confirmação única e desfazer. Supabase, Yahoo e Bot API simulados."""
import base64
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

import pytest

import briefing
import telegram_comandos as tc
import telegram_fixar as tf
from routers import posicoes
from test_telegram_comandos import bot  # noqa: F401  (fixture)

A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ALHEIA = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"


@pytest.fixture
def fx(bot, monkeypatch):  # noqa: F811
    """u1 é da usina A (chat 555); u2 é da ALHEIA (chat 777). Mercado: açúcar 18 e dólar 5,50."""
    tf._encerradas.clear()
    monkeypatch.setattr(tc, "_hoje", lambda: date(2026, 11, 18))
    bot.mercado = {"SB=F": {"spot": 18.0, "var": 0, "data": "2026-11-17"},
                   "USDBRL=X": {"spot": 5.5, "var": 0, "data": "2026-11-17"}}
    monkeypatch.setattr(briefing, "_mercado", lambda t, hoje: bot.mercado[t])
    _associar(bot, "u1", A, "Usina A")
    _associar(bot, "u2", ALHEIA, "Usina Alheia")
    return bot


def _associar(b, user, usina, nome):
    b.supa.db.setdefault("user_usinas", {})[(user, usina)] = {
        "user_id": user, "usina_id": usina, "usinas": {"id": usina, "nome": nome}}


def _politica(b, usina=A, safra="2026/27", **kw):
    b.supa.table("politica_hedge").insert({"usina_id": usina, "safra": safra, "minimo_pct": 10, "maximo_pct": 60,
                                           "producao_estimada_t": 4000, **kw}).execute()


def _linhas(b):
    return list(b.supa.db.get("posicoes", {}).values())


def _pedir(b, texto="/fixar 500t 18,20", **kw):
    """Envia o comando e devolve (texto, {rótulo: callback_data})."""
    ((metodo, corpo),) = b.mensagem(texto, **kw)
    assert metodo == "sendMessage"
    return corpo["text"], _botoes(corpo)


def _botoes(corpo):
    return {x["text"]: x["callback_data"] for linha in corpo.get("reply_markup", {}).get("inline_keyboard", []) for x in linha}


def _tocar(b, dados, msg=9, chat=555):
    """Toca num botão da mensagem `msg` e devolve (aviso, corpo da última edição ou None)."""
    saida = b.enviar({"callback_query": {"id": "cb", "from": {"id": chat}, "data": dados,
                                         "message": {"message_id": msg, "chat": {"id": chat, "type": "private"}}}})
    avisos = [c["text"] for m, c in saida if m == "answerCallbackQuery"]
    edicoes = [c for m, c in saida if m == "editMessageText"]
    assert len(avisos) == 1
    return avisos[0], (edicoes[-1] if edicoes else None)


def _alvo(usina=A, **kw):
    return tf._empacotar({"ano": 2026, "volume": 50000, "preco": 182000, "cambio": 0,
                          "criado": int(time.time()), **kw}, usina)


# ── Resumo ─────────────────────────────────────────────────────────────────────

def test_resumo_do_exemplo_e_nada_gravado(fx):
    _politica(fx)
    fx.supa.table("posicoes").insert({"usina_id": A, "safra": "2026/27", "instrumento": "fixacao_acucar", "volume": 1000}).execute()
    texto, botoes = _pedir(fx)
    assert texto.split("\n") == [
        "Confira a fixação antes de confirmar:", "", "Usina: Usina A", "Safra: 2026/27", "Volume: 500,00 t",
        "Preço: 18,20 ¢/lb", "Câmbio: sem câmbio fixado", "Fixado: 25,00% → 37,50%",
        "Política: dentro da faixa (10,0% a 60,0%)"]
    assert list(botoes) == ["Confirmar", "Cancelar"]
    assert len(_linhas(fx)) == 1


@pytest.mark.parametrize("texto,volume,preco,cambio,safra", [
    ("/fixar 500t 18,20", 500, 18.2, None, "2026/27"),
    ("/fixar 500 18,20", 500, 18.2, None, "2026/27"),
    ("/fixar 500 t 18,20 dolar 5,60", 500, 18.2, 5.6, "2026/27"),
    ("/FIXAR 1.500,25T 18.2 Dólar 5,6012 safra 2027/28", 1500.25, 18.2, 5.6012, "2027/28"),
    ("/fixar 1500t 18,2001 safra 2099/00", 1500, 18.2001, None, "2099/00"),
])
def test_confirmar_grava_uma_linha_com_os_campos_certos(fx, texto, volume, preco, cambio, safra):
    resumo, botoes = _pedir(fx, texto)
    assert f"Safra: {safra}" in resumo and f"Volume: {tc._nivel(volume)} t" in resumo
    assert ("R$ 5,60" in resumo) if cambio else ("sem câmbio fixado" in resumo)
    assert _linhas(fx) == []
    aviso, corpo = _tocar(fx, botoes["Confirmar"])
    assert aviso == "Fixação registrada." and _botoes(corpo) == {"Desfazer": "fxdesf:"}
    (p,) = _linhas(fx)
    assert (p["usina_id"], p["safra"], p["instrumento"]) == (A, safra, "fixacao_acucar")
    assert (p["volume"], p["preco_fixado"], p["cambio_fixado"]) == (volume, preco, cambio)
    assert (p["criado_por"], p["observacao"], p["premio"]) == ("u1", "Registrada pelo Telegram", 0)


@pytest.mark.parametrize("hoje,safra", [(date(2027, 3, 31), "2026/27"), (date(2027, 4, 1), "2027/28")])
def test_safra_na_virada_de_abril(fx, monkeypatch, hoje, safra):
    monkeypatch.setattr(tc, "_hoje", lambda: hoje)
    _, botoes = _pedir(fx)
    _tocar(fx, botoes["Confirmar"])
    assert [p["safra"] for p in _linhas(fx)] == [safra]


def test_safra_do_resumo_vale_mesmo_se_virar_antes_do_confirmar(fx, monkeypatch):
    monkeypatch.setattr(tc, "_hoje", lambda: date(2027, 3, 31))
    _, botoes = _pedir(fx)
    monkeypatch.setattr(tc, "_hoje", lambda: date(2027, 4, 1))
    _tocar(fx, botoes["Confirmar"])
    assert [p["safra"] for p in _linhas(fx)] == ["2026/27"]


@pytest.mark.parametrize("args,trecho", [
    ("", "/fixar 500t 18,20"), ("500t", "/fixar 500t"), ("500 t", "/fixar 500t"), ("abc 18", "abc"),
    ("1.500t 18,20", "1500 ou 1.500,00"), ("500t 18.200", "1500 ou 1.500,00"), ("500 18,20 dolar 5.600", "1500 ou 1.500,00"),
    ("-500t 18,20", "-500"), ("0 18,20", "número"), ("500 0", "número"), ("inf 18", "inf"), ("nan 18", "nan"),
    ("500,123 18", "casas"), ("500 18,20001", "casas"), ("500 18 dolar 5,60001", "casas"),
    ("500 18 dolar", "Use:"), ("500 18 dolar 5 dolar 6", "Use:"), ("500 18 safra 2026/28", "Safra"), ("500 18 safra 26/27", "Safra"),
    ("500 18 call", "Use:"), ("10000000000000 18", "limite"), ("500 1000000", "limite"), ("500 18 dolar 1000000", "limite"),
    ("9" * 100 + " 18", "limite"), ("9" * 400 + " 18", "número"),
])
def test_argumento_invalido_explica_e_nao_mostra_confirmar(fx, args, trecho):
    texto, botoes = _pedir(fx, f"/fixar {args}")
    assert trecho in texto and "Ex.: /fixar 500t 18,20" in texto and not botoes
    assert _linhas(fx) == []


def test_sem_usina_avisa_e_ajuda_cita_o_comando(fx):
    fx.supa.db["user_usinas"].clear()
    assert _pedir(fx) == ("Você não está associado a nenhuma usina.", {})
    assert "/fixar" in tc.AJUDA
    assert _pedir(fx, chat=999) == (tc.MSG_VINCULE, {})


def test_varias_usinas_escolhe_antes_do_resumo(fx):
    _associar(fx, "u1", B, "Usina B")
    texto, botoes = _pedir(fx)
    assert list(botoes) == ["Usina A", "Usina B", "Cancelar"] and "Alheia" not in texto
    _, corpo = _tocar(fx, botoes["Usina B"])
    assert "Usina: Usina B" in corpo["text"] and _linhas(fx) == []
    _tocar(fx, _botoes(corpo)["Confirmar"])
    assert [p["usina_id"] for p in _linhas(fx)] == [B]


@pytest.mark.parametrize("texto,trechos", [
    ("/fixar 500t 21,60 dolar 6,60", []),                       # exatamente 20%: sem aviso
    ("/fixar 500t 21,61", ["Preço a mais de 20%"]),
    ("/fixar 500t 14,39 dolar 4,39", ["Preço a mais de 20%", "Câmbio a mais de 20%"]),
    ("/fixar 4000,00t 18", []),
    ("/fixar 4001t 18", ["passa de 100%"]),
])
def test_avisos_nao_bloqueiam(fx, texto, trechos):
    _politica(fx)
    resumo, botoes = _pedir(fx, texto)
    assert resumo.count("⚠️") == len(trechos) and all(t in resumo for t in trechos)
    assert "Confirmar" in botoes


def test_mercado_indisponivel_e_politica_ausente_nao_impedem(fx):
    fx.mercado = {"SB=F": None, "USDBRL=X": None}
    resumo, botoes = _pedir(fx, "/fixar 500t 99 dolar 99")
    assert "Confirmar" in botoes and "⚠️" not in resumo and "Política: nenhuma" in resumo


def test_politica_abaixo_e_sem_producao(fx):
    _politica(fx, minimo_pct=50)
    assert "Política: abaixo" in _pedir(fx)[0]
    fx.supa.db["politica_hedge"].clear()
    _politica(fx, producao_estimada_t=None)
    assert "sem produção estimada" in _pedir(fx)[0]


# ── Sem duplicar ───────────────────────────────────────────────────────────────

def test_confirmar_duas_vezes_e_apos_reinicio_grava_uma(fx):
    _, botoes = _pedir(fx)
    _tocar(fx, botoes["Confirmar"])
    tf._encerradas.clear()  # reinício do processo
    tc._updates.clear()
    aviso, corpo = _tocar(fx, botoes["Confirmar"])
    assert "já estava registrada" in aviso and "Desfazer" in _botoes(corpo)
    assert len(_linhas(fx)) == 1
    _tocar(fx, botoes["Confirmar"], msg=10)  # outra mensagem é outro pedido
    assert len(_linhas(fx)) == 2


@pytest.mark.parametrize("processos", [1, 2])
def test_confirmar_simultaneo_grava_uma(fx, monkeypatch, processos):
    """Com 2 processos a trava não ajuda: só a chave primária segura."""
    barreira = threading.Barrier(2)
    original = posicoes.inserir_posicao
    if processos == 2:
        monkeypatch.setattr(tf, "_trava", _SemTrava())

        def inserir(*a):
            barreira.wait(5)
            original(*a)
        monkeypatch.setattr(posicoes, "inserir_posicao", inserir)
    alvo = _alvo()
    with ThreadPoolExecutor(2) as pool:
        avisos = list(pool.map(lambda _: tf._confirmar({"id": "u1"}, 555, 9, alvo), range(2)))
    assert len(_linhas(fx)) == 1
    assert sorted(a.startswith("Fixação registrada") for a in avisos) == [False, True]
    assert any("já estava registrada" in a for a in avisos)


class _SemTrava:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def test_outro_erro_de_banco_nao_vira_ja_registrada(fx, monkeypatch):
    def falha(*_):
        raise RuntimeError("violação de check")
    monkeypatch.setattr(posicoes, "inserir_posicao", falha)
    aviso, corpo = _tocar(fx, f"fxok:{_alvo()}")
    assert aviso == tc.MSG_FALHA and corpo is None and _linhas(fx) == []


def test_resposta_do_banco_perdida_depois_de_gravar(fx, monkeypatch):
    original = posicoes.inserir_posicao

    def grava_e_cai(*a):
        original(*a)
        raise TimeoutError
    monkeypatch.setattr(posicoes, "inserir_posicao", grava_e_cai)
    aviso, corpo = _tocar(fx, f"fxok:{_alvo()}")
    assert "já estava registrada" in aviso and "Desfazer" in _botoes(corpo) and len(_linhas(fx)) == 1


# ── Segurança ──────────────────────────────────────────────────────────────────

def test_quem_saiu_da_usina_nao_grava_nem_ve(fx):
    _, botoes = _pedir(fx)
    del fx.supa.db["user_usinas"][("u1", A)]
    aviso, corpo = _tocar(fx, botoes["Confirmar"])
    assert aviso == posicoes.MSG_SEM_ACESSO and _linhas(fx) == []
    assert "Usina A" not in corpo["text"] and not _botoes(corpo)


def test_quem_saiu_depois_de_registrar_nao_ve_nem_desfaz(fx):
    _tocar(fx, f"fxok:{_alvo()}")
    del fx.supa.db["user_usinas"][("u1", A)]
    for dados in (f"fxok:{_alvo()}", "fxnao:", "fxdesf:"):
        aviso, corpo = _tocar(fx, dados)
        assert "Usina A" not in aviso + str(corpo) and "18,20" not in aviso + str(corpo)
    assert len(_linhas(fx)) == 1


@pytest.mark.parametrize("acao", ["fxok", "fxusina"])
def test_usina_alheia_no_callback_e_recusada(fx, acao):
    aviso, corpo = _tocar(fx, f"{acao}:{_alvo(ALHEIA)}")
    assert aviso == posicoes.MSG_SEM_ACESSO and "Alheia" not in corpo["text"] and _linhas(fx) == []


@pytest.mark.parametrize("alvo", [
    "", "x", "A" * 52, "_" * 52, "é" * 52, "A" * 51, "A" * 53, "A" * 51 + "=", "A" * 51 + "\n", A,
])
@pytest.mark.parametrize("acao", ["fxok", "fxusina"])
def test_callback_adulterado_e_recusado(fx, acao, alvo):
    aviso, corpo = _tocar(fx, f"{acao}:{alvo}")
    assert aviso == "Botão inválido." and corpo is None and _linhas(fx) == []


@pytest.mark.parametrize("campos", [
    {"volume": 0}, {"volume": 10 ** 15}, {"volume": 2 ** 56 - 1}, {"preco": 0}, {"preco": 10 ** 10},
    {"cambio": 10 ** 10}, {"ano": 0}, {"ano": 1999}, {"ano": 65535},
])
def test_numero_fora_do_limite_no_callback_e_recusado(fx, campos):
    assert _tocar(fx, f"fxok:{_alvo(**campos)}")[0] == "Botão inválido."
    assert _linhas(fx) == []


@pytest.mark.parametrize("criado", [lambda: int(time.time()) - tf.VALIDADE - 5, lambda: int(time.time()) + 4000])
def test_pedido_vencido_nao_grava(fx, criado):
    assert "venceu" in _tocar(fx, f"fxok:{_alvo(criado=criado())}")[0]
    assert _linhas(fx) == []


def test_chat_sem_vinculo_nao_grava(fx):
    assert _tocar(fx, f"fxok:{_alvo()}", chat=999)[0] == tc.MSG_VINCULE
    assert _linhas(fx) == []


# ── callback_data ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("volume,preco,cambio", [
    ("9999999999999,99", "999999,9999", "999999,9999"), ("0,01", "0,0001", "0,0001"), ("0,29", "18,2003", "5,6007"),
    ("1234567890123,57", "123456,7891", "5,1"),
])
def test_callback_cabe_em_64_bytes_e_valor_gravado_e_o_mostrado(fx, volume, preco, cambio):
    _associar(fx, "u1", B, "Usina B")
    _, botoes = _pedir(fx, f"/fixar {volume}t {preco} dolar {cambio}")
    assert all(1 <= len(d.encode()) <= 64 for d in botoes.values())
    _, corpo = _tocar(fx, botoes["Usina A"])
    assert all(len(d.encode()) <= 64 for d in _botoes(corpo).values())
    _tocar(fx, _botoes(corpo)["Confirmar"])
    (p,) = _linhas(fx)
    assert (p["volume"], p["preco_fixado"], p["cambio_fixado"]) == tuple(float(x.replace(",", ".")) for x in (volume, preco, cambio))
    for valor in ("volume", "preco_fixado", "cambio_fixado"):
        assert tc._nivel(p[valor]) in corpo["text"]


def test_empacotar_ida_e_volta(fx):
    alvo = _alvo(volume=10 ** 15 - 1, preco=10 ** 10 - 1, cambio=10 ** 10 - 1)
    pedido, pos = tf._desempacotar(alvo)
    assert pos.usina_id == A and tf._empacotar(pedido, A) == alvo
    assert base64.urlsafe_b64decode(alvo)[:16] == UUID(A).bytes


# ── Cancelar e desfazer ────────────────────────────────────────────────────────

def test_cancelar_tira_os_botoes_e_confirmar_atrasado_nao_grava(fx):
    _, botoes = _pedir(fx)
    _, corpo = _tocar(fx, botoes["Cancelar"])
    assert "Nada foi registrado" in corpo["text"] and not _botoes(corpo)
    assert _tocar(fx, botoes["Confirmar"])[0] == tf.MSG_ENCERRADA
    assert _linhas(fx) == []


def test_cancelar_depois_de_registrado_nao_diz_que_nada_foi_gravado(fx):
    _, botoes = _pedir(fx)
    _tocar(fx, botoes["Confirmar"])
    aviso, corpo = _tocar(fx, botoes["Cancelar"])
    assert "já estava registrada" in aviso and "Desfazer" in _botoes(corpo) and len(_linhas(fx)) == 1


def test_desfazer_apaga_so_a_propria_e_confirmar_antigo_nao_regrava(fx):
    fx.supa.table("posicoes").insert({"usina_id": A, "safra": "2026/27", "criado_por": "u1", "volume": 1,
                                      "instrumento": "fixacao_acucar", "observacao": tf.OBSERVACAO}).execute()
    _, botoes = _pedir(fx)
    _tocar(fx, botoes["Confirmar"])
    aviso, corpo = _tocar(fx, "fxdesf:")
    assert aviso == "Fixação desfeita." and not _botoes(corpo)
    assert [p["volume"] for p in _linhas(fx)] == [1]
    aviso, corpo = _tocar(fx, botoes["Confirmar"])
    assert aviso == tf.MSG_ENCERRADA and not _botoes(corpo)
    assert _tocar(fx, "fxdesf:")[0] == "Fixação não encontrada."
    assert [p["volume"] for p in _linhas(fx)] == [1]


@pytest.mark.parametrize("mudanca", [
    {"created_at": (datetime.now(timezone.utc) - timedelta(hours=24, minutes=1)).isoformat()},
    {"observacao": "lançada no site"}, {"observacao": None}, {"criado_por": "u2"}, {"criado_por": None},
])
def test_desfazer_recusado(fx, mudanca):
    _tocar(fx, f"fxok:{_alvo()}")
    _linhas(fx)[0].update(mudanca)
    aviso, _ = _tocar(fx, "fxdesf:")
    assert "desfeita" not in aviso and len(_linhas(fx)) == 1
    if "created_at" in mudanca:
        assert "site" in aviso


def test_desfazer_pouco_antes_de_24_horas(fx):
    _tocar(fx, f"fxok:{_alvo()}")
    _linhas(fx)[0]["created_at"] = (datetime.now(timezone.utc) - timedelta(hours=23, minutes=59)).isoformat()
    assert _tocar(fx, "fxdesf:")[0] == "Fixação desfeita."


def test_id_no_callback_do_desfazer_e_ignorado(fx):
    linha = fx.supa.table("posicoes").insert({"usina_id": A, "safra": "2026/27", "criado_por": "u1", "volume": 1,
                                              "instrumento": "fixacao_acucar"}).execute().data[0]
    _tocar(fx, f"fxdesf:{linha['id']}")
    assert len(_linhas(fx)) == 1


def test_outro_chat_nao_desfaz(fx):
    _tocar(fx, f"fxok:{_alvo()}")
    _tocar(fx, "fxdesf:", chat=777)
    assert len(_linhas(fx)) == 1


def test_falha_ao_editar_a_mensagem_nao_perde_o_registro(fx, monkeypatch):
    import telegram_bot

    def falha(*_):
        raise RuntimeError("Telegram respondeu 500")
    monkeypatch.setattr(telegram_bot, "editar_mensagem", falha)
    assert _tocar(fx, f"fxok:{_alvo()}")[0] == "Fixação registrada."
    assert len(_linhas(fx)) == 1
