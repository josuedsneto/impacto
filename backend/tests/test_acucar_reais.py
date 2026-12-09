"""Açúcar em R$/t e R$/saca: conversão, texto do briefing e do painel. Sem rede."""
from datetime import date

import pytest

import briefing
import constantes
import routers.painel as painel


@pytest.fixture
def fator(monkeypatch):
    """Usa o fator de código (fator_conversao_mtm), sem ler admin_config."""
    monkeypatch.setattr(constantes, "_ler_constantes", lambda *chaves: {"fator_conversao_mtm": 22.928048})


def test_conversao_usa_fator_mtm_e_saca_e_um_vigesimo_da_tonelada(fator):
    r = briefing.acucar_em_reais(20.0, 5.0)  # 20 ¢/lb × R$ 5,00 × 22,928048
    assert r["t"] == pytest.approx(2292.8048)
    assert r["saca"] == pytest.approx(2292.8048 / 20)


def test_conversao_le_o_fator_do_admin_config(monkeypatch):
    chamadas = []
    monkeypatch.setattr(constantes, "_ler_constantes", lambda *chaves: chamadas.append(chaves) or {chaves[0]: 10.0})
    assert briefing.acucar_em_reais(2.0, 3.0)["t"] == pytest.approx(60.0)
    assert chamadas == [("fator_conversao_mtm",)]


def test_texto_em_formato_brasileiro(fator):
    texto = briefing.texto_acucar_reais(briefing.acucar_em_reais(20.0, 5.0))
    assert texto == "Açúcar em reais: R$ 2.292,80/t (R$ 114,64/saca)"


def _comum(**extra):
    base = {"acucar": {"spot": 20.0, "var": 1.0, "data": "2026-12-08"},
            "dolar": {"spot": 5.0, "var": -0.5, "data": "2026-12-08"},
            "focus": {}, "manchetes": []}
    return {**base, **extra}


def test_briefing_mostra_reais_e_ultimo_preco(fator):
    comum = _comum(acucar_reais=briefing.acucar_em_reais(20.0, 5.0))
    texto, html = briefing.montar(comum, [], date(2026, 12, 9), date(2026, 12, 8))
    linhas = texto.split("\n")
    assert "Açúcar em reais: R$ 2.292,80/t (R$ 114,64/saca)" in linhas
    assert linhas.index("Açúcar em reais: R$ 2.292,80/t (R$ 114,64/saca)") == 4
    assert "último preço de 08/12/2026" in texto
    assert "fechamento" not in texto
    assert "Açúcar em reais: R$ 2.292,80/t" in html


def test_briefing_sem_dolar_nao_mostra_reais():
    comum = _comum(dolar=None, acucar_reais=None)
    texto, _ = briefing.montar(comum, [], date(2026, 12, 9), date(2026, 12, 8))
    assert "Açúcar em reais" not in texto
    assert "indisponível" in texto


def test_painel_secao_acucar_reais(fator, monkeypatch):
    precos = {"SB=F": (20.0, "2026-12-08"), "USDBRL=X": (5.0, "2026-12-08")}
    monkeypatch.setattr(painel, "_ultimo_fechamento", lambda t: precos[t])
    r = painel.secao_acucar_reais()
    assert r["t"] == pytest.approx(2292.8048)
    assert r["saca"] == pytest.approx(114.64024)
    assert r["data"] == "2026-12-08"
