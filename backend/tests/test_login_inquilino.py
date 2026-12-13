"""Login do inquilino: sessão separada e anti-IDOR, sem banco."""
import server


class _CursorFalso:
    def __init__(self, linha):
        self._linha = linha

    def execute(self, sql, args=None):
        self.args = args

    def fetchone(self):
        return self._linha


def test_contrato_pertence_ao_inquilino():
    cur = _CursorFalso({"inquilino_id": "inq-1"})
    assert server._contrato_pertence_ao_inquilino(cur, "c1", "inq-1") is True
    cur = _CursorFalso({"inquilino_id": "inq-1"})
    assert server._contrato_pertence_ao_inquilino(cur, "c1", "inq-2") is False
    cur = _CursorFalso(None)
    assert server._contrato_pertence_ao_inquilino(cur, "cX", "inq-1") is False
    assert server._contrato_pertence_ao_inquilino(_CursorFalso({"inquilino_id": "inq-1"}), "c1", None) is False


def test_me_inquilino_sem_login_401():
    client = server.app.test_client()
    resp = client.get("/api/inquilino/me")
    assert resp.status_code == 401


def test_trocar_senha_sem_login_401():
    client = server.app.test_client()
    resp = client.post("/api/inquilino/me/senha", json={"senha_atual": "x", "senha_nova": "123456"})
    assert resp.status_code == 401


def test_login_inquilino_sem_dados_400():
    client = server.app.test_client()
    resp = client.post("/api/inquilino/login", json={})
    assert resp.status_code == 400


def test_sessao_inquilino_nao_e_proprietario():
    # Sessão de inquilino não pode virar sessão de proprietário.
    with server.app.test_request_context():
        from flask import session

        session["inquilino_logado"] = True
        session["inquilino_id"] = "inq-1"
        assert server._inquilino_sessao_id() == "inq-1"
        assert server._dono_id() is None
        assert not session.get("logado")
