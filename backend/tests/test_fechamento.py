"""Fechamento do dia no Telegram. Supabase, Yahoo e Bot API simulados. Sem rede."""
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

import fechamento as fe
import market_cache
import telegram_bot
import telegram_comandos as tc

TOKEN = "123:TOKEN-SECRETO"
S = {"X-Job-Secret": "segredo"}
QUARTA = date(2026, 12, 9)
DIAS = [date(2026, 12, d) for d in (7, 8, 9)]
PRECOS = {"SB=F": [20, 19, 18], "USDBRL=X": [5, 5, 5.25]}
US1 = "22222222-2222-2222-2222-222222222222"
FIXACAO = {"instrumento": "fixacao_acucar", "volume": 300, "preco_fixado": 19}


@pytest.fixture
def amb(api, supa, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("JOBS_SECRET", "segredo")
    monkeypatch.setattr(fe.time, "sleep", lambda _: None)
    a = SimpleNamespace(supa=supa, hoje=QUARTA, precos={t: list(zip(DIAS, v)) for t, v in PRECOS.items()},
                        chamadas=[], falha={})

    def or_(self, filtro):
        termos = [t.split(".", 2) for t in filtro.split(",")]
        self.filtros.append(lambda r: any(
            r.get(c) is None if op == "is" else r.get(c) is not None and r[c] != v for c, op, v in termos))
        return self

    monkeypatch.setattr(type(supa.table("x")), "or_", or_, raising=False)
    monkeypatch.setattr(tc, "_hoje", lambda: a.hoje)
    monkeypatch.setattr(market_cache, "get_prices", lambda t, ini, fim: [
        {"date": d.isoformat(), "close": c} for d, c in a.precos[t] if ini <= d <= fim])

    def post(url, json=None, **_):
        falha = a.falha.get(json["chat_id"])
        if falha:
            raise falha
        a.chamadas.append((json["chat_id"], json["text"]))
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(telegram_bot.requests, "post", post)
    supa.table("telegram_vinculos").insert({"user_id": "u1", "chat_id": 555}).execute()
    supa.table("preferencias_usuario").insert({"user_id": "u1", "briefing_telegram": True}).execute()

    def job():
        r = api.post("/api/jobs/fechamento", headers=S)
        assert r.status_code == 200, r.text
        return r.json()

    a.job = job
    return a


def _prefs(supa):
    return next(iter(supa.db["preferencias_usuario"].values()))


MERCADO = [
    "Fechamento de 09/12/2026",
    "",
    "Açúcar: 18,00 ¢/lb, -5,26% no dia",
    "Dólar: R$ 5,25, +5,00% no dia",
    "Açúcar em reais: R$ 2.167/t",  # 22,0462 × 1,04 × 18 × 5,25
]


def test_envia_uma_vez_com_a_posicao(amb):
    amb.supa.table("user_usinas").insert({"user_id": "u1", "usina_id": US1,
                                          "usinas": {"id": US1, "nome": "Usina Minha"}}).execute()
    amb.supa.table("posicoes").insert({"usina_id": US1, "safra": "2026/27", "premio": 0, **FIXACAO}).execute()
    assert amb.job() == {"destinatarios": 1, "enviados": 1, "sem_telegram": 0, "erros": 0}
    assert amb.job() == {"destinatarios": 0, "enviados": 0, "sem_telegram": 0, "erros": 0}
    # Agora (19-18)·K·5,25·300 = 36.112; ontem (19-19)·K·5·300 = 0
    assert amb.chamadas == [(555, "\n".join([
        *MERCADO, "", "Posição da safra 2026/27", "Usina Minha: +R$ 36.112 a mercado, +R$ 36.112 no dia"]))]
    assert _prefs(amb.supa)[fe.COLUNA] == "2026-12-09"


def test_sem_posicao_so_mercado(amb):
    amb.supa.table("user_usinas").insert({"user_id": "u1", "usina_id": US1,
                                          "usinas": {"id": US1, "nome": "Usina Minha"}}).execute()
    amb.job()
    assert amb.chamadas == [(555, "\n".join(MERCADO))]


def test_sem_fechamento_hoje_mostra_a_data(amb):
    amb.hoje = date(2026, 12, 10)
    amb.job()
    assert "Açúcar: 18,00 ¢/lb, -5,26% em 09/12/2026 (sem fechamento hoje)" in amb.chamadas[0][1]


@pytest.mark.parametrize("hoje", [date(2026, 12, 25), date(2026, 12, 12), date(2026, 12, 13)])
def test_feriado_e_fim_de_semana_nao_enviam(amb, hoje):
    amb.hoje = hoje
    assert amb.job()["sem_pregao"] is True
    assert amb.chamadas == [] and fe.COLUNA not in _prefs(amb.supa)


def test_grupo_nao_recebe(amb):
    amb.supa.table("telegram_grupos").insert({"chat_id": -100, "usina_id": US1, "vinculado_por": "u1"}).execute()
    amb.job()
    assert [c for c, _ in amb.chamadas] == [555]


def test_falha_do_telegram_libera_a_reserva_sem_vazar_token(amb, caplog):
    caplog.set_level("DEBUG")
    amb.falha[555] = requests.ConnectionError(f"https://api.telegram.org/bot{TOKEN}/sendMessage")
    assert amb.job()["erros"] == 1
    assert _prefs(amb.supa)[fe.COLUNA] is None and TOKEN not in caplog.text
    amb.falha.clear()
    assert amb.job()["enviados"] == 1


def test_migration_agenda_no_pg_cron():
    sql = (Path(__file__).resolve().parents[2] / "supabase/migrations/20261211000003_fechamento_dia.sql").read_text(
        encoding="utf-8")
    assert "fechamento_ultimo_envio date" in sql and "cron.unschedule('impacto-fechamento')" in sql
    assert "cron.schedule('impacto-fechamento', '32 21 * * 1-5', $$select agendador.disparar('fechamento')$$)" in sql
