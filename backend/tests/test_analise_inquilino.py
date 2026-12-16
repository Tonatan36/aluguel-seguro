"""Análise do inquilino: sem consulta paga, sem score, decisão do dono.

Regra de produto: se o inquilino tiver restrição, o proprietário decide
aceitar ou não. Sem banco/Neon: regras puras + rotas com conexão falsa.
"""
from datetime import date

import pytest

import core
import server
from analise import normalizar_analise, resumo_risco
from dossie import gerar_pdf_dossie


def test_resumo_renda_garantia_restricao_sem_score():
    pontos = resumo_risco({
        "renda_mensal": 4500, "garantia_tipo": "caucao", "caucao_valor": 3000,
        "consulta_resultado": "com_restricao",
        "documentos_recebidos": ["comprovante_renda"],
        "decisao": "aceitar_caucao_maior",
    }, valor_aluguel=1500)
    texto = " ".join(pontos)
    assert "3.0x o aluguel" in texto
    assert "caução de R$ 3.000,00" in texto
    assert "você pode aceitar, pedir caução maior ou recusar" in texto
    assert "Aceitar com caução maior" in texto
    assert "score" not in texto.lower()


def test_resumo_sem_dados_nao_inventa():
    texto = " ".join(resumo_risco({}, valor_aluguel=1500))
    assert "Renda ainda não informada" in texto
    assert "não consulta" in texto and "Serasa" in texto
    assert "Decisão do proprietário ainda não registrada" in texto


def test_normalizar_exige_autorizacao_para_consulta_externa():
    with pytest.raises(ValueError, match="autorizou"):
        normalizar_analise({"consulta_resultado": "com_restricao"})
    ok = normalizar_analise({
        "autorizacao_consulta": True, "consulta_resultado": "com_restricao",
        "decisao": "aceitar",  # restrição não bloqueia: dono decide
    }, hoje=date(2026, 12, 14))
    assert ok["decisao"] == "aceitar"


def test_normalizar_caucao_maior_exige_valor_e_documentos_validos():
    with pytest.raises(ValueError, match="caução"):
        normalizar_analise({"decisao": "aceitar_caucao_maior"})
    with pytest.raises(ValueError, match="Documento"):
        normalizar_analise({"documentos_recebidos": ["inventado"]})
    with pytest.raises(ValueError, match="futuro"):
        normalizar_analise({"consulta_data": "2999-01-01"},
                           hoje=date(2026, 12, 14))


class _CursorFalso:
    def __init__(self, dono):
        self.dono = dono

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, args=None):
        self.dono.sqls.append((sql, args))
        self._sql = sql.lower()

    def fetchone(self):
        sql = self._sql
        if "information_schema" in sql:
            return {"?column?": 1} if self.dono.tabela else None
        if "from contratos" in sql:
            return {"id": "c1", "proprietario_id": "prop-1",
                    "inquilino_id": "inq-1", "valor": 1500, "status": "rascunho"}
        if "from inquilinos" in sql:
            return {"id": "inq-1", "nome": "Inquilino Teste",
                    "renda_mensal": 4500, "profissao": "Vendedor",
                    "garantia_tipo": "caucao", "garantia_detalhe": None}
        if "insert into analises_inquilino" in sql:
            return {"id": "a1", "contrato_id": "c1", "decisao": "aceitar"}
        if "from analises_inquilino" in sql:
            return None
        return None


class _ConnFalsa:
    def __init__(self, tabela=True):
        self.tabela = tabela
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


def _client(monkeypatch, conn, sessao):
    monkeypatch.setenv("APP_PASSWORD", "senha-admin-teste")
    monkeypatch.setattr(core, "get_conn", lambda: conn)
    client = server.app.test_client()
    with client.session_transaction() as sess:
        sess.update(sessao)
    return client


def test_salvar_decisao_com_restricao_registra_timeline(monkeypatch):
    conn = _ConnFalsa()
    client = _client(monkeypatch, conn,
                     {"logado": True, "proprietario_id": "prop-1"})
    resp = client.post("/api/contratos/c1/analise-inquilino", json={
        "autorizacao_consulta": True, "renda_mensal": 4500,
        "garantia_tipo": "caucao", "caucao_valor": 3000,
        "documentos_recebidos": ["comprovante_renda"],
        "consulta_resultado": "com_restricao", "decisao": "aceitar",
    })
    assert resp.status_code == 200
    assert resp.get_json()["ok"] is True
    timeline = [args for sql, args in conn.sqls
                if "eventos_timeline" in sql]
    assert timeline and "decisão do proprietário: Aceitar" in timeline[0][1]
    assert "restrição" in timeline[0][1]
    assert conn.committed


def test_outro_proprietario_e_inquilino_nao_acessam(monkeypatch):
    conn = _ConnFalsa()
    outro = _client(monkeypatch, conn,
                    {"logado": True, "proprietario_id": "prop-2"})
    assert outro.get("/api/contratos/c1/analise-inquilino").status_code == 403
    inquilino = _client(monkeypatch, conn,
                        {"inquilino_logado": True, "inquilino_id": "inq-1"})
    assert inquilino.get("/api/contratos/c1/analise-inquilino").status_code in (401, 403)
    assert inquilino.post("/api/contratos/c1/analise-inquilino",
                          json={}).status_code in (401, 403)


def test_sem_migracao_avisa_sem_salvar(monkeypatch):
    conn = _ConnFalsa(tabela=False)
    client = _client(monkeypatch, conn,
                     {"logado": True, "proprietario_id": "prop-1"})
    resp = client.get("/api/contratos/c1/analise-inquilino")
    assert resp.status_code == 200
    assert resp.get_json()["migracao_pendente"] is True
    resp = client.post("/api/contratos/c1/analise-inquilino", json={})
    assert resp.status_code == 500
    assert "migração 007" in resp.get_json()["erro"]


def test_tela_e_botao_em_contratos():
    client = server.app.test_client()
    resp = client.get("/analise-inquilino.html")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "não consulta Serasa" in html
    assert "quem decide é você" in html
    assert "Aceitar com caução maior" in html
    contratos = client.get("/contratos.html").get_data(as_text=True)
    assert "analise-inquilino.html?contrato=" in contratos
    assert "Análise do inquilino" in contratos


def test_dossie_inclui_analise_e_decisao():
    pdf = gerar_pdf_dossie(
        {"id": "c1", "valor": 1500, "status": "rascunho"},
        {"nome": "Proprietário"}, {"endereco": "Rua X"},
        {"nome": "Inquilino", "garantia_tipo": "caucao"},
        [], [], [],
        analise={"autorizacao_consulta": True,
                 "consulta_resultado": "com_restricao",
                 "renda_mensal": 4500, "garantia_tipo": "caucao",
                 "caucao_valor": 3000, "decisao": "aceitar",
                 "documentos_recebidos": ["comprovante_renda"]},
    )
    assert pdf.getvalue()[:4] == b"%PDF"
