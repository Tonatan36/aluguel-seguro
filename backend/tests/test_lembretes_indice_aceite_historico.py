"""Itens 1, 2, 4 e 5 — sem rede e sem Neon (mocks).

1) Lembretes: e-mail só com provedor; sem provedor, fila WhatsApp.
2) Reajuste por índice oficial (BCB mockado), só com confirmação.
4) Aceite no app com hash, sem substituir o gov.br.
5) Histórico do inquilino só para o proprietário dono.
"""
from datetime import date, timedelta

import pytest

import indices
import lembretes
import core
import server
from aceite import hash_contrato, mascarar_cpf, validar_aceite
from dossie import gerar_pdf_dossie
from historico import resumo_manutencoes, resumo_pagamentos
from indices import acumulado_12_meses, buscar_indice
from lembretes import decidir_canal, enviar_email, link_whatsapp, tipo_lembrete

HOJE = date(2026, 12, 14)


# --- 1) Lembretes: regras puras -------------------------------------------

def test_tipo_lembrete_janelas():
    assert tipo_lembrete(HOJE + timedelta(days=3), "pendente", HOJE) == "3_dias_antes"
    assert tipo_lembrete(HOJE, "pendente", HOJE) == "vencimento"
    assert tipo_lembrete(HOJE - timedelta(days=2), "atrasado", HOJE) == "atraso"
    assert tipo_lembrete(HOJE + timedelta(days=10), "pendente", HOJE) is None
    assert tipo_lembrete(HOJE, "pago", HOJE) is None


def test_sem_provedor_nao_envia_email_nem_chama_rede():
    chamadas = []

    def post_fake(*a, **k):
        chamadas.append((a, k))
        raise AssertionError("não deveria chamar a rede")

    ok, detalhe = enviar_email("inq@exemplo.com", "Inquilino",
                               "Assunto", "Texto", env={}, post=post_fake)
    assert (ok, detalhe) == (False, "sem_provedor")
    assert chamadas == []
    # Sem provedor: fila WhatsApp se houver telefone; senão sem contato.
    assert decidir_canal("inq@exemplo.com", "(83) 98712-5580", env={}) == (
        "whatsapp", "aguardando_whatsapp")
    assert decidir_canal("inq@exemplo.com", None, env={}) == (
        "nenhum", "sem_contato")
    assert link_whatsapp("(83) 98712-5580", "Olá!").startswith(
        "https://wa.me/5583987125580?text=")


class _Resp:
    def __init__(self, status):
        self.status_code = status


def test_email_brevo_e_resend_com_mock():
    chamadas = []

    def post_ok(url, **k):
        chamadas.append((url, k))
        return _Resp(201)

    env_brevo = {"BREVO_API_KEY": "chave-teste", "EMAIL_FROM": "app@exemplo.com"}
    ok, detalhe = enviar_email("inq@exemplo.com", "Inquilino", "Oi",
                               "Texto", env=env_brevo, post=post_ok)
    assert (ok, detalhe) == (True, "brevo")
    assert chamadas[0][0] == "https://api.brevo.com/v3/smtp/email"
    assert chamadas[0][1]["json"]["to"][0]["email"] == "inq@exemplo.com"

    env_resend = {"RESEND_API_KEY": "chave-teste",
                  "EMAIL_FROM": "Aluguel Seguro <app@exemplo.com>"}
    ok, detalhe = enviar_email("inq@exemplo.com", "Inquilino", "Oi",
                               "Texto", env=env_resend, post=post_ok)
    assert (ok, detalhe) == (True, "resend")
    assert chamadas[1][0] == "https://api.resend.com/emails"

    ok, detalhe = enviar_email("inq@exemplo.com", "Inquilino", "Oi", "Texto",
                               env=env_brevo, post=lambda *a, **k: _Resp(401))
    assert ok is False and "401" in detalhe


# --- 1) Job com conexão falsa ----------------------------------------------

