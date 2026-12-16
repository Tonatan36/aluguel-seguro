"""Segurança urgente (15/12): dono no Pix/comprovante, CRON_TOKEN em
produção, ProxyFix no rate limit e link do inquilino com token
revogável/expirável (migração 009). Sem banco real: mocks."""
import hashlib

import core
import server


class _Cursor:
    """Cursor falso que responde por trecho de SQL."""

    def __init__(self, conn):
        self.conn = conn
        self._sql = ""
        self._args = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=None):
        self.conn.sqls.append((sql, args))
        self._sql = sql.lower()
        self._args = args

    def fetchone(self):
        sql = self._sql
        if "information_schema" in sql:
            return {"?column?": 1} if self.conn.tabela_token else None
        if "from tokens_link_inquilino" in sql and "select 1" in sql:
            token_hash = self._args[1]
            return {"?column?": 1} if token_hash in self.conn.tokens_validos else None
        if "join contratos" in sql and "proprietario_id" in sql:
            return {"proprietario_id": "prop-1"}
        if "select proprietario_id, inquilino_id from contratos" in sql:
            return {"proprietario_id": "prop-1", "inquilino_id": "inq-1"}
        if "select proprietario_id from contratos" in sql:
            return {"proprietario_id": "prop-1"}
        if "select contrato_id from pagamentos" in sql:
            return ("c1",)
        if "select id, valor" in sql and "from contratos" in sql:
            return {"id": "c1", "valor": 1500, "inicio": "2026-01-01",
                    "fim": "2027-01-01", "status": "assinado",
                    "pdf_url": None, "multa_atraso_pct": 2}
        if "update tokens_link_inquilino" in sql:
            return {"id": "t1"}
        return None

    def fetchall(self):
        if "update tokens_link_inquilino" in self._sql:
            return [{"id": "t1"}]
        return []


class _Conn:
    def __init__(self, tabela_token=True, tokens_validos=()):
        self.sqls = []
        self.tabela_token = tabela_token
        self.tokens_validos = set(tokens_validos)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self, cursor_factory=None):
        return _Cursor(self)

    def commit(self):
        pass


def _client(monkeypatch, conn, sessao=None):
    monkeypatch.setenv("APP_PASSWORD", "senha-admin-teste")
    monkeypatch.setattr(core, "get_conn", lambda: conn)
    client = server.app.test_client()
    if sessao:
        with client.session_transaction() as sess:
            sess.update(sessao)
    return client


# 1) Pix/QR/comprovante do proprietário conferem o dono ----------------

def test_pix_de_outro_proprietario_403(monkeypatch):
    conn = _Conn()
    outro = _client(monkeypatch, conn,
                    {"logado": True, "proprietario_id": "prop-2"})
    assert outro.get("/api/pagamentos/p1/pix").status_code == 403
    assert outro.get("/api/pagamentos/p1/pix/qr.png").status_code == 403


def test_comprovante_de_outro_proprietario_403(monkeypatch):
    import io
    conn = _Conn()
    outro = _client(monkeypatch, conn,
                    {"logado": True, "proprietario_id": "prop-2"})
    pdf = b"%PDF-1.4 conteudo"
    resp = outro.post(
        "/api/pagamentos/p1/comprovante",
        data={"comprovante": (io.BytesIO(pdf), "comp.pdf")},
        content_type="multipart/form-data")
    assert resp.status_code == 403


# 3) CRON_TOKEN obrigatório em produção --------------------------------

def test_job_sem_cron_token_em_producao_503(monkeypatch):
    monkeypatch.delenv("CRON_TOKEN", raising=False)
    monkeypatch.setenv("PORT", "10000")
    resp = server.app.test_client().post("/api/jobs/lembretes")
    assert resp.status_code == 503
    assert "CRON_TOKEN" in resp.get_json()["erro"]


