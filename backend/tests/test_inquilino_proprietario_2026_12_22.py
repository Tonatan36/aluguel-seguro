"""Segurança 22/12 (2): inquilino amarrado ao proprietário (010).

Falha que ficou do PR #1: cadastrar inquilino não gravava o dono
(órfão) e o e-mail único global deixava um proprietário reservar o
e-mail do inquilino de outro (409 para o dono legítimo depois).
Banco simulado com estado, sem Neon/contas reais.
"""
import pytest
from werkzeug.security import generate_password_hash

import core
import server


class _Cursor:
    def __init__(self, conn):
        self.conn = conn
        self._sql = ""
        self._args = None
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=None):
        self.conn.sqls.append((sql, args))
        self._sql = " ".join(sql.lower().split())
        self._args = args
        self._rows = []
        s, db = self._sql, self.conn
        if "information_schema.columns" in s:
            self._rows = [{"?column?": 1}] if db.tem_coluna else []
        elif s.startswith("insert into inquilinos"):
            inq = {"id": f"inq-{len(db.inquilinos) + 1}", "nome": args[0],
                   "email": args[1], "telefone": args[2], "cpf": args[3],
                   "renda_mensal": args[8], "garantia_tipo": args[9],
                   "senha_hash": None, "criado_em": "2026-12-22",
                   "proprietario_id": args[-1] if "proprietario_id" in s else None}
            db.inquilinos.append(inq)
            self._rows = [{"id": inq["id"], "criado_em": inq["criado_em"]}]
        elif "from inquilinos where lower(email)" in s and "senha_hash" in s:
            self._rows = [dict(i) for i in db.inquilinos
                          if (i["email"] or "").lower() == args[0]]
        elif "from inquilinos where lower(email)" in s:
            achados = [i for i in db.inquilinos
                       if (i["email"] or "").lower() == (args[0] or "").lower()]
            if "and proprietario_id=%s" in s:
                achados = [i for i in achados
                           if i["proprietario_id"] == args[-1]]
            if "id<>%s" in s:
                achados = [i for i in achados if i["id"] != args[1]]
            self._rows = [{"id": i["id"]} for i in achados]
        elif "from inquilinos where proprietario_id=%s" in s:
            dono = args[0]
            self._rows = [dict(i) for i in db.inquilinos
                          if i["proprietario_id"] == dono
                          or any(c["inquilino_id"] == i["id"]
                                 and c["proprietario_id"] == dono
                                 for c in db.contratos)]
        elif "from inquilinos where id=%s" in s:
            self._rows = [dict(i) for i in db.inquilinos if i["id"] == args[0]]
        elif "select proprietario_id from imoveis" in s:
            dono = db.imoveis.get(args[0])
            self._rows = [{"proprietario_id": dono}] if dono else []
        elif "from contratos where inquilino_id=%s and proprietario_id<>%s" in s:
            self._rows = [{"?column?": 1}] if any(
                c["inquilino_id"] == args[0] and c["proprietario_id"] != args[1]
                for c in db.contratos) else []
        elif "from contratos where inquilino_id=%s and proprietario_id=%s" in s:
            self._rows = [{"?column?": 1}] if any(
                c["inquilino_id"] == args[0] and c["proprietario_id"] == args[1]
                for c in db.contratos) else []
        elif s.startswith("update inquilinos set proprietario_id=%s"):
            for i in db.inquilinos:
                if i["id"] == args[1] and i["proprietario_id"] is None:
                    i["proprietario_id"] = args[0]
        elif s.startswith("update inquilinos set email=%s"):
            for i in db.inquilinos:
                if i["id"] == args[-1]:
                    i["email"], i["senha_hash"] = args[0], args[1]
                    if "coalesce(proprietario_id" in s:
                        i["proprietario_id"] = i["proprietario_id"] or args[2]
        elif s.startswith("insert into contratos"):
            db.contratos.append({"inquilino_id": args[1],
                                 "proprietario_id": args[2]})
            self._rows = [{"id": "contrato-1", "criado_em": "2026-12-22"}]

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class _Conn:
    def __init__(self, tem_coluna=True):
        self.tem_coluna = tem_coluna
        self.sqls = []
        self.inquilinos = []
        self.contratos = []
        self.imoveis = {"im-1": "prop-1", "im-2": "prop-2"}
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self, cursor_factory=None):
        return _Cursor(self)

    def commit(self):
        self.committed = True

    def seed(self, id, email, dono, senha=None):
        self.inquilinos.append({
            "id": id, "nome": f"Inquilino {id}", "email": email,
            "telefone": None, "cpf": None, "renda_mensal": None,
            "garantia_tipo": None, "criado_em": "2026-12-22",
            "proprietario_id": dono,
            "senha_hash": generate_password_hash(senha) if senha else None})


@pytest.fixture(autouse=True)
def _limpar_rate_limit():
    server._rate_limit_limpar()
    yield
    server._rate_limit_limpar()


def _client(monkeypatch, conn, prop="prop-1"):
    monkeypatch.setenv("APP_PASSWORD", "senha-admin-teste")
    monkeypatch.setattr(core, "get_conn", lambda: conn)
    monkeypatch.setattr(server._contratos, "_bloqueio_cadastro",
                        lambda cur, pid, tipo: None)
    client = server.app.test_client()
    with client.session_transaction() as sess:
        sess.update({"logado": True, "proprietario_id": prop})
    return client


def test_criacao_amarra_ao_dono_da_sessao(monkeypatch):
    conn = _Conn()
    resp = _client(monkeypatch, conn).post("/api/inquilinos", json={
        "nome": "Maria", "email": "maria@exemplo.com"})
    assert resp.status_code == 201
    assert conn.inquilinos[0]["proprietario_id"] == "prop-1"


