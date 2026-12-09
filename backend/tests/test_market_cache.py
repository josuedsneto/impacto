"""CACHE-01/03/04: cache de preços (dados-mercado-cache)."""
import logging
from datetime import date, timedelta

import market_cache
from conftest import dias_uteis

HOJE = market_cache.hoje()


def test_pagina_alem_do_limite_do_postgrest(supa, yahoo):
    """Leitura longa (ex.: Metas desde 2013) devolve todas as linhas, não só as primeiras 1000."""
    ini, fim = date(2013, 1, 1), date(2022, 12, 31)
    dias = list(dias_uteis(ini, fim))
    supa.gravar_precos("SB=F", {d: 20.0 for d in dias})
    supa.cobertura("SB=F", ini, fim)
    linhas = market_cache.get_prices("SB=F", ini, fim)
    assert len(dias) > 2000
    assert len(linhas) == len(dias)
    assert linhas[-1]["date"] == dias[-1].isoformat()


def test_segunda_leitura_de_periodo_antigo_nao_chama_o_yahoo(supa, yahoo):
    """CACHE-01 AC3."""
    ini, fim = date(2020, 1, 1), date(2020, 3, 31)
    market_cache.get_prices("SB=F", ini, fim)
    chamadas = len(yahoo.chamadas)
    assert chamadas >= 1
    market_cache.get_prices("SB=F", ini, fim)
    assert len(yahoo.chamadas) == chamadas


def test_rebusca_sobrescreve_o_fechamento_recente(supa, yahoo):
    """CACHE-03 AC1 e AC3: o valor gravado durante o pregão é corrigido."""
    ontem = max(d for d in dias_uteis(HOJE - timedelta(days=4), HOJE - timedelta(days=1)))
    supa.gravar_precos("SB=F", {ontem: 1.0})
    supa.cobertura("SB=F", HOJE - timedelta(days=30), HOJE)
    yahoo.preco = lambda d: 2.0
    linhas = market_cache.get_prices("SB=F", HOJE - timedelta(days=10), HOJE)
    assert {r["date"]: r["close"] for r in linhas}[ontem.isoformat()] == 2.0


def test_rebusca_no_maximo_a_cada_20_minutos(supa, yahoo):
    """CACHE-03 AC2."""
    supa.cobertura("SB=F", HOJE - timedelta(days=30), HOJE)
    market_cache.get_prices("SB=F", HOJE - timedelta(days=10), HOJE)
    chamadas = len(yahoo.chamadas)
    assert chamadas == 1
    market_cache.get_prices("SB=F", HOJE - timedelta(days=10), HOJE)
    assert len(yahoo.chamadas) == chamadas
    # passado o intervalo, rebusca de novo
    market_cache._ultima_rebusca["SB=F"] -= market_cache.INTERVALO_REBUSCA + 1
    market_cache.get_prices("SB=F", HOJE - timedelta(days=10), HOJE)
    assert len(yahoo.chamadas) == chamadas + 1


def test_yahoo_fora_devolve_o_cache_e_avisa(supa, yahoo, caplog):
    """CACHE-04 AC1."""
    ini = HOJE - timedelta(days=40)
    gravados = {d: 20.0 for d in dias_uteis(ini, HOJE - timedelta(days=10))}
    supa.gravar_precos("SB=F", gravados)
    supa.cobertura("SB=F", ini, HOJE - timedelta(days=10))
    yahoo.falhar = True
    with caplog.at_level(logging.WARNING, logger="market_cache"):
        linhas = market_cache.get_prices("SB=F", ini, HOJE)
    assert len(linhas) == len(gravados)
    assert any("Yahoo falhou para SB=F" in m for m in caplog.messages)
    # a cobertura não avança sobre dias que não foram buscados
    assert supa.db["market_coverage"][("SB=F",)]["last_date"] == (HOJE - timedelta(days=10)).isoformat()


def test_falha_nao_bloqueia_a_proxima_tentativa(supa, yahoo):
    """Depois de uma falha, a rebusca não espera o intervalo para tentar de novo."""
    supa.cobertura("SB=F", HOJE - timedelta(days=30), HOJE)
    yahoo.falhar = True
    market_cache.get_prices("SB=F", HOJE - timedelta(days=10), HOJE)
    yahoo.falhar = False
    antes = len(yahoo.chamadas)
    market_cache.get_prices("SB=F", HOJE - timedelta(days=10), HOJE)
    assert len(yahoo.chamadas) == antes + 1


