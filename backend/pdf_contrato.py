"""Gera o PDF do contrato a partir dos dados do Neon.

MVP: texto simples, sem modelo jurídico pronto. O PDF gerado aqui
é o rascunho para assinatura no gov.br — revisar o texto com um
modelo de contrato antes de usar com um inquilino real.
"""
from io import BytesIO

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.pdfgen import canvas


def gerar_pdf_contrato(contrato, proprietario, imovel, inquilino):
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(2 * cm, 27 * cm, "CONTRATO DE LOCAÇÃO RESIDENCIAL")
    c.setFont("Helvetica", 11)
    y = 25.5 * cm
    linhas = [
        f"Proprietário: {proprietario.get('nome') or ''} — {proprietario.get('email') or ''}",
        f"Inquilino: {inquilino.get('nome') or ''} — CPF {inquilino.get('cpf') or ''} — {inquilino.get('email') or ''}",
        f"Imóvel: {imovel.get('endereco') or ''} — {imovel.get('cidade') or ''}/{imovel.get('uf') or ''}",
        f"Valor mensal: R$ {float(contrato.get('valor') or 0):.2f}",
        f"Prazo: {contrato.get('inicio')} a {contrato.get('fim')}",
        f"Multa por rescisão: {contrato.get('multa_pct') or 0}% — Reajuste: {contrato.get('reajuste_regra') or 'a combinar'}",
        f"Garantia do inquilino: {inquilino.get('garantia_tipo') or ''} — {inquilino.get('garantia_detalhe') or ''}",
        "",
        "As partes acima qualificadas firmam o presente contrato de locação,",
        "com as condições de valor, prazo, multa e reajuste informadas acima.",
        "A assinatura é feita no assinador gov.br, com login gov.br do",
        "proprietário e do inquilino, e o PDF assinado é guardado com o",
        "código de validação do gov.br.",
        "",
        "Status do contrato no sistema: " + str(contrato.get("status") or "rascunho"),
    ]
    for linha in linhas:
        c.drawString(2 * cm, y, linha[:110])
        y -= 0.7 * cm
    c.setFont("Helvetica", 11)
    c.drawString(2 * cm, 5 * cm, "_________________________________")
    c.drawString(2 * cm, 4.4 * cm, "Proprietário")
    c.drawString(11 * cm, 5 * cm, "_________________________________")
    c.drawString(11 * cm, 4.4 * cm, "Inquilino")
    c.showPage()
    c.save()
    buf.seek(0)
    return buf