def test_mesmo_email_outro_dono_nao_bloqueia_mas_mesmo_dono_409(monkeypatch):
    conn = _Conn()
    conn.seed("inq-a", "maria@exemplo.com", "prop-1")
    outro = _client(monkeypatch, conn, prop="prop-2")
    resp = outro.post("/api/inquilinos", json={
        "nome": "Maria Outra", "email": "MARIA@exemplo.com"})
    assert resp.status_code == 201  # não reservou/bloqueou o outro dono
    assert conn.inquilinos[-1]["proprietario_id"] == "prop-2"
    dono = _client(monkeypatch, conn, prop="prop-1")
    resp = dono.post("/api/inquilinos", json={
        "nome": "Maria De Novo", "email": "maria@exemplo.com"})
    assert resp.status_code == 409
    assert len(conn.inquilinos) == 2  # duplicado do mesmo dono não gravou


def test_lista_nao_mostra_inquilino_de_outro_dono(monkeypatch):
    conn = _Conn()
    conn.seed("inq-a", "a@exemplo.com", "prop-1")
    conn.seed("inq-b", "b@exemplo.com", "prop-2")
    resp = _client(monkeypatch, conn, prop="prop-2").get("/api/inquilinos")
    ids = [i["id"] for i in resp.get_json()]
    assert ids == ["inq-b"]  # o do prop-1, sem contrato, não aparece
    resp = _client(monkeypatch, conn, prop="prop-1").get("/api/inquilinos")
    assert [i["id"] for i in resp.get_json()] == ["inq-a"]


def test_sem_migracao_010_dono_recebe_503_sem_criar_orfao(monkeypatch):
    conn = _Conn(tem_coluna=False)
    resp = _client(monkeypatch, conn).post("/api/inquilinos", json={
        "nome": "Maria", "email": "maria@exemplo.com"})
    assert resp.status_code == 503
    assert resp.get_json()["migracao_pendente"] == "010"
    assert conn.inquilinos == []


def test_contrato_com_inquilino_de_outro_dono_403(monkeypatch):
    # Mesmo sem contrato prévio: o vínculo da 010 já bloqueia.
    conn = _Conn()
    conn.seed("inq-a", "a@exemplo.com", "prop-1")
    resp = _client(monkeypatch, conn, prop="prop-2").post("/api/contratos", json={
        "imovel_id": "im-2", "inquilino_id": "inq-a", "valor": 1500,
        "inicio": "2027-01-01", "fim": "2028-01-01"})
    assert resp.status_code == 403
    assert conn.contratos == []


def test_novo_aluguel_dono_e_orfao_antigo_amarrado(monkeypatch):
    conn = _Conn()
    conn.seed("inq-a", "a@exemplo.com", "prop-1")
    dono = _client(monkeypatch, conn, prop="prop-1")
    resp = dono.post("/api/contratos", json={
        "imovel_id": "im-1", "inquilino_id": "inq-a", "valor": 1500,
        "inicio": "2027-01-01", "fim": "2028-01-01"})
    assert resp.status_code == 201
    # Órfão antigo (sem dono) entra e fica amarrado a quem contratou.
    conn.seed("inq-orfa", "orfa@exemplo.com", None)
    resp = dono.post("/api/contratos", json={
        "imovel_id": "im-1", "inquilino_id": "inq-orfa", "valor": 1200,
        "inicio": "2027-01-01", "fim": "2028-01-01"})
    assert resp.status_code == 201
    orfa = [i for i in conn.inquilinos if i["id"] == "inq-orfa"][0]
    assert orfa["proprietario_id"] == "prop-1"


def test_login_mesmo_email_donos_diferentes_senha_decide(monkeypatch):
    conn = _Conn()
    conn.seed("inq-a", "maria@exemplo.com", "prop-1", senha="senha-a-123")
    conn.seed("inq-b", "maria@exemplo.com", "prop-2", senha="senha-b-456")
    monkeypatch.setenv("APP_PASSWORD", "senha-admin-teste")
    monkeypatch.setattr(core, "get_conn", lambda: conn)
    client = server.app.test_client()
    resp = client.post("/api/inquilino/login", json={
        "email": "maria@exemplo.com", "senha": "senha-b-456"})
    assert resp.status_code == 200
    with client.session_transaction() as sess:
        assert sess["inquilino_id"] == "inq-b"
    resp = client.post("/api/inquilino/login", json={
        "email": "maria@exemplo.com", "senha": "errada-123"})
    assert resp.status_code == 401


def test_definir_acesso_outro_dono_403_e_dono_sem_contrato_ok(monkeypatch):
    conn = _Conn()
    conn.seed("inq-a", "a@exemplo.com", "prop-1")
    conn.seed("inq-b", "maria@exemplo.com", "prop-2")
    outro = _client(monkeypatch, conn, prop="prop-2")
    resp = outro.post("/api/inquilinos/inq-a/acesso", json={
        "email": "novo@exemplo.com", "senha": "inicial-123"})
    assert resp.status_code == 403
    # Dono define acesso antes do contrato; e-mail igual ao inquilino
    # de outro dono não bloqueia (único por proprietário).
    dono = _client(monkeypatch, conn, prop="prop-1")
    resp = dono.post("/api/inquilinos/inq-a/acesso", json={
        "email": "maria@exemplo.com", "senha": "inicial-123"})
    assert resp.status_code == 200
    inq_a = [i for i in conn.inquilinos if i["id"] == "inq-a"][0]
    assert inq_a["email"] == "maria@exemplo.com" and inq_a["senha_hash"]
