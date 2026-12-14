"""Dossiê probatório do aluguel — PDF gerado a pedido do proprietário.

Junta, num só documento: dados do contrato (com código gov.br e data de
assinatura), proprietário, imóvel, inquilino, vistorias, histórico de
pagamentos (com txid e hash SHA-256 do comprovante, quando houver) e os
eventos da linha do tempo. É o material de prova para cobrança ou
Juizado (Cláusula 9 do contrato).
"""
from datetime import datetime
from html import escape as _escape
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from pdf_contrato import _data, _v


def _br(valor):
    try:
        return f"R$ {float(valor):.2f}"
    except (TypeError, ValueError):
        return "não informado"


def _texto(valor, padrao="não informado"):
    if valor in (None, ""):
        return padrao
    return _escape(str(valor))


def gerar_pdf_dossie(contrato, proprietario, imovel, inquilino, vistorias, pagamentos, eventos, analise=None, aceites=None):
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=2 * cm, bottomMargin=2 * cm, leftMargin=2 * cm, rightMargin=2 * cm)
    estilos = getSampleStyleSheet()
    normal = estilos["Normal"]
    normal.fontSize = 11
    normal.leading = 15
    titulo = estilos["Heading1"]
    titulo.fontSize = 16
    subtitulo = estilos["Heading2"]
    subtitulo.fontSize = 13

    story = []

    def add(texto, estilo=normal):
        story.append(Paragraph(texto, estilo))
        story.append(Spacer(1, 0.3 * cm))

    # Capa: identificação do dossiê, das partes e da data de geração.
    add("DOSSIÊ DO ALUGUEL", titulo)
    add("Aluguel Seguro — documento probatório", subtitulo)
    add(f"Contrato: {_texto(contrato.get('id'))}")
    add(f"Gerado em: {datetime.now().strftime('%d/%m/%Y %H:%M')}")
    add(f"Locador (proprietário): {_v(proprietario, 'nome')} — CPF/CNPJ {_v(proprietario, 'cpf_cnpj')}.")
    add(f"Locatário (inquilino): {_v(inquilino, 'nome')} — CPF {_v(inquilino, 'cpf')}.")
    add(f"Imóvel: {_v(imovel, 'endereco')}, {_v(imovel, 'cidade')}/{_v(imovel, 'uf')}. Valor mensal: {_br(contrato.get('valor'))}.")
    add("Este documento reúne os registros do aluguel — contrato, assinatura gov.br, vistorias, pagamentos com comprovantes e linha do tempo — e serve como prova da relação locatícia e dos pagamentos.")
    story.append(PageBreak())

    add("1 — Contrato", subtitulo)
    add(f"Valor mensal: {_br(contrato.get('valor'))}. Início: {_data(contrato.get('inicio'))}. Término: {_data(contrato.get('fim'))}. Status: {_texto(contrato.get('status'), 'rascunho')}.")
    add(f"Multa por rescisão antecipada: {_v(contrato, 'multa_pct', '0')}%. Multa por atraso: {_v(contrato, 'multa_atraso_pct', '2')}% ao mês. Dia de vencimento: {_v(contrato, 'dia_vencimento', '10')}. Reajuste: {_v(contrato, 'indice_reajuste', 'IPCA')} ({_v(contrato, 'reajuste_regra', 'anual')}).")
    add(f"Assinatura gov.br: código de validação {_v(contrato, 'govbr_codigo_validacao', 'não informado')}, assinado em {_data(contrato.get('assinado_em'))}. PDF assinado: {_v(contrato, 'pdf_url', 'não enviado')}.")
    add(f"Garantia: {_v(inquilino, 'garantia_tipo', 'sem garantia')} — {_v(inquilino, 'garantia_detalhe', 'não informada')}. Fiador: {_v(contrato, 'fiador_nome', 'não informado')}.")

    add("2 — Partes e imóvel", subtitulo)
    add(f"Locador (proprietário): {_v(proprietario, 'nome')}, CPF/CNPJ {_v(proprietario, 'cpf_cnpj')}, e-mail {_v(proprietario, 'email')}, telefone {_v(proprietario, 'telefone')}.")
    add(f"Locatário (inquilino): {_v(inquilino, 'nome')}, CPF {_v(inquilino, 'cpf')}, e-mail {_v(inquilino, 'email')}, telefone {_v(inquilino, 'telefone')}.")
    add(f"Imóvel: {_v(imovel, 'endereco')}, {_v(imovel, 'cidade')}/{_v(imovel, 'uf')}, {_v(imovel, 'quartos')} quarto(s), {_v(imovel, 'vagas')} vaga(s), metragem {_v(imovel, 'metragem_m2')} m², matrícula {_v(imovel, 'matricula')}, IPTU {_v(imovel, 'inscricao_iptu')}. Finalidade: {_v(imovel, 'finalidade', 'residencial')}.")

    add("3 — Vistorias", subtitulo)
    if vistorias:
        for vistoria in vistorias:
            fotos = vistoria.get("fotos_url") or []
            add(f"• {_texto(vistoria.get('tipo'))} — {_data(vistoria.get('realizada_em')) or _data(vistoria.get('criada_em'))}. Observações: {_v(vistoria, 'observacoes', 'sem observações')}. Fotos: {len(fotos)} arquivo(s).")
    else:
        add("Nenhuma vistoria registrada.")

    add("4 — Histórico de pagamentos", subtitulo)
    if pagamentos:
        cabecalho = ["Vencimento", "Valor", "Status", "txid", "Baixa (pago em)", "Hash SHA-256 do comprovante"]
        linhas = [[Paragraph(f"<b>{_escape(c)}</b>", normal) for c in cabecalho]]
        for pagamento in pagamentos:
            linhas.append([
                Paragraph(_data(pagamento.get("vencimento")), normal),
                Paragraph(_br(pagamento.get("valor")), normal),
                Paragraph(_texto(pagamento.get("status")), normal),
                Paragraph(_texto(pagamento.get("txid"), "—"), normal),
                Paragraph(_data(pagamento.get("pago_em")) if pagamento.get("pago_em") else "—", normal),
                Paragraph(
                    (str(pagamento.get("comprovante_hash"))[:16] + "…") if pagamento.get("comprovante_hash") else "sem comprovante",
                    normal,
                ),
            ])
        tabela = Table(linhas, colWidths=[2.2 * cm, 2.0 * cm, 2.0 * cm, 3.8 * cm, 2.6 * cm, 3.4 * cm], repeatRows=1)
        tabela.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#16324f")),
            ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#dbe2ea")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f6")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(tabela)
        story.append(Spacer(1, 0.3 * cm))
        for pagamento in pagamentos:
            if pagamento.get("comprovante_hash"):
                add(
                    f"Comprovante de {_data(pagamento.get('vencimento'))}: {pagamento.get('comprovante_nome')} — "
                    f"SHA-256 completo: {pagamento.get('comprovante_hash')}."
                )
    else:
        add("Nenhum pagamento registrado.")

    if analise:
        from analise import CONSULTA_ROTULOS, DECISAO_ROTULOS, DOCUMENTO_ROTULOS, resumo_risco
        add("5 — Análise do inquilino e decisão do proprietário", subtitulo)
        add("Registro interno do proprietário, sem consulta paga do app e sem score: "
            "dados/documentos informados, resultado de consulta externa feita pelo "
            "proprietário (quando houver) e a decisão dele.")
        add(f"Autorização do inquilino para consulta: "
            f"{'sim' if analise.get('autorizacao_consulta') else 'não registrada'}"
            f" ({_data(analise.get('autorizacao_em'))}). "
            f"Consulta externa: {CONSULTA_ROTULOS.get(analise.get('consulta_resultado') or 'nao_consultado')} "
            f"em {_data(analise.get('consulta_data'))}. "
            f"Observação: {_v(analise, 'consulta_observacao', 'sem observação')}.")
        documentos = analise.get("documentos_recebidos") or []
        add("Documentos recebidos: " + (
            ", ".join(DOCUMENTO_ROTULOS.get(d, d) for d in documentos)
            if documentos else "nenhum marcado") + ".")
        for ponto in resumo_risco(analise, contrato.get("valor")):
            add(f"• {_escape(ponto)}")
        decisao = analise.get("decisao")
        add(f"Decisão registrada: {DECISAO_ROTULOS.get(decisao, 'ainda não registrada')} "
            f"em {_data(analise.get('decisao_em'))}. "
            f"Observação: {_v(analise, 'decisao_observacao', 'sem observação')}.")

    numero = 6 if analise else 5
    if aceites:
        add(f"{numero} — Aceite registrado no app (além do gov.br)", subtitulo)
        add("Registro interno complementar: nome, CPF mascarado, data/hora, "
            "IP e hash dos dados do contrato no momento do aceite. "
            "Não substitui a assinatura no gov.br.")
        for aceite in aceites:
            papel = "Proprietário" if aceite.get("papel") == "proprietario" else "Inquilino"
            add(f"• {papel}: {_texto(aceite.get('nome'))} — CPF "
                f"{_texto(aceite.get('cpf_mascarado'), 'não informado')}, "
                f"aceito em {_data(aceite.get('aceito_em'))}, "
                f"IP {_texto(aceite.get('ip'), 'não registrado')}, "
                f"hash {_texto(aceite.get('hash_contrato'))}.")
        numero += 1

    add(f"{numero} — Linha do tempo (eventos)", subtitulo)
    if eventos:
        for evento in eventos:
            add(f"• {_data(evento.get('criado_em'))} — {_texto(evento.get('tipo'))}: {_texto(evento.get('descricao'))} (ator: {_texto(evento.get('ator'), 'app')}).")
    else:
        add("Nenhum evento registrado.")

    add("Este dossiê reúne apenas os registros guardados no sistema. O contrato assinado e os comprovantes originais devem ser guardados junto a ele.", normal)

    doc.build(story)
    buf.seek(0)
    return buf
