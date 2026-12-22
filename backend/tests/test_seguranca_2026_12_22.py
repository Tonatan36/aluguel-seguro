"""Segurança 22/12: isolamento na criação (pagamento, vistoria,
contrato), headers e escape nas telas. Sem banco real: mocks.

Falhas provadas em 22/12 com banco simulado: outro proprietário
criava pagamento/vistoria/contrato com IDs alheios (201). Agora
cada caso precisa responder 403 sem gravar nada.
"""
from pathlib import Path

import core
import server

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


class _Cursor:
    """Banco simulado: contrato c1/imóvel im1 são do prop-1 e o
    inquilino inq-1 já tem contrato com o prop-1."""

    def __init__(self, conn):
        self.conn = conn
        self._sql = ""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=None):
        self.conn.sqls.append((sql, args))
        self._sql = " ".join(sql.lower().split())
        self._args = args

    def fetchone(self):
        sql = self._sql
        if "select proprietario_id from contratos" in sql:
            return {"proprietario_id": "prop-1"}
        if "select proprietario_id from imoveis" in sql:
            return {"proprietario_id": "prop-1"}
        if "select id from inquilinos" in sql:
            return {"id": "inq-1"}
        if "from contratos where inquilino_id" in sql:
            # inq-1 ligado ao prop-1: só "existe" para outro dono
            return {"?column?": 1} if self._args[1] != "prop-1" else None
        if "insert into" in sql:
            return {"id": "novo-1", "criado_em": "2026-12-22"}
        return None

    def fetchall(self):
        return []


class _Conn:
    def __init__(self):
        self.sqls = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self, cursor_factory=None):
        return _Cursor(self)

    def commit(self):
        pass

    def inserts(self, tabela):
        return [1 for sql, _ in self.sqls
                if f"insert into {tabela}" in " ".join(sql.lower().split())]


def _client(monkeypatch, conn, prop="prop-2"):
    monkeypatch.setenv("APP_PASSWORD", "senha-admin-teste")
    monkeypatch.setattr(core, "get_conn", lambda: conn)
    client = server.app.test_client()
    with client.session_transaction() as sess:
        sess.update({"logado": True, "proprietario_id": prop})
    return client


def test_criar_pagamento_em_contrato_de_outro_403(monkeypatch):
    conn = _Conn()
    outro = _client(monkeypatch, conn)
    resp = outro.post("/api/pagamentos", json={
        "contrato_id": "c1", "vencimento": "2027-01-10", "valor": 1500})
    assert resp.status_code == 403
    assert not conn.inserts("pagamentos")
    assert "chave" not in resp.get_data(as_text=True).lower()


def test_criar_vistoria_em_contrato_de_outro_403(monkeypatch):
    conn = _Conn()
    outro = _client(monkeypatch, conn)
    resp = outro.post("/api/vistorias", json={
        "contrato_id": "c1", "tipo": "entrada",
        "observacoes": "<script>alert(1)</script>"})
    assert resp.status_code == 403
    assert not conn.inserts("vistorias")


def test_criar_contrato_com_imovel_de_outro_403(monkeypatch):
    conn = _Conn()
    outro = _client(monkeypatch, conn)
    resp = outro.post("/api/contratos", json={
        "imovel_id": "im1", "inquilino_id": "inq-1", "valor": 1500,
        "inicio": "2027-01-01", "fim": "2028-01-01"})
    assert resp.status_code == 403
    assert not conn.inserts("contratos")


def test_criar_contrato_com_inquilino_de_outro_dono_403(monkeypatch):
    # Imóvel do próprio prop-2 neste cenário: troca o dono do imóvel.
    conn = _Conn()
    orig = _Cursor.fetchone

    def fetchone(self):
        if "select proprietario_id from imoveis" in self._sql:
            return {"proprietario_id": "prop-2"}
        return orig(self)

    monkeypatch.setattr(_Cursor, "fetchone", fetchone)
    outro = _client(monkeypatch, conn)
    resp = outro.post("/api/contratos", json={
        "imovel_id": "im2", "inquilino_id": "inq-1", "valor": 1500,
        "inicio": "2027-01-01", "fim": "2028-01-01"})
    assert resp.status_code == 403
    assert not conn.inserts("contratos")


def test_dono_cria_contrato_normalmente(monkeypatch):
    # Fluxo Novo aluguel do dono não quebra: imóvel dele e inquilino
    # já ligado a ele mesmo passa na checagem.
    conn = _Conn()
    monkeypatch.setattr(server._contratos, "_bloqueio_cadastro",
                        lambda cur, pid, tipo: None)
    dono = _client(monkeypatch, conn, prop="prop-1")
    resp = dono.post("/api/contratos", json={
        "imovel_id": "im1", "inquilino_id": "inq-1", "valor": 1500,
        "inicio": "2027-01-01", "fim": "2028-01-01"})
    assert resp.status_code == 201


def test_headers_de_seguranca(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "senha-admin-teste")
    client = server.app.test_client()
    resp = client.get("/api/health")
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    csp = resp.headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in csp
    assert "https://viacep.com.br" in csp
    # HSTS só em HTTPS (atrás do proxy do Render).
    resp = client.get("/api/health", base_url="https://exemplo.test")
    assert "max-age=31536000" in resp.headers["Strict-Transport-Security"]


def test_telas_escapam_texto_do_usuario():
    vistoria = (FRONTEND / "vistoria.html").read_text(encoding="utf-8")
    assert "esc(v.observacoes" in vistoria
    assert "+ (v.observacoes ||" not in vistoria
    contrato = (FRONTEND / "cadastro-contrato.html").read_text(encoding="utf-8")
    assert "esc(texto)" in contrato and "esc(d.id)" in contrato
    imovel = (FRONTEND / "cadastro-imovel.html").read_text(encoding="utf-8")
    assert "esc(p.nome)" in imovel
