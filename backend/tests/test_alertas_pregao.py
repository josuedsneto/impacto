"""Job do pregão (alertas-pregao.yml): `tipos` restringe a rodada; duas rodadas no mesmo dia avisam uma vez. Sem rede."""
from datetime import date, datetime, timedelta, timezone

import alertas
import market_cache
from conftest import dias_uteis

AGORA = datetime(2026, 11, 18, 21, 0, tzinfo=timezone.utc)  # quarta-feira, dado do dia 18/11
RID_PRECO = "11111111-1111-1111-1111-111111111111"
RID_VOL = "22222222-2222-2222-2222-222222222222"
TIPOS_PREGAO = ["preco_cruza", "variacao_diaria"]


def _serie(ticker, ini, fim):
    """Dias úteis com fechamentos alternados (volatilidade > 0) e último fechamento em 11,0."""
    dias = list(dias_uteis(date(2026, 9, 1), date(2026, 11, 18)))
    linhas = [{"date": d.isoformat(), "close": 10.0 + (i % 2)} for i, d in enumerate(dias)]
    linhas[-1]["close"] = 11.0
    return linhas


def _regras(supa):
    # preco_cruza acima de 10 (cond. verdadeira) e vol_acima >= 0 (cond. verdadeira): as duas dispararíam sem `tipos`.
    supa.table("alert_rules").insert([
        {"id": RID_PRECO, "user_id": "u1", "tipo": "preco_cruza", "ticker": "SB=F", "canal": "email", "ativo": True,
         "params": {"nivel": 10.0, "direcao": "acima"}, "cooldown_horas": 24, "ultimo_estado": False, "ultimo_disparo": None},
        {"id": RID_VOL, "user_id": "u1", "tipo": "vol_acima", "ticker": "SB=F", "canal": "email", "ativo": True,
         "params": {"pct": 0.0}, "cooldown_horas": 24, "ultimo_estado": False, "ultimo_disparo": None},
    ]).execute()


def _regra(supa, rid):
    return supa.table("alert_rules").select("*").eq("id", rid).execute().data[0]


def test_tipos_nao_avalia_nem_altera_o_estado_de_outros_tipos(supa, monkeypatch):
    monkeypatch.setattr(market_cache, "get_prices", _serie)
    enviados = []
    monkeypatch.setattr(alertas, "_enviar", lambda db, regra, texto, emails: enviados.append(regra["tipo"]))
    _regras(supa)

    resumo = alertas.rodar_avaliacoes(agora=AGORA, tipos=TIPOS_PREGAO)

    assert resumo["avaliadas"] == 1 and resumo["disparadas"] == 1
    assert enviados == ["preco_cruza"]
    assert _regra(supa, RID_VOL)["ultimo_estado"] is False
    assert supa.table("alert_events").select("*").eq("rule_id", RID_VOL).execute().data == []


def test_sem_tipos_as_duas_regras_sao_avaliadas(supa, monkeypatch):
    """Controle do teste acima: sem o filtro, vol_acima também dispara."""
    monkeypatch.setattr(market_cache, "get_prices", _serie)
    enviados = []
    monkeypatch.setattr(alertas, "_enviar", lambda db, regra, texto, emails: enviados.append(regra["tipo"]))
    _regras(supa)

    resumo = alertas.rodar_avaliacoes(agora=AGORA)

    assert resumo["avaliadas"] == 2 and resumo["disparadas"] == 2
    assert sorted(enviados) == ["preco_cruza", "vol_acima"]


def test_duas_rodadas_no_dia_com_condicao_mantida_avisam_uma_vez(supa, monkeypatch):
    monkeypatch.setattr(market_cache, "get_prices", _serie)
    enviados = []
    monkeypatch.setattr(alertas, "_enviar", lambda db, regra, texto, emails: enviados.append(regra["tipo"]))
    _regras(supa)

    primeira = alertas.rodar_avaliacoes(agora=AGORA, tipos=TIPOS_PREGAO)
    segunda = alertas.rodar_avaliacoes(agora=AGORA + timedelta(minutes=30), tipos=TIPOS_PREGAO)

    assert primeira["disparadas"] == 1 and segunda["disparadas"] == 0
    assert enviados == ["preco_cruza"]
    assert len(supa.table("alert_events").select("*").eq("rule_id", RID_PRECO).execute().data) == 1
    assert _regra(supa, RID_PRECO)["ultimo_estado"] is True


def test_cruzamento_no_cooldown_avisa_depois_se_a_condicao_continuar():
    agora = datetime(2026, 11, 18, 14, 11, tzinfo=timezone.utc)
    regra = {"tipo": "preco_cruza", "params": {"nivel": 10.0, "direcao": "acima"}, "cooldown_horas": 24,
             "ultimo_estado": False, "ultimo_disparo": "2026-11-17T18:11:00+00:00"}
    assert alertas.decidir(regra, True, 11.0, agora) == (False, False)
    assert alertas.decidir(regra, True, 11.0, agora + timedelta(hours=4)) == (True, True)