class _CursorJob:
    def __init__(self, dono):
        self.dono = dono
        self._rows = []
        self._one = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=None):
        self.dono.sqls.append((sql, args))
        low = sql.lower()
        self._rows, self._one = [], None
        if "information_schema" in low:
            self._one = {"?column?": 1} if self.dono.tabela else None
        elif "update pagamentos set status='atrasado'" in low:
            self._rows = []
        elif "from pagamentos p join contratos" in low:
            self._rows = self.dono.pagamentos
        elif "insert into lembretes_cobranca" in low:
            chave = (args[0], args[4])
            if chave in self.dono.lembretes:
                self._one = None
            else:
                self.dono.lembretes.add(chave)
                self._one = {"id": "lem-1"}

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._rows


class _ConnJob:
    def __init__(self, pagamentos, tabela=True):
        self.pagamentos = pagamentos
        self.tabela = tabela
        self.sqls = []
        self.lembretes = set()
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self, cursor_factory=None):
        return _CursorJob(self)

    def commit(self):
        self.committed = True


def _pagamento(vencimento, email="inq@exemplo.com", telefone="(83) 98712-5580"):
    return {"id": "pag-1", "contrato_id": "c1", "vencimento": vencimento,
            "valor": 1500, "status": "pendente", "proprietario_id": "prop-1",
            "inquilino_id": "inq-1", "inquilino_nome": "Inquilino Teste",
            "inquilino_email": email, "inquilino_telefone": telefone}


def test_job_sem_provedor_gera_fila_whatsapp_e_timeline(monkeypatch):
    for var in ("BREVO_API_KEY", "RESEND_API_KEY", "EMAIL_FROM", "CRON_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    conn = _ConnJob([_pagamento(date.today() + timedelta(days=3))])
    monkeypatch.setattr(core, "get_conn", lambda: conn)
    client = server.app.test_client()
    resp = client.post("/api/jobs/lembretes")
    assert resp.status_code == 200
    dados = resp.get_json()["lembretes"]
    assert dados["gerados"] == 1
    assert dados["aguardando_whatsapp"] == 1
    assert dados["enviados_email"] == 0
    assert dados["email_configurado"] is False
    timeline = [a for sql, a in conn.sqls if "eventos_timeline" in sql]
    assert timeline and "aguardando envio pelo WhatsApp" in timeline[0][1]
    # Rodar de novo não duplica (chave única pagamento+tipo).
    resp2 = client.post("/api/jobs/lembretes")
    assert resp2.get_json()["lembretes"]["gerados"] == 0


def test_job_com_provedor_envia_email(monkeypatch):
    monkeypatch.delenv("CRON_TOKEN", raising=False)
    monkeypatch.setenv("BREVO_API_KEY", "chave-teste")
    monkeypatch.setenv("EMAIL_FROM", "app@exemplo.com")
    enviados = []
    monkeypatch.setattr(
        core, "enviar_email",
        lambda *a, **k: enviados.append(a) or (True, "brevo"))
    conn = _ConnJob([_pagamento(date.today())])
    monkeypatch.setattr(core, "get_conn", lambda: conn)
    resp = server.app.test_client().post("/api/jobs/atualizar-atrasos")
    dados = resp.get_json()["lembretes"]
    assert dados["enviados_email"] == 1 and len(enviados) == 1
    timeline = [a for sql, a in conn.sqls if "eventos_timeline" in sql]
    assert "e-mail enviado" in timeline[0][1]


def test_job_sem_migracao_nao_quebra(monkeypatch):
    monkeypatch.delenv("CRON_TOKEN", raising=False)
    conn = _ConnJob([], tabela=False)
    monkeypatch.setattr(core, "get_conn", lambda: conn)
    resp = server.app.test_client().post("/api/jobs/lembretes")
    assert resp.status_code == 200
    assert resp.get_json()["lembretes"]["migracao_pendente"] is True


# --- 2) Índice oficial -------------------------------------------------------

def test_acumulado_12_meses_composto():
    meses = [(date(2026, m, 1), 1.0) for m in range(1, 13)]
    assert acumulado_12_meses(meses) == pytest.approx(12.6825, abs=0.001)


def _get_bcb_fake(url, **k):
    assert "bcdata.sgs.433" in url

    class Resp:
        status_code = 200

        def json(self):
            return [{"data": f"01/{m:02d}/2026", "valor": "0.50"}
                    for m in range(1, 13)]
    return Resp()


def test_buscar_indice_com_mock_bcb():
    dados = buscar_indice("IPCA", get=_get_bcb_fake, hoje=HOJE,
                          usar_cache=False)
    assert dados["percentual_acumulado"] == pytest.approx(6.1678, abs=0.001)
    assert dados["periodo_inicio"] == "2026-01-01"
    assert dados["periodo_fim"] == "2026-12-01"
    assert "Banco Central" in dados["fonte"] and "433" in dados["fonte"]
    with pytest.raises(RuntimeError, match="manualmente"):
        buscar_indice("IGP-M", get=lambda *a, **k: (_ for _ in ()).throw(
            ConnectionError("sem rede")), usar_cache=False)
    with pytest.raises(ValueError, match="manualmente"):
        buscar_indice("INCC", get=_get_bcb_fake, usar_cache=False)


class _CursorContrato:
    def __init__(self, dono):
        self.dono = dono

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=None):
        self.dono.sqls.append((sql, args))
        self._sql = sql.lower()

    def fetchone(self):
        if "from contratos" in self._sql:
            return {"id": "c1", "valor": 1500, "proprietario_id": "prop-1",
                    "indice_reajuste": "IPCA", "inquilino_id": "inq-1",
                    "imovel_id": "im-1", "inicio": "2025-12-01",
                    "fim": "2027-12-01", "status": "rascunho"}
        if "from proprietarios" in self._sql:
            return {"id": "prop-1", "nome": "Proprietário Teste",
                    "cpf_cnpj": "123.456.789-09"}
        if "from inquilinos" in self._sql:
            return {"id": "inq-1", "nome": "Inquilino Teste",
                    "cpf": "987.654.321-00"}
        if "information_schema" in self._sql:
            return {"?column?": 1} if self.dono.tabela else None
        if "insert into aceites_contrato" in self._sql:
            return {"id": "ace-1", "aceito_em": "2026-12-14"}
        if "from aceites_contrato" in self._sql:
            return None
        return None

    def fetchall(self):
        return []


