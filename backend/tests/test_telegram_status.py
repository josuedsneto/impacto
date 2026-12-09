"""GET /api/telegram/status devolve o @ do bot (para o link t.me) e nunca falha sem token."""
from types import SimpleNamespace

import pytest

import telegram_bot
from test_alertas_v2 import tg  # noqa: F401 (fixture)


def test_status_devolve_username_do_bot(tg, monkeypatch):
    monkeypatch.setattr(telegram_bot, "username", lambda: "impacto_bot")
    r = tg.api.get("/api/telegram/status").json()
    assert r == {"disponivel": True, "vinculado": False, "username": "impacto_bot"}


def test_status_sem_token_devolve_username_nulo_sem_chamar_telegram(api, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setattr(telegram_bot, "username", lambda: (_ for _ in ()).throw(AssertionError("não deve chamar getMe")))
    r = api.get("/api/telegram/status")
    assert r.status_code == 200
    assert r.json() == {"disponivel": False, "vinculado": False, "username": None}


def test_status_com_getme_falho_devolve_username_nulo(tg, monkeypatch):
    monkeypatch.setattr(telegram_bot, "_username", None)
    monkeypatch.setattr(telegram_bot, "_username_falhou", None)
    monkeypatch.setattr(telegram_bot, "_chamar", lambda metodo, corpo: (_ for _ in ()).throw(RuntimeError("rede")))
    r = tg.api.get("/api/telegram/status")
    assert r.status_code == 200 and r.json()["username"] is None