def test_periodo_que_comeca_no_fim_de_semana_nao_volta_ao_yahoo(supa, yahoo):
    """A cobertura vale o intervalo pedido, não só os dias com pregão."""
    sabado = date(2021, 1, 2)
    market_cache.get_prices("SB=F", sabado, date(2021, 3, 31))
    chamadas = len(yahoo.chamadas)
    market_cache.get_prices("SB=F", sabado, date(2021, 3, 31))
    assert len(yahoo.chamadas) == chamadas


def test_resposta_vazia_nao_marca_cobertura(supa, yahoo, caplog):
    """CACHE-04 AC1: resposta vazia não marca cobertura (o yfinance devolve vazio quando bloqueado)."""
    yahoo.vazio = True
    with caplog.at_level(logging.WARNING, logger="market_cache"):
        assert market_cache.get_prices("SB=F", date(2021, 1, 4), date(2021, 1, 29)) == []
    assert ("SB=F",) not in supa.db.get("market_coverage", {})
    assert any("Yahoo sem dados para SB=F" in m for m in caplog.messages)


def test_resposta_vazia_nao_busca_de_novo_dentro_do_ttl(supa, yahoo):
    """YAH-02: um intervalo vazio no Yahoo não volta ao Yahoo por 6 horas, e depois volta."""
    yahoo.vazio = True
    ini, fim = date(2021, 1, 4), date(2021, 1, 29)
    market_cache.get_prices("SB=F", ini, fim)
    chamadas = len(yahoo.chamadas)
    market_cache.get_prices("SB=F", ini, fim)
    assert len(yahoo.chamadas) == chamadas
    # passado o TTL, busca de novo
    market_cache._negativos[("SB=F", ini)] -= market_cache.TTL_NEGATIVO + 1
    market_cache.get_prices("SB=F", ini, fim)
    assert len(yahoo.chamadas) == chamadas + 1


def test_negativo_com_fim_recente_nao_gera_outra_chave(supa, yahoo):
    """YAH-02: sem cobertura e com fim recente, a rebusca corta o fim da lacuna; o negativo continua valendo."""
    yahoo.vazio = True
    ini = HOJE - timedelta(days=400)
    market_cache.get_prices("SB=F", ini, HOJE)
    chamadas = len(yahoo.chamadas)
    market_cache.get_prices("SB=F", ini, HOJE)
    assert len(yahoo.chamadas) == chamadas


def test_yf_download_nao_recebe_sessao_requests(monkeypatch):
    """YAH-01: yfinance 0.2.66 rejeita requests.Session; a chamada usa o padrão da biblioteca."""
    import pandas as pd

    capturadas = {}

    def falso_historico(self, **kwargs):
        capturadas.update(kwargs)
        return pd.DataFrame()

    monkeypatch.setattr(market_cache.yf.base.TickerBase, "history", falso_historico)
    assert market_cache._fetch_from_yfinance("SB=F", date(2021, 1, 4), date(2021, 1, 5)).empty
    assert "session" not in capturadas
    assert not hasattr(market_cache, "_yf_session")
    import main

    assert not hasattr(main, "_yf_session")


def test_buscas_simultaneas_nao_trocam_o_ticker(monkeypatch):
    """Duas buscas ao mesmo tempo (painel, cotações, cron) devolvem cada uma o seu ticker.

    yf.download guarda o resultado num dicionário global (yfinance.shared._DFS) e o zera a cada
    chamada: em threads simultâneas, uma busca devolvia as barras da outra com o ticker trocado.
    """
    import time as _time
    from concurrent.futures import ThreadPoolExecutor

    import pandas as pd
    import yfinance

    precos = {"USDBRL=X": 5.7, "SB=F": 17.5}
    atraso = {"USDBRL=X": 0.5, "SB=F": 0.0}

    def historico_falso(self, *args, **kwargs):  # o que o Yahoo devolveria para cada ticker
        _time.sleep(atraso[self.ticker])
        idx = pd.DatetimeIndex([pd.Timestamp("2026-12-08")], name="Date")
        p = precos[self.ticker]
        return pd.DataFrame({"Open": [p], "High": [p], "Low": [p], "Close": [p], "Volume": [0]}, index=idx)

    monkeypatch.setattr(yfinance.base.TickerBase, "history", historico_falso)

    def buscar(ticker):
        if ticker == "SB=F":
            _time.sleep(0.1)  # começa depois do dólar e termina antes dele
        return market_cache._fetch_from_yfinance(ticker, date(2026, 12, 8), date(2026, 12, 8))

    with ThreadPoolExecutor(max_workers=2) as pool:
        fx, sb = pool.map(buscar, ["USDBRL=X", "SB=F"])
    assert list(fx["close"]) == [5.7] and list(fx["ticker"]) == ["USDBRL=X"]
    assert list(sb["close"]) == [17.5] and list(sb["ticker"]) == ["SB=F"]
