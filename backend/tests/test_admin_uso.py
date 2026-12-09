"""Painel de uso (/api/admin/uso): só admin, totais e junção por usuário sem N+1."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import main
from routers import admin as admin_router


def _agora_menos(dias):
    return (datetime.now(timezone.utc) - timedelta(days=dias)).isoformat()


@pytest.fixture
def uso(api, supa, monkeypatch):
    """Banco fake com três usuários: A ativo e com Telegram, B antigo, C nunca entrou."""
    monkeypatch.setattr(admin_router, "supa_client", lambda: supa)
    usuarios = [
        SimpleNamespace(id="a", email="a@x.com", last_sign_in_at=_agora_menos(1)),
        SimpleNamespace(id="b", email="b@x.com", last_sign_in_at=_agora_menos(30)),
        SimpleNamespace(id="c", email="c@x.com", last_sign_in_at=None),
    ]
    monkeypatch.setattr(admin_router, "_todos_usuarios", lambda _supa: usuarios)
    db = supa.db
    db["usinas"] = {("u1",): {"id": "u1", "nome": "Usina A"}, ("u2",): {"id": "u2", "nome": "Usina B"}}
    db["user_usinas"] = {("a", "u1"): {"user_id": "a", "usina_id": "u1"},
                         ("a", "u2"): {"user_id": "a", "usina_id": "u2"}}
    db["telegram_vinculos"] = {("a",): {"user_id": "a", "chat_id": 111}, ("b",): {"user_id": "b", "chat_id": None}}
    db["preferencias_usuario"] = {("a",): {"user_id": "a", "briefing_telegram": True},
                                  ("b",): {"user_id": "b", "briefing_telegram": False}}
    db["alert_rules"] = {
        ("r1",): {"id": "r1", "user_id": "a", "ativo": True},
        ("r2",): {"id": "r2", "user_id": "a", "ativo": True},
        ("r3",): {"id": "r3", "user_id": "a", "ativo": False},
    }
    db["telegram_grupos"] = {(-100,): {"chat_id": -100, "usina_id": "u1"}}
    main.app.dependency_overrides[main.require_admin] = lambda: {"id": "adm", "email": "a@x.com", "role": "admin"}
    yield api
    main.app.dependency_overrides.pop(main.require_admin, None)


def test_nao_admin_recebe_403(api):
    assert api.get("/api/admin/uso").status_code == 403


def test_totais(uso):
    r = uso.get("/api/admin/uso")
    assert r.status_code == 200
    assert r.json()["totais"] == {"usuarios": 3, "ativos_7_dias": 1, "com_telegram": 1, "grupos_telegram": 1}


def test_linha_por_usuario(uso):
    linhas = {l["email"]: l for l in uso.get("/api/admin/uso").json()["usuarios"]}
    a = linhas["a@x.com"]
    assert sorted(a["usinas"]) == ["Usina A", "Usina B"]
    assert a["telegram"] is True
    assert a["alertas_ativos"] == 2  # a regra inativa não conta
    assert a["briefing_telegram"] is True
    assert a["ultimo_acesso"] is not None

    b = linhas["b@x.com"]
    assert b["usinas"] == [] and b["telegram"] is False and b["alertas_ativos"] == 0
    assert b["briefing_telegram"] is False

    assert linhas["c@x.com"]["ultimo_acesso"] is None


def test_le_tabela_maior_que_uma_pagina(uso, supa):
    supa.db["alert_rules"] = {
        (f"r{i}",): {"id": f"r{i}", "user_id": "b", "ativo": True} for i in range(2500)
    }
    linhas = {l["email"]: l for l in uso.get("/api/admin/uso").json()["usuarios"]}
    assert linhas["b@x.com"]["alertas_ativos"] == 2500