class _ConnContrato:
    def __init__(self, tabela=True):
        self.tabela = tabela
        self.sqls = []
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self, cursor_factory=None):
        return _CursorContrato(self)

    def commit(self):
        self.committed = True


def _client(monkeypatch, conn, sessao):
    monkeypatch.setenv("APP_PASSWORD", "senha-admin-teste")
    monkeypatch.setattr(core, "get_conn", lambda: conn)
    client = server.app.test_client()
    with client.session_transaction() as sess:
        sess.update(sessao)
    return client


def test_previa_indice_nao_aplica_e_aplicar_exige_confirmacao(monkeypatch):
    conn = _ConnContrato()
    monkeypatch.setattr(core, "buscar_indice", lambda indice: {
        "indice": "IPCA", "percentual_acumulado": 6.1678,
        "periodo_inicio": "2026-01-01", "periodo_fim": "2026-12-01",
        "meses": [], "fonte": "Banco Central do Brasil (SGS), série 433",
        "fonte_url": "https://api.bcb.gov.br/x", "consultado_em": "2026-12-14"})
    client = _client(monkeypatch, conn,
                     {"logado": True, "proprietario_id": "prop-1"})
    resp = client.get("/api/contratos/c1/reajuste/indice")
    assert resp.status_code == 200
    dados = resp.get_json()
    assert dados["aplicado"] is False
    assert dados["novo_valor"] == pytest.approx(1592.52, abs=0.01)
    assert not any("update contratos" in sql for sql, _ in conn.sqls)
    # Aplicar sem confirmado: 400 e nada muda.
    resp = client.post("/api/contratos/c1/reajuste",
                       json={"percentual": 6.1678, "aplicar": True})
    assert resp.status_code == 400
    assert not any("update contratos" in sql for sql, _ in conn.sqls)
    # Com confirmação: aplica e registra fonte na timeline.
    resp = client.post("/api/contratos/c1/reajuste", json={
        "usar_indice": True, "aplicar": True, "confirmado": True})
    assert resp.status_code == 200 and resp.get_json()["aplicado"] is True
    timeline = [a for sql, a in conn.sqls if "eventos_timeline" in sql]
    assert timeline and "Banco Central" in timeline[0][1]
    assert "confirmado pelo proprietário" in timeline[0][1]
    # Outro proprietário não vê prévia nem aplica.
    outro = _client(monkeypatch, conn,
                    {"logado": True, "proprietario_id": "prop-2"})
    assert outro.get("/api/contratos/c1/reajuste/indice").status_code == 403


