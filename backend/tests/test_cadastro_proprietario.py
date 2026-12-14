"""Cadastro de proprietário com senha — caso do Ewerton (14/12).

Ele entrou com o login legado (só senha, admin) e não achou onde definir
e-mail + senha da conta própria. A tela agora tem senha + confirmação logo
após o e-mail; o backend salva só o hash (werkzeug), mantém a senha atual
quando o campo vem em branco e normaliza o e-mail para o login funcionar.
Sem banco/Neon: conexão falsa captura o SQL.
"""
import pytest
from werkzeug.security import check_password_hash, generate_password_hash

import server


class _CursorFalso:
    def __init__(self, dono):
        self.dono = dono

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, args=None):
        self.dono.sqls.append((sql, args))

    def fetchone(self):
        sql = self.dono.sqls[-1][0].lower()
        if "select id from proprietarios where lower(email)" in sql:
            return {"id": self.dono.existente_id} if self.dono.existente_id else None
        if "insert into proprietarios" in sql:
            return {"id": "prop-1"}
        if "select id, senha_hash from proprietarios" in sql:
            return {"id": "prop-1", "senha_hash": self.dono.hash_login}
        return None


class _ConnFalsa:
    def __init__(self, existente_id=None, hash_login=None):
        self.existente_id = existente_id
        self.hash_login = hash_login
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

    def insert_args(self):
        return [args for sql, args in self.sqls
                if "insert into proprietarios" in sql.lower()][0]


@pytest.fixture(autouse=True)
def _limpar_rate_limit():
    server._rate_limit_limpar()
    yield
    server._rate_limit_limpar()


def _client(monkeypatch, conn, proprietario_id=None):
    monkeypatch.setenv("APP_PASSWORD", "senha-admin-teste")
    monkeypatch.setattr(server, "get_conn", lambda: conn)
    client = server.app.test_client()
    with client.session_transaction() as sess:
        sess["logado"] = True
        if proprietario_id:
            sess["proprietario_id"] = proprietario_id
    return client


def test_admin_define_email_e_senha_hash_sem_expor(monkeypatch):
    conn = _ConnFalsa()
    client = _client(monkeypatch, conn)  # admin: só senha, sem conta própria
    resp = client.post("/api/proprietarios", json={
        "nome": "Ewerton", "email": "Ewerton@Exemplo.com",
        "chave_pix": "x", "cidade": "João Pessoa",
        "senha": "minha-senha", "senha_confirmacao": "minha-senha"})
    assert resp.status_code == 201
    dados = resp.get_json()
    assert dados["senha_definida"] is True
    assert "e-mail e a senha" in dados["mensagem"]
    assert "senha_hash" not in dados and "minha-senha" not in str(dados)
    args = conn.insert_args()
    assert args[1] == "ewerton@exemplo.com"  # e-mail normalizado p/ login
    assert args[-1] != "minha-senha"
    assert check_password_hash(args[-1], "minha-senha")
    # Upsert mantém a senha quando o campo vem em branco.
    insert_sql = [sql for sql, _ in conn.sqls
                  if "insert into proprietarios" in sql.lower()][0]
    assert "coalesce(excluded.senha_hash, proprietarios.senha_hash)" in insert_sql
    assert conn.committed


def test_senha_em_branco_nao_troca_e_curta_ou_diferente_400(monkeypatch):
    conn = _ConnFalsa()
    client = _client(monkeypatch, conn)
    resp = client.post("/api/proprietarios", json={
        "nome": "Ewerton", "email": "e@exemplo.com",
        "senha": "", "senha_confirmacao": ""})
    assert resp.status_code == 201
    assert resp.get_json()["senha_definida"] is False
    assert conn.insert_args()[-1] is None  # coalesce preserva a atual

    resp = client.post("/api/proprietarios", json={
        "nome": "Ewerton", "email": "e@exemplo.com",
        "senha": "123", "senha_confirmacao": "123"})
    assert resp.status_code == 400
    assert "6 ou mais" in resp.get_json()["erro"]

    resp = client.post("/api/proprietarios", json={
        "nome": "Ewerton", "email": "e@exemplo.com",
        "senha": "senha-um", "senha_confirmacao": "senha-dois"})
    assert resp.status_code == 400
    assert "não conferem" in resp.get_json()["erro"]


def test_proprietario_nao_define_senha_de_outro(monkeypatch):
    conn = _ConnFalsa(existente_id="prop-2")
    client = _client(monkeypatch, conn, proprietario_id="prop-1")
    resp = client.post("/api/proprietarios", json={
        "nome": "Outro", "email": "outro@exemplo.com",
        "senha": "senha-nova", "senha_confirmacao": "senha-nova"})
    assert resp.status_code == 403
    assert not any("insert into proprietarios" in sql.lower()
                   for sql, _ in conn.sqls)


def test_login_com_email_e_senha_definidos(monkeypatch):
    conn = _ConnFalsa(hash_login=generate_password_hash("minha-senha"))
    monkeypatch.setenv("APP_PASSWORD", "senha-admin-teste")
    monkeypatch.setattr(server, "get_conn", lambda: conn)
    client = server.app.test_client()
    resp = client.post("/api/login", json={
        "email": "Ewerton@Exemplo.com", "senha": "minha-senha"})
    assert resp.status_code == 200
    with client.session_transaction() as sess:
        assert sess["proprietario_id"] == "prop-1"
    # Busca do login é case-insensitive (cadastro antigo com maiúsculas).
    assert any("lower(email)" in sql.lower() for sql, _ in conn.sqls)


def test_tela_tem_senha_e_confirmacao_apos_email():
    from pathlib import Path
    html = (Path(server.ROOT) / "cadastro-proprietario.html").read_text(
        encoding="utf-8")
    assert 'id="senha"' in html and 'id="senha-confirmacao"' in html
    assert html.index('id="email"') < html.index('id="senha"') \
        < html.index('id="telefone"')
    assert "senha_confirmacao" in html
