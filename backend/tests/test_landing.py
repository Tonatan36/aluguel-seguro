"""Página inicial de vendas (landing), Termos e Privacidade — sem banco."""
import server


def test_raiz_sem_login_mostra_landing():
    client = server.app.test_client()
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Receba seu aluguel direto no Pix, sem taxa" in html
    assert "Testar 30 dias grátis, sem cartão" in html
    assert 'href="/cadastro.html"' in html
    assert 'href="/login.html"' in html
    assert 'href="/login-inquilino.html"' in html
    # Benefícios e planos do desenho aprovado.
    for trecho in ("gov.br", "Pix direto, sem taxa", "Vistoria com fotos",
                   "Login do inquilino", "Alertas de vencimento", "Dossiê completo",
                   "R$ 39,90", "R$ 69", "R$ 119", "Até 3 imóveis",
                   "Até 10 imóveis", "Até 20 imóveis",
                   "30 dias de teste grátis", "Pix direto"):
        assert trecho in html
    # Sem menções internas na página pública.
    for interno in ("Neon", "Render", ".env", "backend"):
        assert interno not in html


def test_raiz_proprietario_logado_vai_ao_painel():
    client = server.app.test_client()
    with client.session_transaction() as sess:
        sess["logado"] = True
        sess["proprietario_id"] = "prop-1"
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Como está seu aluguel" in resp.get_data(as_text=True)


def test_raiz_inquilino_logado_vai_a_area_dele():
    client = server.app.test_client()
    with client.session_transaction() as sess:
        sess["inquilino_logado"] = True
        sess["inquilino_id"] = "inq-1"
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "Receba seu aluguel direto no Pix" not in html


def test_termos_e_privacidade_publicos():
    client = server.app.test_client()
    termos = client.get("/termos.html")
    assert termos.status_code == 200
    assert "Termos de uso" in termos.get_data(as_text=True)
    assert "fase de teste" in termos.get_data(as_text=True)
    privacidade = client.get("/privacidade.html")
    assert privacidade.status_code == 200
    assert "Privacidade" in privacidade.get_data(as_text=True)
    # Landing linka as duas no rodapé.
    landing = client.get("/index.html").get_data(as_text=True)
    assert 'href="/termos.html"' in landing
    assert 'href="/privacidade.html"' in landing


def test_paginas_existentes_e_protecao_continuam():
    client = server.app.test_client()
    for pagina in ("/login.html", "/cadastro.html", "/login-inquilino.html",
                   "/dashboard.html", "/inquilino.html"):
        assert client.get(pagina).status_code == 200
    assert client.get("/nao-existe.html").status_code == 404
    assert client.get("/.env").status_code == 404