# --- 4) Aceite no app --------------------------------------------------------

def test_aceite_regras_puras():
    assert mascarar_cpf("123.456.789-09") == "***.456.789-**"
    assert mascarar_cpf(None) is None
    contrato = {"id": "c1", "valor": 1500, "inicio": "2026-01-01"}
    assert hash_contrato(contrato) == hash_contrato(dict(contrato))
    assert hash_contrato(contrato) != hash_contrato(
        {**contrato, "valor": 1600})
    assert validar_aceite({"nome": "Ana", "aceito": True})[0] == "Ana"
    assert validar_aceite({"nome": "Ana"})[1] is not None
    assert validar_aceite({"aceito": True})[1] is not None


def test_aceite_proprietario_e_inquilino_registram(monkeypatch):
    conn = _ConnContrato()
    prop = _client(monkeypatch, conn,
                   {"logado": True, "proprietario_id": "prop-1"})
    resp = prop.post("/api/contratos/c1/aceite/proprietario",
                     json={"nome": "Proprietário Teste", "aceito": True},
                     headers={"X-Forwarded-For": "203.0.113.10"})
    assert resp.status_code == 201
    dados = resp.get_json()
    assert dados["cpf_mascarado"] == "***.456.789-**"
    assert "não substitui" in dados["aviso"]
    inserts = [a for sql, a in conn.sqls if "aceites_contrato" in sql
               and "insert" in sql]
    assert inserts and inserts[0][5] == "***.456.789-**"
    assert inserts[0][6] == "203.0.113.10"  # IP registrado
    timeline = [a for sql, a in conn.sqls if "eventos_timeline" in sql]
    assert timeline and "Aceite no app" in timeline[0][1]
    # Link só com o ID do contrato, sem token: 401 (migração 009).
    sem_token = _client(monkeypatch, conn, {})
    assert sem_token.post("/api/inquilino/c1/aceite", json={
        "nome": "Inquilino Teste", "aceito": True}).status_code == 401
    # Inquilino logado, sem marcar aceite: 400.
    inq = _client(monkeypatch, conn,
                  {"inquilino_logado": True, "inquilino_id": "inq-1"})
    assert inq.post("/api/inquilino/c1/aceite",
                    json={"nome": "Inquilino Teste"}).status_code == 400
    resp = inq.post("/api/inquilino/c1/aceite",
                    json={"nome": "Inquilino Teste", "aceito": True})
    assert resp.status_code == 201
    assert resp.get_json()["cpf_mascarado"] == "***.654.321-**"
    # Outro proprietário não registra aceite neste contrato.
    outro = _client(monkeypatch, conn,
                    {"logado": True, "proprietario_id": "prop-2"})
    assert outro.post("/api/contratos/c1/aceite/proprietario", json={
        "nome": "Outro", "aceito": True}).status_code == 403


def test_dossie_inclui_aceites():
    pdf = gerar_pdf_dossie(
        {"id": "c1", "valor": 1500, "status": "rascunho"},
        {"nome": "Proprietário"}, {"endereco": "Rua X"},
        {"nome": "Inquilino"}, [], [], [],
        aceites=[{"papel": "inquilino", "nome": "Inquilino",
                  "cpf_mascarado": "***.654.321-**", "ip": "203.0.113.10",
                  "hash_contrato": "abc123", "aceito_em": "2026-12-14"}])
    assert pdf.getvalue()[:4] == b"%PDF"


# --- 5) Histórico do inquilino ----------------------------------------------

def test_resumo_historico_puro():
    pagamentos = [
        {"valor": 1500, "vencimento": "2026-10-10", "status": "pago",
         "pago_em": "2026-10-09"},
        {"valor": 1500, "vencimento": "2026-11-10", "status": "pago",
         "pago_em": "2026-11-20"},
        {"valor": 1500, "vencimento": "2026-12-10", "status": "atrasado",
         "pago_em": None},
        {"valor": 1500, "vencimento": "2027-01-10", "status": "pendente",
         "pago_em": None},
    ]
    r = resumo_pagamentos(pagamentos, hoje=HOJE)
    assert r["pagos_em_dia"] == 1 and r["pagos_atrasados"] == 1
    assert r["percentual_em_dia"] == 50.0
    assert r["media_dias_atraso"] == 10 and r["maior_atraso_dias"] == 10
    assert r["vencidos_em_aberto"] == 1 and r["a_vencer"] == 1
    assert r["total_recebido"] == 3000 and r["total_em_aberto"] == 3000
    m = resumo_manutencoes([{"status": "aberto"}, {"status": "resolvido"},
                            {"status": "resolvido"}])
    assert m == {"total": 3, "aberto": 1, "em_andamento": 0, "resolvido": 2}


