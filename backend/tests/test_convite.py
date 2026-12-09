"""Convite por e-mail com vínculo à usina (admin)."""
import pytest

import main
from routers import admin as admin_router

USINA = "11111111-1111-1111-1111-111111111111"


class _Usuario:
    def __init__(self, id, email):
        self.id, self.email = id, email


class _AuthAdmin:
    def __init__(self, usuarios):
        self.usuarios, self.convites = usuarios, []

    def list_users(self, page=None, per_page=None):
        return self.usuarios if page == 1 else []

    def invite_user_by_email(self, email, options=None):
        self.convites.append((email, options))
        return type("R", (), {"user": _Usuario("novo", email)})()


@pytest.fixture
def supa_auth(supa, monkeypatch):
    supa.auth = type("A", (), {"admin": _AuthAdmin([_Usuario("velho", "Ja@X.com")])})()
    supa.table("usinas").insert({"id": USINA, "nome": "Usina"}).execute()
    monkeypatch.setattr(admin_router, "supa_client", lambda: supa)
    return supa


@pytest.fixture
def admin(api):
    main.app.dependency_overrides[main.require_admin] = lambda: {"id": "adm", "role": "admin"}
    yield api
    main.app.dependency_overrides.pop(main.require_admin, None)


def test_admin_convida_e_vincula(admin, supa_auth):
    # redirect_to do cliente é ignorado: o destino é fixo no servidor
    r = admin.post("/api/admin/convites", json={"email": " Novo@X.com ", "usina_id": USINA,
                                                  "redirect_to": "https://mal.test/x"})
    assert r.status_code == 200 and r.json()["convidado"] is True
    assert supa_auth.auth.admin.convites == [("novo@x.com", {"redirect_to": f"{admin_router.SITE_URL}/nova-senha"})]
    assert admin_router.SITE_URL.startswith("https://")
    assert ("novo", USINA) in supa_auth.db["user_usinas"]


def test_usuario_existente_so_vincula(admin, supa_auth):
    r = admin.post("/api/admin/convites", json={"email": "ja@x.com", "usina_id": USINA})
    assert r.status_code == 200 and r.json()["convidado"] is False
    assert supa_auth.auth.admin.convites == []
    assert ("velho", USINA) in supa_auth.db["user_usinas"]
    # De novo: não duplica nem falha
    assert admin.post("/api/admin/convites", json={"email": "ja@x.com", "usina_id": USINA}).status_code == 200
    assert len(supa_auth.db["user_usinas"]) == 1


def test_email_invalido_422(admin, supa_auth):
    r = admin.post("/api/admin/convites", json={"email": "sem-arroba", "usina_id": USINA})
    assert r.status_code == 422
    assert supa_auth.auth.admin.convites == []


def test_falha_no_convite_nao_expoe_erro(admin, supa_auth):
    def falha(*_):
        raise RuntimeError("segredo interno")
    supa_auth.auth.admin.invite_user_by_email = falha
    r = admin.post("/api/admin/convites", json={"email": "n@x.com", "usina_id": USINA})
    assert r.status_code == 502 and "segredo" not in r.text


def test_nao_admin_403(api, supa_auth):
    # api: usuário comum (role "user")
    r = api.post("/api/admin/convites", json={"email": "n@x.com", "usina_id": USINA})
    assert r.status_code == 403
    assert supa_auth.auth.admin.convites == []


def test_usina_inexistente_nao_envia_convite(admin, supa_auth):
    r = admin.post("/api/admin/convites", json={"email": "novo@x.com", "usina_id": "22222222-2222-2222-2222-222222222222"})
    assert r.status_code == 400 and supa_auth.auth.admin.convites == []
