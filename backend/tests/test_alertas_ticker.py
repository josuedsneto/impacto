"""Tickers de alerta: ^ e - aceitos; código fora da lista conhecida é conferido no Yahoo antes de salvar."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

import alertas
import market_cache
from conftest import dias_uteis
from routers import alertas as rotas_alertas

HOJE = datetime.now(alertas.BRT).date()
NEUTRA = "Não foi possível confirmar o preço de SBH27.NYB no Yahoo Finance. Confira o código ou tente de novo em alguns minutos."


@pytest.fixture(autouse=True)
def _sem_feriado(monkeypatch):
    monkeypatch.setattr(alertas, "FERIADOS_ICE", frozenset())


@pytest.fixture
def cliente(api, supa, yahoo):
    rotas_alertas.limiter.enabled = False
    supa.auth = SimpleNamespace(admin=SimpleNamespace(
        get_user_by_id=lambda uid: SimpleNamespace(user=SimpleNamespace(email=f"{uid}@x.com"))
    ))
    return api


def _regra(api, ticker, nivel=20.0):
    return api.post("/api/alertas", json={
        "tipo": "preco_cruza", "ticker": ticker,
        "params": {"nivel": nivel, "direcao": "acima"}, "cooldown_horas": 24,
    })


def _yahoo_ate(monkeypatch, ultimo):
    """Yahoo que só tem pregões até `ultimo` (dado velho)."""
    def busca(ticker, start, end):
        dias = list(dias_uteis(start, min(end, ultimo)))
        return pd.DataFrame({"ticker": ticker, "date": dias, "open": [20.0] * len(dias), "high": [20.0] * len(dias),
                             "low": [20.0] * len(dias), "close": [20.0] * len(dias), "volume": [0] * len(dias)})
    monkeypatch.setattr(market_cache, "_fetch_from_yfinance", busca)


def test_ticker_com_circunflexo_e_hifen_e_aceito_pela_regex():
    for t in ("^BVSP", "BTC-USD", "SB=F", "SMTO3.SA"):
        assert alertas.TICKER_RE.match(t)
    assert not alertas.TICKER_RE.match("SB F")
    assert not alertas.TICKER_RE.match("SB/F")


def test_ticker_com_caracter_invalido_responde_422_com_texto_novo(cliente):
    r = _regra(cliente, "SB F")
    assert r.status_code == 422
    assert "'^' ou '-'" in r.json()["detail"]


def test_conhecido_nao_passa_pela_conferencia_de_preco(cliente, yahoo, monkeypatch):
    yahoo.vazio = True  # Yahoo sem dado: conhecido não pode ser barrado por isso
    monkeypatch.setattr(rotas_alertas, "_confirmar_preco",
                        lambda t: pytest.fail(f"conferência chamada para {t}"))
    assert _regra(cliente, "cl=f").status_code == 201
    assert _regra(cliente, "^BVSP").status_code == 201


def test_desconhecido_com_yahoo_vazio_responde_422_neutro(cliente, yahoo):
    yahoo.vazio = True
    r = _regra(cliente, "SBH27.NYB")
    assert r.status_code == 422
    assert r.json()["detail"] == NEUTRA


def test_yahoo_vazio_e_depois_de_volta_cria_com_o_mesmo_post(cliente, yahoo):
    yahoo.vazio = True
    assert _regra(cliente, "SBH27.NYB").status_code == 422
    yahoo.vazio = False
    r = _regra(cliente, "SBH27.NYB")
    assert r.status_code == 201, r.text


def test_yahoo_falhando_responde_422_neutro_e_depois_cria(cliente, yahoo):
    yahoo.falhar = True
    r = _regra(cliente, "SBH27.NYB")
    assert r.status_code == 422
    assert r.json()["detail"] == NEUTRA
    yahoo.falhar = False
    assert _regra(cliente, "SBH27.NYB").status_code == 201


def test_dado_velho_do_yahoo_responde_422_neutro_e_depois_cria(cliente, yahoo, monkeypatch):
    _yahoo_ate(monkeypatch, HOJE - timedelta(days=30))
    r = _regra(cliente, "SBH27.NYB")
    assert r.status_code == 422
    assert r.json()["detail"] == NEUTRA
    monkeypatch.setattr(market_cache, "_fetch_from_yfinance", yahoo)  # Yahoo volta com dado novo
    assert _regra(cliente, "SBH27.NYB").status_code == 201


def test_desconhecido_com_dado_bom_cria_o_alerta(cliente):
    r = _regra(cliente, "sbh27.nyb")
    assert r.status_code == 201, r.text
    assert r.json()["ticker"] == "SBH27.NYB"


def test_falha_do_banco_ao_consultar_responde_503(cliente, monkeypatch):
    def quebra(*_):
        raise RuntimeError("banco fora")
    monkeypatch.setattr(rotas_alertas.market_cache, "get_prices", quebra)
    r = _regra(cliente, "SBH27.NYB")
    assert r.status_code == 503
    assert "Tente de novo" in r.json()["detail"]


def test_esquecer_falha_limpa_so_o_ticker_pedido():
    ini = HOJE - timedelta(days=400)
    market_cache._negativos[("SBH27.NYB", ini)] = 1.0
    market_cache._negativos[("PETR4.SA", ini)] = 1.0
    market_cache._ultima_rebusca["SBH27.NYB"] = 1.0
    market_cache._ultima_rebusca["PETR4.SA"] = 1.0
    market_cache.esquecer_falha("SBH27.NYB")
    assert ("SBH27.NYB", ini) not in market_cache._negativos
    assert "SBH27.NYB" not in market_cache._ultima_rebusca
    assert ("PETR4.SA", ini) in market_cache._negativos
    assert "PETR4.SA" in market_cache._ultima_rebusca
    market_cache._negativos.clear()
    market_cache._ultima_rebusca.clear()


def test_nomes_da_lista_conhecida():
    assert alertas.NOME_ATIVO["USDBRL=X"] == "dólar"
    assert alertas.NOME_ATIVO["SB=F"] == "açúcar"
    assert alertas.NOME_ATIVO["^BVSP"] == "Ibovespa"
    assert "SBH27.NYB" not in alertas.NOME_ATIVO


def test_codigo_desconhecido_aparece_como_ele_mesmo_na_mensagem(cliente):
    msg = alertas.ja_cruzado("SBH27.NYB", "acima", 5.0, HOJE)  # o Yahoo simulado devolve 20
    assert msg and msg.startswith("O SBH27.NYB já está acima")