class _CursorHistorico:
    def __init__(self, dono):
        self.dono = dono

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, args=None):
        self.dono.sqls.append((sql, args))
        self._sql = sql.lower()
        self._args = args

    def fetchone(self):
        if "from inquilinos" in self._sql:
            return {"id": "inq-1", "nome": "Inquilino Teste",
                    "email": "inq@exemplo.com", "telefone": None,
                    "garantia_tipo": "caucao"}
        if "information_schema" in self._sql:
            return {"?column?": 1}
        return None

    def fetchall(self):
        if "from contratos" in self._sql:
            # Dono certo tem contrato; outro dono, nenhum.
            if self._args and self._args[-1] == "prop-2":
                return []
            return [{"id": "c1", "valor": 1500, "inicio": "2026-01-01",
                     "fim": "2027-01-01", "status": "assinado"}]
        if "from pagamentos" in self._sql:
            return [{"id": "p1", "contrato_id": "c1",
                     "vencimento": "2026-11-10", "valor": 1500,
                     "status": "pago", "pago_em": "2026-11-20",
                     "comprovante_hash": None}]
        if "from manutencoes" in self._sql:
            return [{"id": "m1", "contrato_id": "c1", "titulo": "Torneira",
                     "status": "aberto", "criado_em": "2026-12-01"}]
        if "from analises_inquilino" in self._sql:
            return [{"contrato_id": "c1",
                     "consulta_resultado": "com_restricao",
                     "decisao": "aceitar", "decisao_em": "2026-12-01",
                     "decisao_observacao": None, "caucao_valor": 3000}]
        return []


class _ConnHistorico:
    def __init__(self):
        self.sqls = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self, cursor_factory=None):
        return _CursorHistorico(self)

    def commit(self):
        pass


def test_historico_so_proprietario_dono(monkeypatch):
    conn = _ConnHistorico()
    dono = _client(monkeypatch, conn,
                   {"logado": True, "proprietario_id": "prop-1"})
    resp = dono.get("/api/inquilinos/inq-1/historico")
    assert resp.status_code == 200
    dados = resp.get_json()
    assert dados["resumo"]["pagos_atrasados"] == 1
    assert dados["pagamentos"][0]["dias_atraso"] == 10
    assert dados["manutencao_resumo"]["aberto"] == 1
    assert dados["analises"][0]["decisao"] == "aceitar"
    outro = _client(monkeypatch, conn,
                    {"logado": True, "proprietario_id": "prop-2"})
    assert outro.get("/api/inquilinos/inq-1/historico").status_code == 403
    inquilino = _client(monkeypatch, conn,
                        {"inquilino_logado": True, "inquilino_id": "inq-1"})
    assert inquilino.get(
        "/api/inquilinos/inq-1/historico").status_code in (401, 403)


def test_telas_novas_e_avisos_honestos():
    client = server.app.test_client()
    historico = client.get("/historico-inquilino.html")
    assert historico.status_code == 200
    assert "Só você, proprietário, vê esta tela" in historico.get_data(as_text=True)
    contratos = client.get("/contratos.html").get_data(as_text=True)
    assert "historico-inquilino.html?inquilino=" in contratos
    assert "Aceite no app (além do gov.br)" in contratos
    assert "Não substitui a assinatura no gov.br" in contratos
    painel = client.get("/dashboard.html").get_data(as_text=True)
    assert "Avisos para enviar" in painel
    assert "Buscar índice oficial" in painel
    assert "Nada é aplicado sem você confirmar" in painel
    area = client.get("/inquilino.html").get_data(as_text=True)
    assert "Aceite no app" in area
    assert "Não substitui a assinatura no gov.br" in area
