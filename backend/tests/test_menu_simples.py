"""Menu simples e painel intuitivo — sem banco.

Menu principal com 4 itens na frente (Painel, Novo aluguel, Contratos,
Pagamentos) e o resto dentro de "Mais", em todas as telas do proprietário,
sem remover nenhum link. Painel com atalhos grandes e os 3 números
principais (entrou, em atraso, próximo vencimento).
"""
import server

TELAS_PROPRIETARIO = (
    "/dashboard.html", "/novo-aluguel.html", "/contratos.html",
    "/pagamentos.html", "/cadastro-imovel.html", "/cadastro-inquilino.html",
    "/cadastro-contrato.html", "/cadastro-proprietario.html",
    "/vistoria.html", "/assinatura.html",
)

LINKS_MENU = (
    'href="/"', 'href="/novo-aluguel.html"', 'href="/contratos.html"',
    'href="/pagamentos.html"', 'href="/cadastro-imovel.html"',
    'href="/cadastro-inquilino.html"', 'href="/cadastro-contrato.html"',
    'href="/cadastro-proprietario.html"', 'href="/vistoria.html"',
    'href="/assinatura.html"',
)


def test_menu_simples_em_todas_as_telas():
    client = server.app.test_client()
    for pagina in TELAS_PROPRIETARIO:
        resp = client.get(pagina)
        assert resp.status_code == 200, pagina
        html = resp.get_data(as_text=True)
        # 4 itens na frente, resto no "Mais" (details, funciona no celular).
        assert '<details class="menu-mais">' in html, pagina
        assert "Mais" in html, pagina
        frente = html.split('<details class="menu-mais">')[0]
        for item in ("Painel", "Novo aluguel", "Contratos", "Pagamentos"):
            assert item in frente, (pagina, item)
        # Nenhuma funcionalidade removida: todos os links continuam.
        for link in LINKS_MENU:
            assert link in html, (pagina, link)


def test_painel_com_atalhos_e_numeros_principais():
    client = server.app.test_client()
    with client.session_transaction() as sess:
        sess["logado"] = True
        sess["proprietario_id"] = "prop-1"
    html = client.get("/").get_data(as_text=True)
    for trecho in ("Como está seu aluguel", "Painel do mês",
                   "+ Novo aluguel", "Cadastrar imóvel", "Cobrar",
                   "Entrou no mês", "Em atraso", "Próximo vencimento",
                   "Precisa da sua atenção", "Cobrar no WhatsApp",
                   "Baixar relatório do ano", "Últimas movimentações"):
        assert trecho in html, trecho
    # IDs que o JS do painel preenche continuam existindo.
    for elemento in ('id="recebido"', 'id="atrasado-total"',
                     'id="proximo-vencimento"', 'id="imoveis"',
                     'id="inquilinos"', 'id="contratos"', 'id="a-receber"',
                     'id="atrasado"', 'id="alertas"', 'id="vencimentos"'):
        assert elemento in html, elemento