def test_job_com_cron_token_errado_401(monkeypatch):
    monkeypatch.setenv("CRON_TOKEN", "segredo-teste")
    monkeypatch.setenv("PORT", "10000")
    resp = server.app.test_client().post(
        "/api/jobs/lembretes", headers={"X-Cron-Token": "errado"})
    assert resp.status_code == 401


# 4) ProxyFix: IP real vem de remote_addr, não do header cru -----------

def test_rate_limit_usa_remote_addr_via_proxyfix(monkeypatch):
    # Login tem limite 20/IP. Enche o balde do IP real e confere que
    # falsificar o início do X-Forwarded-For não troca o IP contado:
    # só o salto do proxy confiável (ProxyFix x_for=1) vale.
    monkeypatch.setenv("APP_PASSWORD", "senha-admin-teste")
    server._rate_limit_limpar()
    for _ in range(20):
        assert server._rate_limit_ok("login:203.0.113.10", 20)
    client = server.app.test_client()
    resp = client.post(
        "/api/login", json={"senha": "errada"},
        headers={"X-Forwarded-For": "198.51.100.9, 203.0.113.10"},
        environ_base={"REMOTE_ADDR": "10.0.0.1"})
    assert resp.status_code == 429
    # Outro IP real (salto do proxy diferente) não está limitado.
    resp = client.post(
        "/api/login", json={"senha": "errada"},
        headers={"X-Forwarded-For": "198.51.100.9"},
        environ_base={"REMOTE_ADDR": "10.0.0.1"})
    assert resp.status_code == 401
    server._rate_limit_limpar()


# 5) Link do inquilino: token revogável com expiração ------------------

def test_area_inquilino_so_com_id_401(monkeypatch):
    conn = _Conn()
    client = _client(monkeypatch, conn)
    resp = client.get("/api/inquilino/c1")
    assert resp.status_code == 401
    assert resp.get_json()["link_invalido"] is True


def test_area_inquilino_com_token_valido(monkeypatch):
    token = "token-secreto-teste"
    conn = _Conn(tokens_validos={hashlib.sha256(token.encode()).hexdigest()})
    client = _client(monkeypatch, conn)
    resp = client.get(f"/api/inquilino/c1?token={token}")
    assert resp.status_code == 200
    assert resp.get_json()["contrato"]["id"] == "c1"
    # Token errado continua fora.
    assert client.get("/api/inquilino/c1?token=errado").status_code == 401


def test_gerar_e_revogar_link(monkeypatch):
    conn = _Conn()
    dono = _client(monkeypatch, conn,
                   {"logado": True, "proprietario_id": "prop-1"})
    resp = dono.post("/api/contratos/c1/link-inquilino", json={"dias": 30})
    assert resp.status_code == 201
    link = resp.get_json()["link"]
    assert "contrato=c1&token=" in link
    inserts = [a for sql, a in conn.sqls
               if "insert into tokens_link_inquilino" in sql]
    assert inserts and len(inserts[0][1]) == 64  # só o hash SHA-256
    assert inserts[0][1] not in link
    resp = dono.delete("/api/contratos/c1/link-inquilino")
    assert resp.status_code == 200 and resp.get_json()["revogados"] == 1
    # Outro proprietário não gera nem revoga.
    outro = _client(monkeypatch, conn,
                    {"logado": True, "proprietario_id": "prop-2"})
    assert outro.post("/api/contratos/c1/link-inquilino",
                      json={}).status_code == 403
    assert outro.delete("/api/contratos/c1/link-inquilino").status_code == 403


def test_gerar_link_sem_migracao_009_avisa(monkeypatch):
    conn = _Conn(tabela_token=False)
    dono = _client(monkeypatch, conn,
                   {"logado": True, "proprietario_id": "prop-1"})
    resp = dono.post("/api/contratos/c1/link-inquilino", json={})
    assert resp.status_code == 503
    assert "009" in resp.get_json()["erro"]
