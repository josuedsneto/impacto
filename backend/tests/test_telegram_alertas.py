"""Alerta do Telegram: contexto da posição, botões e "Silenciar hoje". Supabase, Yahoo e Bot API simulados."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import alertas
import briefing
import market_cache
import telegram_alertas as ta
import telegram_bot
import telegram_comandos as tc
from exposicao import exposicao_aberta
from test_telegram_comandos import TOKEN, _regra, _regras, bot  # noqa: F401 (fixture)

AGORA = datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc)
SAFRA = "2026/27"


def _precos(monkeypatch, linhas):
    for modulo in (market_cache, briefing):
        monkeypatch.setattr(modulo, "get_prices", lambda t, i, f: linhas)


@pytest.fixture
def rodada(bot, monkeypatch):  # noqa: F811
    """Hoje é 08/12/2026, preço 20. Devolve função que roda o job e as mensagens enviadas."""
    monkeypatch.setattr(tc, "_hoje", lambda: date(2026, 12, 8))
    _precos(monkeypatch, [{"date": "2026-12-07", "close": 19.0}, {"date": "2026-12-08", "close": 20.0}])
    monkeypatch.setattr("routers.painel._ultimo_fechamento", lambda t: (20.0, "2026-12-08"))
    monkeypatch.setattr(ta, "_ultimo_fechamento", lambda t: (20.0, "2026-12-08"))
    emails = []
    monkeypatch.setattr(alertas, "enviar_email", lambda destino, assunto, texto, html=None: emails.append((destino, texto)))
    bot.supa.auth = SimpleNamespace(admin=SimpleNamespace(
        get_user_by_id=lambda uid: SimpleNamespace(user=SimpleNamespace(email=f"{uid}@x.com"))))
    bot.emails = emails

    def rodar(agora=AGORA):
        antes = len(bot.chamadas)
        bot.resumo = alertas.rodar_avaliacoes(agora=agora)
        return [c for _, c in bot.chamadas[antes:]]

    bot.rodar = rodar
    return bot


def _armar(supa, ticker="SB=F", **campos):
    return _regra(supa, ticker=ticker, params={"nivel": 18.0, "direcao": "acima"}, ultimo_estado=False, **campos)


def _usina(supa, user, uid, nome, producao=100000, volume=60000):
    supa.table("user_usinas").insert({"user_id": user, "usina_id": uid, "usinas": {"nome": nome}}).execute()
    if producao:
        supa.table("politica_hedge").insert({"usina_id": uid, "safra": SAFRA, "producao_estimada_t": producao}).execute()
    for s, v in ((SAFRA, volume), ("2025/26", 999)):
        supa.table("posicoes").insert({"usina_id": uid, "safra": s, "instrumento": "fixacao_acucar", "volume": v,
                                       "preco_fixado": 18.0, "premio": 0}).execute()


def _eventos(supa):
    return list(supa.db.get("alert_events", {}).values())


def _dados(msg):
    return [b["callback_data"] for linha in msg["reply_markup"]["inline_keyboard"] for b in linha]


def _silenciar_em(supa, dia, user="u1", **campos):
    supa.table("preferencias_usuario").upsert(
        {"user_id": user, "alertas_silenciados_dia": dia, **campos}, on_conflict="user_id").execute()


def _sem_coluna(supa, monkeypatch):
    """Banco sem a migration: gravar em preferencias_usuario falha."""
    original = supa.table

    def table(nome):
        q = original(nome)
        if nome == "preferencias_usuario":
            def quebra(*a, **k):
                raise RuntimeError("column does not exist")
            q.upsert = q.update = quebra
        return q
    monkeypatch.setattr(supa, "table", table)


# ── Contexto ───────────────────────────────────────────────────────────────────

def test_alerta_de_acucar_traz_contexto_e_botoes_so_no_envio(rodada):
    _usina(rodada.supa, "u1", "a", "Minha")
    _usina(rodada.supa, "u1", "b", "Sem produção", producao=None)
    _usina(rodada.supa, "u2", "c", "Alheia")
    _armar(rodada.supa)
    [msg] = rodada.rodar()
    assert msg["chat_id"] == 555
    ev = _eventos(rodada.supa)[0]
    assert msg["text"] == ev["mensagem"] + "\n\nMinha: 60,0% da safra fixado, 40.000 t em aberto."
    assert ev["enviado"] is True and ev["erro"] is None
    assert _dados(msg) == ["verposicao:", "novoalerta:SB=F", "silenciar:"]


def test_alerta_de_dolar_mostra_o_dolar_em_aberto(rodada):
    _usina(rodada.supa, "u1", "a", "Minha")
    _armar(rodada.supa, "USDBRL=X")
    [msg] = rodada.rodar()
    esperado = exposicao_aberta([{"instrumento": "fixacao_acucar", "volume": 60000, "preco_fixado": 18.0}], 100000, 20.0)
    assert msg["text"].endswith(f"\n\nMinha: US$ {alertas._num(esperado['usd_aberto'], 0)} em aberto na safra.")


def test_sem_preco_do_acucar_o_dolar_omite_a_linha_e_o_acucar_nao(rodada, monkeypatch):
    monkeypatch.setattr(ta, "_ultimo_fechamento", lambda t: (_ for _ in ()).throw(RuntimeError("x")))
    _usina(rodada.supa, "u1", "a", "Minha")
    _armar(rodada.supa, "USDBRL=X")
    _armar(rodada.supa)
    msgs = {("US" if "USDBRL" in m["text"] else "SB"): m["text"] for m in rodada.rodar()}
    assert "Minha" not in msgs["US"] and "Minha: 60,0%" in msgs["SB"]


def test_outros_ativos_e_posicao_limite_sem_contexto(rodada):
    uid = "22222222-2222-2222-2222-222222222222"
    _usina(rodada.supa, "u1", uid, "Minha", volume=10)
    rodada.supa.table("politica_hedge").update({"minimo_pct": 40}).eq("usina_id", uid).execute()
    _armar(rodada.supa, "CL=F")
    _regra(rodada.supa, tipo="posicao_limite", ticker="POSICAO", params={"usina_id": uid, "safra": SAFRA}, ultimo_estado=False)
    pos, cl = rodada.rodar()
    assert "Minha" not in pos["text"] + cl["text"]
    assert _dados(pos) == ["verposicao:", "silenciar:"]
    assert _dados(cl) == ["verposicao:", "novoalerta:CL=F", "silenciar:"]


def test_falha_no_contexto_nao_impede_o_envio(rodada, monkeypatch):
    original = rodada.supa.table
    monkeypatch.setattr(rodada.supa, "table", lambda n: (_ for _ in ()).throw(RuntimeError("banco"))
                        if n == "user_usinas" else original(n))
    _armar(rodada.supa)
    [msg] = rodada.rodar()
    assert msg["text"] == _eventos(rodada.supa)[0]["mensagem"] and len(_dados(msg)) == 3
    assert _eventos(rodada.supa)[0]["enviado"] is True


def test_dado_ruim_numa_usina_mantem_as_outras(rodada):
    _usina(rodada.supa, "u1", "a", "Ruim", volume=None)
    _usina(rodada.supa, "u1", "b", "Boa")
    _armar(rodada.supa)
    [msg] = rodada.rodar()
    assert "Ruim" not in msg["text"] and "Boa: 60,0%" in msg["text"]


@pytest.mark.parametrize("falha", [False, True])
def test_uma_leitura_por_usuario_na_rodada(rodada, monkeypatch, falha):
    lidos = []

    def ler(db, uid):
        lidos.append(uid)
        if falha:
            raise RuntimeError("banco")
        return []
    monkeypatch.setattr(ta, "_exposicoes", ler)
    _armar(rodada.supa)
    _armar(rodada.supa, "USDBRL=X")
    _armar(rodada.supa, user="u2")
    assert len(rodada.rodar()) == 3 and sorted(lidos) == ["u1", "u2"]


def test_email_sai_sem_contexto(rodada):
    _usina(rodada.supa, "u1", "a", "Minha")
    _silenciar_em(rodada.supa, "2026-12-08")  # silenciar vale só para o Telegram
    _armar(rodada.supa, canal="email")
    assert rodada.rodar() == []
    assert rodada.emails == [("u1@x.com", _eventos(rodada.supa)[0]["mensagem"])]


# ── Silenciar ──────────────────────────────────────────────────────────────────

def test_silenciado_grava_o_evento_e_nao_envia_por_canal_nenhum(rodada):
    rodada.clicar("silenciar:")
    _armar(rodada.supa)
    _armar(rodada.supa, user="u2")
    [msg] = rodada.rodar()
    assert msg["chat_id"] == 777 and rodada.emails == []
    ev = next(e for e in _eventos(rodada.supa) if e["user_id"] == "u1")
    assert (ev["enviado"], ev["erro"], ev["dia"]) == (False, "Silenciado pelo usuário", "2026-12-08")
    regra = next(r for r in _regras(rodada.supa) if r["user_id"] == "u1")
    assert regra["ultimo_estado"] is True and regra["ultimo_disparo"] == AGORA.isoformat()
    assert rodada.rodar() == [] and len(_eventos(rodada.supa)) == 2


def test_silenciado_e_desvinculado_nao_cai_no_email(rodada):
    rodada.clicar("silenciar:")
    rodada.supa.table("telegram_vinculos").delete().eq("user_id", "u1").execute()
    _armar(rodada.supa)
    assert rodada.rodar() == [] and rodada.emails == []


def test_evento_silenciado_entra_no_briefing_do_dia_seguinte(rodada, monkeypatch):
    rodada.supa.table("preferencias_usuario").upsert({"user_id": "u1", "briefing_telegram": True}, on_conflict="user_id").execute()
    _silenciar_em(rodada.supa, "2026-12-08")
    _armar(rodada.supa)
    rodada.rodar()
    _silenciar_em(rodada.supa, "2026-12-09")  # o briefing não é silenciado
    monkeypatch.setattr(briefing, "conteudo_comum", lambda hoje: {"acucar": None, "dolar": None, "focus": {}, "manchetes": None})
    assert briefing.enviar_briefings(agora=AGORA + timedelta(hours=18), pausa=0)["enviados"] == 1
    assert _eventos(rodada.supa)[0]["mensagem"] in rodada.chamadas[-1][1]["text"]


def test_no_dia_seguinte_volta_sozinho(rodada, monkeypatch):
    rodada.clicar("silenciar:")
    monkeypatch.setattr(tc, "_hoje", lambda: date(2026, 12, 9))
    _armar(rodada.supa)
    assert len(rodada.rodar(AGORA + timedelta(days=1))) == 1


def test_o_dia_e_o_de_brasilia(bot, monkeypatch):  # noqa: F811
    class Relogio(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 9, 2, 30, tzinfo=timezone.utc).astimezone(tz)  # 23h30 do dia 8 em Brasília
    monkeypatch.setattr(tc, "datetime", Relogio)
    bot.clicar("silenciar:")
    [p] = bot.supa.db["preferencias_usuario"].values()
    assert p["alertas_silenciados_dia"] == "2026-12-08" and ta.silenciado(bot.supa, "u1")


def test_confirma_cria_a_linha_e_reativa_na_hora(rodada):
    (m1, conf), (_, aviso) = rodada.clicar("silenciar:")
    assert m1 == "sendMessage" and "histórico do site" in conf["text"] and "briefing do dia seguinte" in conf["text"]
    assert _dados(conf) == ["reativaravisos:"] and "silenciados" in aviso["text"]
    [p] = rodada.supa.db["preferencias_usuario"].values()
    assert set(p) - {"id", "created_at"} == {"user_id", "alertas_silenciados_dia"}
    (m2, edit), _ = rodada.clicar("reativaravisos:")
    assert m2 == "editMessageText" and edit["text"] == "Avisos reativados." and edit["reply_markup"] == {"inline_keyboard": []}
    _armar(rodada.supa)
    assert len(rodada.rodar()) == 1


def test_silenciar_preserva_preferencias_e_nao_mexe_nas_de_outro(rodada):
    for u in ("u1", "u2"):
        rodada.supa.table("preferencias_usuario").upsert(
            {"user_id": u, "briefing_email": True, "briefing_telegram": False}, on_conflict="user_id").execute()
    _silenciar_em(rodada.supa, "2026-12-08", "u2")
    rodada.clicar("silenciar:")
    rodada.clicar("reativaravisos:u2")
    prefs = {p["user_id"]: p for p in rodada.supa.db["preferencias_usuario"].values()}
    assert all(p["briefing_email"] is True and p["briefing_telegram"] is False for p in prefs.values())
    assert prefs["u1"]["alertas_silenciados_dia"] is None and prefs["u2"]["alertas_silenciados_dia"] == "2026-12-08"


def test_sem_a_migration_o_alerta_sai_e_o_botao_avisa(rodada, monkeypatch):
    rodada.supa.table("preferencias_usuario").upsert({"user_id": "u1", "briefing_email": True}, on_conflict="user_id").execute()
    _sem_coluna(rodada.supa, monkeypatch)
    for dados in ("silenciar:", "reativaravisos:"):
        [(metodo, corpo)] = rodada.clicar(dados)
        assert metodo == "answerCallbackQuery" and corpo["text"].startswith("Não foi possível")
    _armar(rodada.supa)
    assert len(rodada.rodar()) == 1


def test_falha_ao_ler_preferencias_nao_segura_o_alerta(rodada, monkeypatch):
    original = rodada.supa.table
    monkeypatch.setattr(rodada.supa, "table", lambda n: (_ for _ in ()).throw(RuntimeError("banco"))
                        if n == "preferencias_usuario" else original(n))
    _armar(rodada.supa)
    assert len(rodada.rodar()) == 1


def test_falha_na_confirmacao_nao_vaza_token_e_mantem_silenciado(rodada, monkeypatch, caplog):
    def falha(*a, **k):
        raise RuntimeError(f"https://api.telegram.org/bot{TOKEN}/sendMessage")
    monkeypatch.setattr(telegram_bot, "enviar_mensagem", falha)
    [(_, aviso)] = rodada.clicar("silenciar:")
    assert "silenciados" in aviso["text"] and ta.silenciado(rodada.supa, "u1")
    assert TOKEN not in caplog.text


# ── Ver posição e novo alerta ──────────────────────────────────────────────────

def test_ver_posicao_envia_o_mesmo_que_o_comando(rodada):
    _usina(rodada.supa, "u1", "a", "Minha")
    _usina(rodada.supa, "u2", "b", "Alheia")
    (_, msg), _ = rodada.clicar("verposicao:")
    assert msg["text"] == rodada.dizer("/posicao") and "Minha" in msg["text"] and "Alheia" not in msg["text"]


def test_novo_alerta_mostra_preco_niveis_e_exemplo_que_funciona(rodada):
    (_, msg), _ = rodada.clicar("novoalerta:SB=F")
    assert "Açúcar: 20,00 em 08/12/2026" in msg["text"]
    textos = [b["text"] for linha in msg["reply_markup"]["inline_keyboard"] for b in linha]
    assert textos == ["+2% (20,40)", "+5% (21,00)", "-2% (19,60)", "-5% (19,00)"]
    assert rodada.dizer(msg["text"].split("Ex.: ")[1]) == "Alerta criado: Açúcar acima de 20,40."


@pytest.mark.parametrize("spot", [5.8125, 130000.0, 0.02])
@pytest.mark.parametrize("ticker", ["^BVSP", "SB=F", "BTC-USD", "A" * 13 + "-USD=X.", "WTI"])
def test_botoes_criam_a_regra_certa(rodada, monkeypatch, ticker, spot):
    _precos(monkeypatch, [{"date": "2026-12-07", "close": spot}, {"date": "2026-12-08", "close": spot}])
    monkeypatch.setattr("routers.alertas._confirmar_preco", lambda t: None)
    (_, msg), _ = rodada.clicar(f"novoalerta:{ticker}")
    dados = _dados(msg)
    assert len(dados) == 4 and all(len(d.encode()) <= 64 for d in dados)
    for d, pct, direcao in zip(dados, (2, 5, -2, -5), ("acima", "acima", "abaixo", "abaixo")):
        antes = {r["id"] for r in _regras(rodada.supa)}
        (metodo, edit), (_, aviso) = rodada.clicar(d)
        [r] = [r for r in _regras(rodada.supa) if r["id"] not in antes]
        assert (r["user_id"], r["tipo"], r["ticker"], r["canal"]) == ("u1", "preco_cruza", ticker, "telegram")
        assert r["params"]["direcao"] == direcao and r["params"]["nivel"] == pytest.approx(spot * (1 + pct / 100), abs=1e-4)
        assert r["ultimo_estado"] is False
        assert metodo == "editMessageText" and edit["reply_markup"] == {"inline_keyboard": []}
        assert edit["text"] == aviso["text"] == f"Alerta criado: {tc._descrever(r)}."


@pytest.mark.parametrize("linhas", [[], [{"date": "2026-12-07", "close": 0.00001}, {"date": "2026-12-08", "close": 0.00001}]])
def test_novo_alerta_sem_preco(rodada, monkeypatch, linhas):
    _precos(monkeypatch, linhas)
    (_, msg), _ = rodada.clicar("novoalerta:SB=F")
    assert msg["text"].startswith("Não encontrei o preço de Açúcar") and "reply_markup" not in msg


@pytest.mark.parametrize("dados", [
    "novoalerta:", "novoalerta:sb=f", "novoalerta:SB=F\n", "novoalerta:POSICAO", "novoalerta:" + "A" * 21, "novoalerta:A/B",
    "criaralerta:", "criaralerta:SB=F", "criaralerta:SB=F:acima", "criaralerta:SB=F:lado:20.0000",
    "criaralerta:SB=F:acima:nan", "criaralerta:SB=F:acima:inf", "criaralerta:SB=F:acima:-1.0000",
    "criaralerta:SB=F:acima:1e9", "criaralerta:SB=F:acima:20.0000\n", "criaralerta:SB=F:acima:20.0000:x",
    "criaralerta:S B:acima:20.0000", "criaralerta:SB=F:acima:²0.0000",
])
def test_dado_adulterado_e_recusado(rodada, dados):
    [(_, corpo)] = rodada.clicar(dados)
    assert corpo["text"] == "Botão inválido." and not _regras(rodada.supa)


def test_nivel_zero_e_recusado(rodada):
    rodada.clicar("criaralerta:SB=F:acima:0.0000")
    assert not _regras(rodada.supa)


def test_limite_de_regras_em_portugues(rodada):
    for _ in range(20):
        _regra(rodada.supa)
    (metodo, edit), (_, aviso) = rodada.clicar("criaralerta:SB=F:acima:20.4000")
    assert metodo == "editMessageText" and edit["text"].startswith("Limite de 20 alertas") and aviso["text"] == edit["text"]
    assert edit["reply_markup"] == {"inline_keyboard": []} and len(_regras(rodada.supa)) == 20


def test_codigo_sem_preco_no_yahoo_e_recusado(rodada, monkeypatch):
    monkeypatch.setattr(market_cache, "get_prices", lambda t, i, f: [])
    (_, edit), _ = rodada.clicar("criaralerta:POSICAO:acima:20.4000")
    assert edit["text"].startswith("Não foi possível confirmar o preço") and not _regras(rodada.supa)


@pytest.mark.parametrize("dados", ["verposicao:", "novoalerta:SB=F", "criaralerta:SB=F:acima:20.4000", "silenciar:", "reativaravisos:"])
def test_chat_sem_vinculo_nao_usa_botao(rodada, dados):
    [(_, corpo)] = rodada.clicar(dados, chat=999)
    assert corpo["text"] == tc.MSG_VINCULE
    assert not _regras(rodada.supa) and not rodada.supa.db.get("preferencias_usuario")
