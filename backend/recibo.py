"""Recibo de quitação do aluguel — PDF entregue ao inquilino.

Liberado quando o proprietário confirma o recebimento (/pagar):
prova que aquela cobrança foi paga, com valor, vencimento, data de
pagamento, txid do Pix direto e hash SHA-256 do comprovante.
"""
from datetime import datetime
from io import BytesIO

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from pdf_contrato import _data, _v, valor_por_extenso


def gerar_pdf_recibo(pagamento, contrato, proprietario, inquilino):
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
    valor = float(pagamento.get("valor") or 0)

    story = []

    def add(texto, estilo=normal):
        story.append(Paragraph(texto, estilo))
        story.append(Spacer(1, 0.3 * cm))

    add("RECIBO DE QUITAÇÃO — ALUGUEL", titulo)
    add(f"Recibo nº {_v(pagamento, 'id', '')[:8]} · Gerado em {datetime.now().strftime('%d/%m/%Y %H:%M')}")
    add(
        f"Recebemos de {_v(inquilino, 'nome')}, CPF {_v(inquilino, 'cpf')}, "
        f"o valor de R$ {valor:.2f} ({valor_por_extenso(valor)}), referente ao aluguel "
        f"do contrato {_v(contrato, 'id', '')[:8]}.",
    )
    add("Dados do pagamento", subtitulo)
    add(f"Valor: R$ {valor:.2f} ({valor_por_extenso(valor)}).")
    add(f"Vencimento: {_data(pagamento.get('vencimento'))}.")
    add(f"Data do pagamento (baixa): {_data(pagamento.get('pago_em'))}.")
    add(f"Meio: {_v(pagamento, 'meio', 'pix')}. Status: {_v(pagamento, 'status', 'pago')}.")
    if pagamento.get("txid"):
        add(f"Identificador Pix (txid): {_v(pagamento, 'txid')}.")
    if pagamento.get("comprovante_hash"):
        add(f"Comprovante: {_v(pagamento, 'comprovante_nome', 'anexado')} — SHA-256: {pagamento.get('comprovante_hash')}.")
    add("Dados do contrato", subtitulo)
    add(f"Contrato: {_v(contrato, 'id', '')}. Valor mensal: R$ {float(contrato.get('valor') or 0):.2f}. Período: {_data(contrato.get('inicio'))} a {_data(contrato.get('fim'))}.")
    add(f"Locador (proprietário): {_v(proprietario, 'nome')}, CPF/CNPJ {_v(proprietario, 'cpf_cnpj')}.")
    add(f"Locatário (inquilino): {_v(inquilino, 'nome')}, CPF {_v(inquilino, 'cpf')}.")
    add("Este recibo comprova a quitação da cobrança acima. Guarde-o junto ao contrato e aos comprovantes.")
    doc.build(story)
    buf.seek(0)
    return buf
