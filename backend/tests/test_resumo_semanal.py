"""Resumo semanal no Telegram: job e /semana. Supabase, Yahoo e Bot API simulados. Sem rede."""
import re
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

import market_cache
import resumo_semanal as rs
import telegram_bot
import telegram_comandos as tc

TOKEN = "123:TOKEN-SECRETO"
ROTA = "/api/jobs/resumo-semanal"
S = {"X-Job-Secret": "segredo"}
SEXTA = date(2026, 12, 11)
SAFRA = "2026/27"
DIAS = [date(2026, 12, d) for d in (3, 4, 7, 8, 9, 10, 11)]  # 04/12 é a sexta anterior
PRECOS = {
    "SB=F": [30, 20, 19, 18, 18.5, 17.5, 18],           # 20 → 18: -10%
    "USDBRL=X": [9, 5, 5.1, 4.9, 5.2, 5.3, 5.25],       # 5 → 5,25: +5%
    "CL=F": [60, 64, 65, 66, 67, 64.5, 65],
}
US1, US2 = "22222222-2222-2222-2222-222222222222", "33333333-3333-3333-3333-333333333333"
K = 22.0462 * 1.04


@pytest.fixture
def amb(api, supa, monkeypatch):
    """u1 (chat 555) e u2 (chat 777) optaram. `precos` e `hoje` podem ser trocados no teste."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "webhook-secreto")
    monkeypatch.setenv("JOBS_SECRET", "segredo")
    monkeypatch.setattr(rs.time, "sleep", lambda _: None)
    tc._updates.clear()
    tc._usos.clear()
    a = SimpleNamespace(api=api, supa=supa, hoje=SEXTA, precos={t: list(zip(DIAS, v)) for t, v in PRECOS.items()},
                        chamadas=[], falha={})

    def or_(self, filtro):
        termos = [t.split(".", 2) for t in filtro.split(",")]
        # Como no Postgres: null não satisfaz neq
        self.filtros.append(lambda r: any(
            r.get(c) is None if op == "is" else r.get(c) is not None and r[c] != v for c, op, v in termos))
        return self

    monkeypatch.setattr(type(supa.table("x")), "or_", or_, raising=False)
    monkeypatch.setattr(tc, "_hoje", lambda: a.hoje)

    def precos(ticker, ini, fim):
        if a.precos[ticker] is None:
            raise RuntimeError("banco fora")
        return [{"date": d.isoformat(), "close": c} for d, c in a.precos[ticker] if ini <= d <= fim]

    monkeypatch.setattr(market_cache, "get_prices", precos)

    def post(url, json=None, **_):
        falha = a.falha.get(json["chat_id"])
        if isinstance(falha, Exception):
            raise falha
        if falha:
            return SimpleNamespace(status_code=falha)
        a.chamadas.append((json["chat_id"], json["text"]))
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(telegram_bot.requests, "post", post)
    for uid, chat in (("u1", 555), ("u2", 777)):
        supa.table("telegram_vinculos").insert({"user_id": uid, "chat_id": chat}).execute()
        supa.table("preferencias_usuario").insert({"user_id": uid, "briefing_telegram": True}).execute()

    def job():
        r = api.post(ROTA, headers=S)
        assert r.status_code == 200, r.text
        return r.json()

    def dizer(texto, chat=555):
        antes = len(a.chamadas)
        corpo = {"message": {"text": texto, "chat": {"id": chat, "type": "private"}}}
        r = api.post("/api/telegram/webhook", json=corpo, headers={"X-Telegram-Bot-Api-Secret-Token": "webhook-secreto"})
        assert r.status_code == 200
        (msg,) = a.chamadas[antes:]
        return msg[1]

    a.job, a.dizer = job, dizer
    return a


def _usina(supa, user="u1", uid=US1, nome="Usina Minha", politica=(40, 70, 1000), posicoes=()):
    supa.table("user_usinas").insert({"user_id": user, "usina_id": uid, "usinas": {"id": uid, "nome": nome}}).execute()
    if politica:
        mn, mx, prod = politica
        supa.table("politica_hedge").insert({"usina_id": uid, "safra": SAFRA, "minimo_pct": mn, "maximo_pct": mx,
                                             "producao_estimada_t": prod}).execute()
    for p in posicoes:
        supa.table("posicoes").insert({"usina_id": uid, "safra": SAFRA, "premio": 0, **p}).execute()


FIXACAO = {"instrumento": "fixacao_acucar", "volume": 300, "preco_fixado": 19}
NDF = {"instrumento": "ndf_dolar", "volume": 100000, "preco_fixado": 5.1}


def _prefs(supa, uid="u1"):
    return next(p for p in supa.db["preferencias_usuario"].values() if p["user_id"] == uid)


# ── Conteúdo ───────────────────────────────────────────────────────────────────

def test_resumo_completo_bate_com_as_contas(amb):
    _usina(amb.supa, posicoes=[FIXACAO, NDF])
    for user, dia in (("u1", "2026-12-07"), ("u1", "2026-12-11"), ("u1", "2026-12-06"), ("u2", "2026-12-08")):
        amb.supa.table("alert_events").insert({"user_id": user, "dia": dia, "mensagem": "x"}).execute()
    # Agora: (19-18)·K·5,25·300 + (5,10-5,25)·100000 = 36.112 - 15.000 = 21.112 (K = 22,928048)
    # Antes: (19-20)·K·5·300 + (5,10-5)·100000 = -34.392 + 10.000 = -24.392
    assert amb.dizer("/semana").split("\n") == [
        "Resumo da semana, 07/12 a 11/12/2026",
        "",
        "Açúcar: 18,00 ¢/lb em 11/12/2026, -10,00% na semana (mín. 17,50, máx. 19,00)",
        "Dólar: R$ 5,25 em 11/12/2026, +5,00% na semana (mín. 4,90, máx. 5,30)",
        "Petróleo WTI: US$ 65,00 em 11/12/2026, +1,56% na semana (mín. 64,50, máx. 67,00)",
        "",
        "Posição da safra 2026/27",
        "",
        "Usina Minha: 30,0% fixado, abaixo da política (40,0% a 70,0%)",
        "Falta fixar: 100 t até o mínimo da política e 700 t até a produção estimada",
        "Resultado a mercado das posições: +R$ 21.112",
        "Efeito dos preços na semana: +R$ 45.504 (as posições atuais aos preços de agora contra os de antes da semana)",
        "",
        "2 alertas seus dispararam na semana.",
    ]


def test_alta_do_acucar_piora_a_posicao_vendida(amb):
    amb.precos["SB=F"] = list(zip(DIAS, [1, 18, 18, 19, 20, 20, 20]))
    amb.precos["USDBRL=X"] = [(d, 5) for d in DIAS]
    _usina(amb.supa, posicoes=[FIXACAO])
    texto = amb.dizer("/semana")
    assert "+11,11% na semana (mín. 18,00, máx. 20,00)" in texto
    assert round(K * 5 * 300) == 34392  # 1 ¢/lb; de +1 para -1 dá -2
    assert "posições: -R$ 34.392\n" in texto and "na semana: -R$ 68.784 (" in texto


def test_opcao_usa_o_valor_intrinseco_nos_dois_precos(amb):
    put = {"instrumento": "opcao_acucar", "tipo_opcao": "put", "volume": 100, "preco_fixado": 19, "premio": 0.5}
    call = {"instrumento": "opcao_acucar", "tipo_opcao": "call", "volume": 400, "preco_fixado": 99}
    _usina(amb.supa, posicoes=[put, call])
    texto = amb.dizer("/semana")
    agora, antes = (1 - 0.5) * K * 5.25 * 100, -0.5 * K * 5 * 100
    assert f"+R$ {rs.alertas._num(round(agora), 0)} (opções pelo valor intrínseco)" in texto
    assert f"semana: +R$ {rs.alertas._num(round(agora - antes), 0)} (" in texto
    assert "10,0% fixado" in texto and "900 t até a produção" in texto  # call não conta


@pytest.mark.parametrize("volume,trechos", [
    (550.5, ["55,0% fixado, dentro", "Falta fixar: 449,5 t até a produção"]),
    (1200, ["120,0% fixado, acima", "Falta fixar: 0 t até a produção"]),
])
def test_dentro_e_acima_nao_falam_do_minimo(amb, volume, trechos):
    _usina(amb.supa, posicoes=[{**FIXACAO, "volume": volume}])
    texto = amb.dizer("/semana")
    assert all(t in texto for t in trechos) and "até o mínimo" not in texto


@pytest.mark.parametrize("ticker", ["SB=F", "USDBRL=X"])
def test_sem_preco_mantem_o_percentual_fixado(amb, ticker):
    amb.precos[ticker] = None
    _usina(amb.supa, posicoes=[FIXACAO])
    texto = amb.dizer("/semana")
    assert f"{tc.NOMES[ticker]}: indisponível no momento" in texto
    assert "30,0% fixado" in texto and "700 t até a produção" in texto
    assert "posições: indisponível no momento" in texto and "Efeito" not in texto


def test_sem_usina_ou_posicao_omite_o_que_nao_se_aplica(amb):
    texto = amb.dizer("/semana")
    assert "safra" not in texto and "Nenhum alerta seu disparou" in texto
    _usina(amb.supa)
    texto = amb.dizer("/semana")
    assert "0,0% fixado, abaixo" in texto and "Resultado" not in texto and "Efeito" not in texto
    _usina(amb.supa, user="u2", uid=US2, nome="Outra", politica=None, posicoes=[FIXACAO])
    texto = amb.dizer("/semana", chat=777)
    assert "Outra: sem política" in texto and "Falta" not in texto and "Resultado a mercado" in texto


def test_cada_um_so_ve_as_proprias_usinas(amb):
    _usina(amb.supa, posicoes=[FIXACAO])
    _usina(amb.supa, user="u2", uid=US2, nome="Usina Alheia", posicoes=[FIXACAO])
    amb.job()
    textos = dict(amb.chamadas)
    assert "Minha" in textos[555] and "Alheia" not in textos[555]
    assert "Alheia" in textos[777] and "Minha" not in textos[777]
    amb.supa.table("user_usinas").delete().eq("user_id", "u1").execute()
    assert "Minha" not in amb.dizer("/semana")


def test_falha_numa_usina_nao_derruba_as_outras(amb, monkeypatch):
    _usina(amb.supa, posicoes=[FIXACAO])
    _usina(amb.supa, uid=US2, nome="Quebrada")
    original = rs._carregar_safra
    monkeypatch.setattr(rs, "_carregar_safra", lambda db, u, s: original(db, u, s) if u == US1 else 1 / 0)
    texto = amb.dizer("/semana")
    assert "30,0% fixado" in texto and "Quebrada: indisponível no momento" in texto


# ── Datas ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("hoje", [date(2026, 12, 12), date(2026, 12, 13)])
def test_fim_de_semana_mostra_a_semana_que_terminou(amb, hoje):
    sexta = amb.dizer("/semana")
    amb.hoje = hoje
    for t in amb.precos:
        amb.precos[t] += [(date(2026, 12, 13), 99)]  # barra de domingo não conta
    assert amb.dizer("/semana") == sexta


def test_barra_de_domingo_nao_vira_a_base(amb):
    amb.precos["SB=F"].insert(2, (date(2026, 12, 6), 99))
    assert "Açúcar: 18,00 ¢/lb em 11/12/2026, -10,00%" in amb.dizer("/semana")


def test_meio_da_semana(amb):
    amb.hoje = date(2026, 12, 8)
    texto = amb.dizer("/semana")
    assert "07/12 a 08/12/2026" in texto and "18,00 ¢/lb em 08/12/2026, -10,00% na semana (mín. 18,00, máx. 19,00)" in texto


def test_segunda_antes_do_primeiro_fechamento(amb):
    amb.hoje = date(2026, 12, 14)
    _usina(amb.supa, posicoes=[FIXACAO])
    texto = amb.dizer("/semana")
    assert "Açúcar: 18,00 ¢/lb em 11/12/2026 (sem fechamento nesta semana)" in texto
    assert "Resultado a mercado das posições: +R$ 36.112" in texto and "ainda sem fechamento" in texto


def test_feriado_na_sexta_envia_com_o_ultimo_pregao(amb):
    amb.hoje = date(2026, 12, 25)
    amb.precos = {t: [(date(2026, 12, 18), 20), (date(2026, 12, 24), 22)] for t in PRECOS}
    assert amb.job()["enviados"] == 2
    assert "22,00 ¢/lb em 24/12/2026, +10,00%" in amb.chamadas[0][1]


def test_dia_e_o_de_brasilia(amb, monkeypatch):
    """Segunda 01h UTC ainda é domingo em Brasília."""
    monkeypatch.undo()

    class Relogio(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 14, 1, 0, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(tc, "datetime", Relogio)
    assert rs._semana(tc._hoje()) == (date(2026, 12, 7), date(2026, 12, 11))


# ── Comando ────────────────────────────────────────────────────────────────────

def test_semana_sem_opt_in_nao_marca_envio_e_tem_limite(amb):
    _prefs(amb.supa)["briefing_telegram"] = False
    for _ in range(tc.LIMITE_BRIEFING[0]):
        assert amb.dizer("/semana").startswith("Resumo da semana")
    assert amb.dizer("/semana") == rs.MSG_LIMITE
    assert amb.dizer("/semana", chat=777).startswith("Resumo da semana")
    assert rs.COLUNA not in _prefs(amb.supa)
    assert "/semana" in amb.dizer("/ajuda")


def test_semana_sem_vinculo(amb):
    assert amb.dizer("/semana", chat=999) == tc.MSG_VINCULE


# ── Job ────────────────────────────────────────────────────────────────────────

def test_job_exige_segredo(amb, monkeypatch):
    assert amb.api.post(ROTA).status_code == 401
    assert amb.api.post(ROTA, headers={"X-Job-Secret": "errado"}).status_code == 401
    monkeypatch.delenv("JOBS_SECRET")
    assert amb.api.post(ROTA, headers=S).status_code == 503
    assert amb.chamadas == []


def test_job_duas_vezes_envia_uma_e_responde_so_contagens(amb):
    assert amb.job() == {"destinatarios": 2, "enviados": 2, "sem_telegram": 0, "erros": 0}
    assert amb.job() == {"destinatarios": 0, "enviados": 0, "sem_telegram": 0, "erros": 0}
    assert [c for c, _ in amb.chamadas] == [555, 777]
    amb.hoje = date(2026, 12, 18)  # na semana seguinte envia de novo
    assert amb.job()["enviados"] == 2


def test_job_so_para_quem_optou_e_vinculou(amb):
    _prefs(amb.supa, "u1")["briefing_telegram"] = False
    amb.supa.table("telegram_vinculos").delete().eq("user_id", "u2").execute()
    assert amb.job() == {"destinatarios": 1, "enviados": 0, "sem_telegram": 1, "erros": 0}
    assert amb.chamadas == [] and rs.COLUNA not in _prefs(amb.supa, "u2")


@pytest.mark.parametrize("anterior", [None, "2026-12-04"])
def test_rodadas_simultaneas_enviam_uma_vez(amb, monkeypatch, anterior):
    """A segunda rodada inteira acontece depois de a primeira ler quem falta e antes de ela reservar."""
    for u in ("u1", "u2"):
        _prefs(amb.supa, u)[rs.COLUNA] = anterior
    original, outra = rs.montar, []

    def montar(*args):
        if not outra:
            outra.append(None)
            outra[0] = rs.enviar_resumos()
        return original(*args)

    monkeypatch.setattr(rs, "montar", montar)
    assert rs.enviar_resumos()["enviados"] == 0
    assert outra[0]["enviados"] == 2 and sorted(c for c, _ in amb.chamadas) == [555, 777]


def test_dia_e_reservado_antes_do_envio(amb, monkeypatch):
    visto = []
    monkeypatch.setattr(telegram_bot, "enviar_mensagem",
                        lambda chat, t: visto.append(_prefs(amb.supa, "u1" if chat == 555 else "u2")[rs.COLUNA]))
    amb.job()
    assert visto == ["2026-12-11"] * 2


@pytest.mark.parametrize("falha", [500, requests.ConnectionError(f"https://api.telegram.org/bot{TOKEN}/sendMessage")])
@pytest.mark.parametrize("anterior", [None, "2026-12-04"])
def test_falha_de_envio_permite_nova_tentativa_e_nao_afeta_os_outros(amb, caplog, falha, anterior):
    caplog.set_level("DEBUG")
    _prefs(amb.supa)[rs.COLUNA] = anterior
    amb.falha[555] = falha
    assert amb.job() == {"destinatarios": 2, "enviados": 1, "sem_telegram": 0, "erros": 1}
    assert [c for c, _ in amb.chamadas] == [777] and _prefs(amb.supa)[rs.COLUNA] == anterior
    amb.falha.clear()
    assert amb.job()["enviados"] == 1
    assert [c for c, _ in amb.chamadas] == [777, 555]
    assert TOKEN not in caplog.text


def test_sem_a_migration_nao_envia_e_conta_erro(amb, monkeypatch):
    Query = type(amb.supa.table("x"))
    original = Query.update

    def update(self, valores):
        if rs.COLUNA in valores:
            raise RuntimeError("column does not exist")
        return original(self, valores)

    monkeypatch.setattr(Query, "update", update)
    for _ in range(2):
        assert amb.job() == {"destinatarios": 2, "enviados": 0, "sem_telegram": 0, "erros": 2}
    assert amb.chamadas == []


# ── Agendamento ────────────────────────────────────────────────────────────────

YML = (Path(__file__).resolve().parents[2] / ".github/workflows/alertas.yml").read_text(encoding="utf-8")


@pytest.mark.parametrize("evento,schedule,entrada,job", [
    ("schedule", "7 22 * * 1-5", None, "alertas"),
    ("schedule", "7 11 * * 1-5", None, "briefing"),
    ("schedule", "37 22 * * 5", None, "resumo-semanal"),
    ("workflow_dispatch", None, "alertas", "alertas"),
    ("workflow_dispatch", None, "briefing", "briefing"),
    ("workflow_dispatch", None, "resumo-semanal", "resumo-semanal"),
])
def test_yaml_escolhe_o_job(api, evento, schedule, entrada, job):
    expr = re.search(r"JOB: \$\{\{ (.+?) \}\}", YML).group(1)
    for de, para in (("&&", "and"), ("||", "or"), ("github.event_name", repr(evento)),
                     ("github.event.schedule", repr(schedule)), ("inputs.job", repr(entrada))):
        expr = expr.replace(de, para)
    assert eval(expr) == job  # em and/or a precedência do Python é a mesma do Actions
    if schedule:
        assert f'- cron: "{schedule}"' in YML
    else:
        assert entrada in re.search(r"options: \[(.+?)\]", YML).group(1).split(", ")
    assert any(r.path == f"/api/jobs/{job}" for r in api.app.routes)
