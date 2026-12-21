"""Entrada simples + teste guiado (2026-12-21) — sem banco.

Landing com promessa única e checklist de primeiros passos no painel,
derivado dos contadores reais de /api/dashboard, pulável e sem travar
quem já usa. Planos/preços inalterados; nada de urgência falsa.
"""
import server


def _landing():
    return server.app.test_client().get("/").get_data(as_text=True)


def _dashboard():
    return server.app.test_client().get("/dashboard.html").get_data(as_text=True)


def test_landing_promessa_unica_e_chamadas():
    html = _landing()
    assert "Receba seu aluguel direto no Pix, sem taxa" in html
    assert "Testar 30 dias grátis, sem cartão" in html
    assert 'href="/cadastro.html"' in html
    # Caminho para o direct já existente, sem inventar número de WhatsApp.
    assert "Manda ALUGUEL no direct" in html
    assert "instagram.com/aluguel_seguro.pb" in html
    assert "wa.me" not in html
    # Diferenciais curtos e urgência honesta.
    for trecho in ("Contrato com assinatura gov.br", "Vistoria com fotos",
                   "Suporte local em João Pessoa",
                   "Comece antes do próximo vencimento"):
        assert trecho in html
    # Sem urgência falsa de anúncio.
    for falso in ("só hoje", "24 horas", "últimas vagas", "tempo limitado"):
        assert falso not in html.lower()


def test_landing_planos_inalterados():
    html = _landing()
    for trecho in ("R$ 39,90", "R$ 69", "R$ 119", "Até 3 imóveis",
                   "Até 10 imóveis", "Até 20 imóveis",
                   "30 dias de teste grátis", "sem plano grátis permanente"):
        assert trecho in html


def test_painel_teste_guiado_pulavel():
    html = _dashboard()
    assert 'id="secao-guia"' in html
    assert "Primeiros passos do seu teste" in html
    # Os 4 passos, cada um com sua página real.
    for trecho in ("Cadastrar o imóvel", "Cadastrar o inquilino",
                   "Criar o contrato", "Gerar a primeira cobrança Pix",
                   "href: '/cadastro-imovel.html'",
                   "href: '/cadastro-inquilino.html'",
                   "href: '/cadastro-contrato.html'",
                   "href: '/pagamentos.html'"):
        assert trecho in html
    # Progresso derivado dos dados reais, pular guardado no aparelho e
    # link discreto para reabrir; guia completo some (não trava quem usa).
    assert "guiaPassos(d)" in html
    assert "d.imoveis" in html and "d.inquilinos" in html
    assert "d.contratos_total" in html
    assert "Pular por agora" in html
    assert "aluguel-seguro-guia-pulado-v1" in html
    assert "Ver primeiros passos" in html
    assert "completo" in html
