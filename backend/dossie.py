"""Dossiê probatório do aluguel — PDF gerado a pedido do proprietário.

Junta, num só documento: dados do contrato (com código gov.br e data de
assinatura), proprietário, imóvel, inquilino, vistorias, histórico de
pagamentos (com txid e hash SHA-256 do comprovante, quando houver) e os
eventos da linha do tempo. É o material de prova para cobrança ou
Juizado (Cláusula 9 do contrato).
"""
from html import escape as _escape
from io import BytesIO

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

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


def gerar_pdf_dossie(contrato, proprietario, imovel, inquilino, vistorias, pagamentos, eventos):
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

    add("DOSSIÊ DO ALUGUEL — ALUGUEL SEGURO", titulo)
    add("Documento gerado pelo Aluguel Seguro com os registros do aluguel: contrato, assinatura gov.br, vistorias, pagamentos com comprovantes e linha do tempo. Serve como prova da relação locatícia e dos pagamentos.")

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
        for pagamento in pagamentos:
            add(
                f"• Vencimento {_data(pagamento.get('vencimento'))} — {_br(pagamento.get('valor'))} — meio {_texto(pagamento.get('meio'))} — status {_texto(pagamento.get('status'))}"
                + (f" — txid {_texto(pagamento.get('txid'))}" if pagamento.get("txid") else "")
                + (f" — pago em {_data(pagamento.get('pago_em'))}" if pagamento.get("pago_em") else "")
                + (f" — comprovante: {pagamento.get('comprovante_nome')} (SHA-256 {pagamento.get('comprovante_hash')})" if pagamento.get("comprovante_hash") else " — sem comprovante anexado")
                + "."
            )
    else:
        add("Nenhum pagamento registrado.")

    add("5 — Linha do tempo (eventos)", subtitulo)
    if eventos:
        for evento in eventos:
            add(f"• {_data(evento.get('criado_em'))} — {_texto(evento.get('tipo'))}: {_texto(evento.get('descricao'))} (ator: {_texto(evento.get('ator'), 'app')}).")
    else:
        add("Nenhum evento registrado.")

    add("Este dossiê reúne apenas os registros guardados no sistema. O contrato assinado e os comprovantes originais devem ser guardados junto a ele.", normal)

    doc.build(story)
    buf.seek(0)
    return buf
