"""Assinatura/mensalidade por Pix direto — sem banco, sem Pix real."""
from datetime import date, timedelta

import assinatura
import server


def setup_function():
    server._rate_limit_limpar()


def test_planos_e_limites():
    # Planos aprovados em 15/12: sem plano grátis permanente.
    assert "gratis" not in assinatura.PLANOS
    assert assinatura.PLANOS["essencial"] == {
        "nome": "Essencial", "preco": 39.90, "limite_imoveis": 3}
    assert assinatura.PLANOS["profissional"] == {
        "nome": "Profissional", "preco": 69.0, "limite_imoveis": 10}
    assert assinatura.PLANOS["premium"] == {
        "nome": "Premium", "preco": 119.0, "limite_imoveis": 20}


def test_teste_valido_e_vencido_bloqueio_leve():
    hoje = date(2026, 12, 14)
    estado = assinatura.estado_assinatura(
        {"plano": "essencial", "assinatura_status": "teste",
         "teste_ate": hoje + timedelta(days=10)}, hoje=hoje)
    assert estado["plano_efetivo"] == "essencial"
    assert estado["limite_imoveis"] == 3
    assert estado["dias_teste_restantes"] == 10
    assert estado["bloqueio_leve"] is False
    vencido = assinatura.estado_assinatura(
        {"plano": "essencial", "assinatura_status": "teste",
         "teste_ate": hoje - timedelta(days=1)}, hoje=hoje)
    # Sem plano grátis permanente: teste vencido = bloqueio leve, sem
    # apagar dados (vê tudo, Pix do inquilino funciona).
    assert vencido["plano_efetivo"] == "essencial"
    assert vencido["status_efetivo"] == "teste_vencido"
    assert vencido["bloqueio_leve"] is True
    pode, mensagem = assinatura.pode_cadastrar_imovel(vencido, 0)
    assert pode is False and "teste grátis acabou" in mensagem
    assert assinatura.pode_cadastrar_contrato(vencido)[0] is False
    # Conta antiga "gratis" ativa sem vencimento também não fica grátis
    # para sempre: cai no Essencial com bloqueio leve até assinar.
    legado = assinatura.estado_assinatura(
        {"plano": "gratis", "assinatura_status": "ativo"}, hoje=hoje)
    assert legado["plano_efetivo"] == "essencial"
    assert legado["bloqueio_leve"] is True


def test_sem_linha_nao_bloqueia():
    estado = assinatura.estado_assinatura(None, hoje=date(2026, 12, 14))
    assert estado["status_efetivo"] == "teste"
    assert estado["bloqueio_leve"] is False


def test_limite_e_bloqueio_leve():
    essencial = assinatura.estado_assinatura(
        {"plano": "essencial", "assinatura_status": "ativo",
         "proximo_vencimento": date(2027, 1, 14)})
    pode, mensagem = assinatura.pode_cadastrar_imovel(essencial, 3)
    assert pode is False and "upgrade" in mensagem
    assert assinatura.pode_cadastrar_imovel(essencial, 2)[0] is True
    inadimplente = assinatura.estado_assinatura(
        {"plano": "essencial", "assinatura_status": "inadimplente"})
    assert inadimplente["bloqueio_leve"] is True
    assert assinatura.pode_cadastrar_imovel(inadimplente, 0)[0] is False
    assert assinatura.pode_cadastrar_contrato(inadimplente)[0] is False
    # Ativo com vencimento passado vira inadimplente efetivo.
    hoje = date(2026, 12, 14)
    vencido = assinatura.estado_assinatura(
        {"plano": "essencial", "assinatura_status": "ativo",
         "proximo_vencimento": hoje - timedelta(days=1)}, hoje=hoje)
    assert vencido["status_efetivo"] == "inadimplente"


def test_renovacao_soma_30_dias():
    hoje = date(2026, 12, 14)
    assert assinatura.proximo_vencimento_apos_pagamento(None, hoje=hoje) == hoje + timedelta(days=30)
    futuro = hoje + timedelta(days=10)
    assert assinatura.proximo_vencimento_apos_pagamento(futuro, hoje=hoje) == futuro + timedelta(days=30)
    passado = hoje - timedelta(days=5)
    assert assinatura.proximo_vencimento_apos_pagamento(passado, hoje=hoje) == hoje + timedelta(days=30)


def test_txid_assinatura_formato():
    txid = assinatura.gerar_txid_assinatura("12345678-aaaa-bbbb", aleatorio="deadbeef")
    assert txid.isalnum() and len(txid) <= 25 and txid.startswith("ASSIN")


def test_pix_config_sem_variaveis(monkeypatch):
    for nome in ("ASSINATURA_CHAVE_PIX", "ASSINATURA_NOME", "ASSINATURA_CIDADE"):
        monkeypatch.delenv(nome, raising=False)
    assert server._pix_assinatura_config() is None
    # Incompleta também não ativa.
    monkeypatch.setenv("ASSINATURA_CHAVE_PIX", "chave-de-teste")
    assert server._pix_assinatura_config() is None
    monkeypatch.setenv("ASSINATURA_NOME", "Recebedor Teste")
    monkeypatch.setenv("ASSINATURA_CIDADE", "Joao Pessoa")
    config = server._pix_assinatura_config()
    assert config["nome"] == "Recebedor Teste"
    copia = server._copia_e_cola_assinatura(
        {"plano_pendente": "essencial", "assinatura_txid": "ASSINTESTE123"})
    assert copia and "39.90" in copia and "ASSINTESTE123" in copia


def test_assinatura_sem_conta_401_e_admin_403_para_proprietario():
    client = server.app.test_client()
    assert client.get("/api/assinatura").status_code == 401
    assert client.post("/api/assinatura/assinar", json={"plano": "essencial"}).status_code == 401
    with client.session_transaction() as sess:
        sess["logado"] = True
        sess["proprietario_id"] = "prop-1"
    assert client.get("/api/admin/assinaturas/pendentes").status_code == 403
    assert client.post("/api/admin/assinaturas/prop-1/confirmar").status_code == 403


def test_pagina_assinatura_servida():
    client = server.app.test_client()
    resp = client.get("/assinatura.html")
    assert resp.status_code == 200
    assert "Minha assinatura" in resp.get_data(as_text=True)


def test_admin_sem_conta_propria_ve_assinatura_sem_assinar():
    """Login legado APP_PASSWORD (logado, sem proprietario_id): vê a tela
    com orientação clara, mas não assina por nenhum proprietário."""
    client = server.app.test_client()
    with client.session_transaction() as sess:
        sess["logado"] = True
        sess.pop("proprietario_id", None)
    resp = client.get("/api/assinatura")
    assert resp.status_code == 200
    dados = resp.get_json()
    assert dados["admin"] is True
    assert dados["assinatura"] is None
    assert "administrador" in dados["aviso"]
    assert "e-mail e a senha" in dados["aviso"]
    assert dados["planos"]
    assinar = client.post("/api/assinatura/assinar", json={"plano": "essencial"})
    assert assinar.status_code == 403
    assert "administrador" in assinar.get_json()["erro"]
