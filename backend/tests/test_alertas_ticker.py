"""Tickers de alerta: ^ e - aceitos, código fora da lista conhecida conferido no preço antes de salvar."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import alertas
from conftest import dias_uteis
from routers import alertas as rotas_alertas

HOJE = datetime.now(alertas.BRT).date()


@pytest.fixture(autouse=True)
def _sem_feriado(monkeypatch):
    monkeypatch.setattr(alertas, "FERIADOS_ICE", frozenset())


@pytest.fixture
def cliente(api, supa, yahoo, monkeypatch):
    rotas_alertas.limiter.enabled = False
    yahoo.falhar = True  # sem rede: só o cache
    supa.auth = SimpleNamespace(admin=SimpleNamespace(
        get_user_by_id=lambda uid: SimpleNamespace(user=SimpleNamespace(email=f"{uid}@x.com"))
    ))
    return api


def _precos(supa, ticker, fechamento, ultimo_dia=HOJE, dias=40):
    """Cache com `fechamento` nos `dias` dias úteis até `ultimo_dia`, com cobertura."""
    dias_l = list(dias_uteis(ultimo_dia - timedelta(days=dias * 2), ultimo_dia))[-dias:]
    supa.gravar_precos(ticker, {d: fechamento for d in dias_l})
    supa.cobertura(ticker, dias_l[0], ultimo_dia)


def _regra(api, ticker, nivel=20.0):
    return api.post("/api/alertas", json={
        "tipo": "preco_cruza", "ticker": ticker,
        "params": {"nivel": nivel, "direcao": "acima"}, "cooldown_horas": 24,
    })


def test_ticker_com_circunflexo_e_hifen_e_aceito_pela_regex():
    for t in ("^BVSP", "BTC-USD", "SB=F", "SMTO3.SA"):
        assert alertas.TICKER_RE.match(t)
    assert not alertas.TICKER_RE.match("SB F")
    assert not alertas.TICKER_RE.match("SB/F")


def test_ticker_com_caracter_invalido_responde_422_com_texto_novo(cliente):
    r = _regra(cliente, "SB F")
    assert r.status_code == 422
    assert "'^' ou '-'" in r.json()["detail"]


def test_conhecido_nao_passa_pela_conferencia_de_preco(cliente, supa, monkeypatch):
    chamadas = []
    monkeypatch.setattr(rotas_alertas, "_confirmar_preco", lambda t: chamadas.append(t))
    # CL=F está na lista conhecida: sem preço no cache, a criação não é barrada.
    r = _regra(cliente, "cl=f")
    assert r.status_code == 201, r.text
    assert chamadas == []


def test_desconhecido_sem_dado_responde_422(cliente, supa):
    r = _regra(cliente, "SBH27.NYB")
    assert r.status_code == 422
    assert "Não encontramos preço de SBH27.NYB" in r.json()["detail"]


def test_desconhecido_com_dado_velho_responde_422(cliente, supa):
    _precos(supa, "SBH27.NYB", 18.0, ultimo_dia=HOJE - timedelta(days=30))
    r = _regra(cliente, "SBH27.NYB")
    assert r.status_code == 422
    assert "antigo demais" in r.json()["detail"]


def test_desconhecido_com_dado_bom_cria_o_alerta(cliente, supa):
    _precos(supa, "SBH27.NYB", 18.0)
    r = _regra(cliente, "sbh27.nyb")
    assert r.status_code == 201, r.text
    assert r.json()["ticker"] == "SBH27.NYB"


def test_falha_ao_consultar_responde_503(cliente, monkeypatch):
    def quebra(*_):
        raise RuntimeError("banco fora")
    monkeypatch.setattr(rotas_alertas.market_cache, "get_prices", quebra)
    r = _regra(cliente, "SBH27.NYB")
    assert r.status_code == 503
    assert "Tente de novo" in r.json()["detail"]


def test_nome_desconhecido_aparece_como_codigo_nas_mensagens():
    assert alertas.NOME_ATIVO.get("SBH27.NYB", "SBH27.NYB") == "SBH27.NYB"
    assert alertas.NOME_ATIVO["USDBRL=X"] == "dólar"
    assert alertas.NOME_ATIVO["SB=F"] == "açúcar"
    assert alertas.NOME_ATIVO["^BVSP"] == "Ibovespa"
