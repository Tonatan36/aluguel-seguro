"""Cadastro de inquilino: erro claro em vez de "Erro interno".

Reproduz o caso do Ewerton (14/12, login admin só com senha):
salvar inquilino com e-mail já cadastrado batia no índice único
idx_inquilinos_email_login (migração 005) e a tela mostrava só
"Não gravou: Erro interno, tente novamente". Sem banco/Neon.
"""
import pytest

import server


class _Diag:
    def __init__(self, constraint_name=None, column_name=None):
        self.constraint_name = constraint_name
        self.column_name = column_name


class _ErroBanco(Exception):
    def __init__(self, pgcode, constraint_name=None, column_name=None):
        super().__init__(pgcode)
        self.pgcode = pgcode
        self.diag = _Diag(constraint_name, column_name)


class _CursorFalso:
    def __init__(self, dono):
        self.dono = dono

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, args=None):
        self.dono.sqls.append((sql, args))
        if self.dono.erro_no_insert and sql.strip().lower().startswith("insert into inquilinos"):
            raise self.dono.erro_no_insert

    def fetchone(self):
        sql = self.dono.sqls[-1][0].lower()
        if "from inquilinos where lower(email)" in sql:
            return {"id": "existente"} if self.dono.email_existe else None
        if sql.strip().startswith("insert into inquilinos"):
            return {"id": "novo-inquilino"}
        return None


class _ConnFalsa:
    def __init__(self, email_existe=False, erro_no_insert=None):
        self.email_existe = email_existe
        self.erro_no_insert = erro_no_insert
        self.sqls = []
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def cursor(self, cursor_factory=None):
        return _CursorFalso(self)

    def commit(self):
        self.committed = True


@pytest.fixture(autouse=True)
def _limpar_rate_limit():
    server._rate_limit_limpar()
    yield
    server._rate_limit_limpar()


def _client_admin(monkeypatch, conn):
    """Login legado admin (só senha, sem proprietario_id), como o do Ewerton."""
    monkeypatch.setenv("APP_PASSWORD", "senha-admin-teste")
    monkeypatch.setattr(server, "get_conn", lambda: conn)
    client = server.app.test_client()
    with client.session_transaction() as sess:
        sess["logado"] = True
    return client


def test_email_duplicado_mensagem_clara_409(monkeypatch):
    conn = _ConnFalsa(email_existe=True)
    client = _client_admin(monkeypatch, conn)
    resp = client.post("/api/inquilinos", json={
        "nome": "Inquilino Teste", "email": "ja@existe.com"})
    assert resp.status_code == 409
    erro = resp.get_json()["erro"]
    assert "já está cadastrado" in erro
    assert "Erro interno" not in erro
    # Não tentou inserir de novo.
    assert not any(s.strip().lower().startswith("insert into inquilinos")
                   for s, _ in conn.sqls)


def test_unique_violation_no_insert_mensagem_clara(monkeypatch):
    # Corrida: pré-checagem não viu, índice único barrou no insert.
    conn = _ConnFalsa(erro_no_insert=_ErroBanco(
        "23505", constraint_name="idx_inquilinos_email_login"))
    client = _client_admin(monkeypatch, conn)
    resp = client.post("/api/inquilinos", json={
        "nome": "Inquilino Teste", "email": "novo@existe.com"})
    assert resp.status_code == 409
    assert "já está cadastrado" in resp.get_json()["erro"]


def test_sem_email_salva_com_null(monkeypatch):
    conn = _ConnFalsa()
    client = _client_admin(monkeypatch, conn)
    resp = client.post("/api/inquilinos", json={
        "nome": "Sem Email", "email": "   ", "renda_mensal": 1500})
    assert resp.status_code == 201
    insert = [args for sql, args in conn.sqls
              if sql.strip().lower().startswith("insert into inquilinos")][0]
    assert insert[1] is None  # email vazio vira NULL, fora do índice único
    assert conn.committed


def test_email_invalido_e_renda_invalida_400(monkeypatch):
    client = _client_admin(monkeypatch, _ConnFalsa())
    resp = client.post("/api/inquilinos", json={
        "nome": "Teste", "email": "sem-arroba"})
    assert resp.status_code == 400
    assert "inválido" in resp.get_json()["erro"]
    resp = client.post("/api/inquilinos", json={
        "nome": "Teste", "renda_mensal": -10})
    assert resp.status_code == 400
    assert "Renda" in resp.get_json()["erro"]


def test_migracao_faltando_mensagem_clara():
    msg, status = server._erro_banco_cadastro_inquilino(
        _ErroBanco("42703", column_name="rg"))
    assert status == 500
    assert "migração" in msg and "rg" in msg
