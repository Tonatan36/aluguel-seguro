"""PDF do contrato — modelo completo do MVP.

Cláusulas baseadas no guia prático do VivaReal / Lei do Inquilinato
(Lei 8.245/1991): identificação das partes, objeto e finalidade,
prazo, valor/reajuste, despesas, garantia (uma só modalidade),
multas/rescisão, manutenção/vistoria, Pix direto e assinaturas.
Isto é um modelo de rascunho — revisar com um modelo jurídico
antes de usar com um inquilino real.
"""
from datetime import datetime
from html import escape as _escape
from io import BytesIO

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfgen import canvas as _canvas
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib import colors

_UNIDADES = ["", "um", "dois", "três", "quatro", "cinco", "seis", "sete", "oito", "nove"]
_DEZENAS = ["", "dez", "vinte", "trinta", "quarenta", "cinquenta", "sessenta", "setenta", "oitenta", "noventa"]
_CENTENAS = ["", "cento", "duzentos", "trezentos", "quatrocentos", "quinhentos", "seiscentos", "setecentos", "oitocentos", "novecentos"]


def _extenso_ate_999(n):
    if n == 0:
        return ""
    if n == 100:
        return "cem"
    c, resto = divmod(n, 100)
    d, u = divmod(resto, 10)
    partes = []
    if c:
        partes.append(_CENTENAS[c])
    if resto:
        if d == 1:
            especiais = {10: "dez", 11: "onze", 12: "doze", 13: "treze", 14: "quatorze", 15: "quinze", 16: "dezesseis", 17: "dezessete", 18: "dezoito", 19: "dezenove"}
            partes.append(especiais[resto])
        else:
            if d:
                partes.append(_DEZENAS[d])
            if u:
                partes.append(_UNIDADES[u])
    return " e ".join(partes)


def valor_por_extenso(valor):
    if float(valor) <= 0:
        raise ValueError("Valor do contrato precisa ser maior que zero")
    reais = int(valor)
    centavos = int(round((valor - reais) * 100))
    milhares, resto = divmod(reais, 1000)
    partes = []
    if milhares:
        partes.append(_extenso_ate_999(milhares) + (" mil" if milhares == 1 else " mil"))
    if resto:
        partes.append(_extenso_ate_999(resto))
    texto = " e ".join(partes) or "zero"
    texto += " real" if reais == 1 else " reais"
    if centavos:
        texto += f" e {centavos} centavo" + ("s" if centavos > 1 else "")
    return texto


def _v(d, chave, padrao="não informado"):
    valor = (d or {}).get(chave)
    return _escape(str(valor).strip()) if valor not in (None, "") else padrao


def _data(valor):
    """date/datetime ou texto -> dd/mm/aaaa."""
    if valor is None:
        return "não informada"
    if hasattr(valor, "strftime"):
        return valor.strftime("%d/%m/%Y")
    return _escape(str(valor)[:10])


class _CanvasNumerado(_canvas.Canvas):
    """Canvas que escreve 'Página X de Y' no rodapé de todas as páginas."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._paginas = []

    def showPage(self):
        self._paginas.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._paginas)
        for estado in self._paginas:
            self.__dict__.update(estado)
            self._rodape(total)
            super().showPage()
        super().save()

    def _rodape(self, total):
        contrato_id = getattr(self, "_contrato_id_curto", "")
        gerado_em = getattr(self, "_gerado_em", "")
        self.saveState()
        self.setFont("Helvetica", 8)
        self.setFillColor(colors.HexColor("#64748b"))
        self.drawCentredString(
            A4[0] / 2, 1.2 * cm,
            f"Contrato {contrato_id} · Gerado em {gerado_em} · Página {self._pageNumber} de {total}",
        )
        self.restoreState()


def _caixa_assinatura(papel, nome, documento):
    """Uma caixa de assinatura com respiro de 2,5 cm para o selo do gov.br."""
    return [
        Spacer(1, 2.5 * cm),
        Paragraph("_____________________________________", getSampleStyleSheet()["Normal"]),
        Paragraph(f"<b>{papel}:</b> {nome}", getSampleStyleSheet()["Normal"]),
        Paragraph(documento, getSampleStyleSheet()["Normal"]),
    ]


def gerar_pdf_contrato(contrato, proprietario, imovel, inquilino):
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=2 * cm, bottomMargin=2 * cm, leftMargin=2 * cm, rightMargin=2 * cm)
    estilos = getSampleStyleSheet()
    normal = estilos["Normal"]
    normal.fontSize = 11
    normal.leading = 15
    titulo = estilos["Heading1"]
    titulo.fontSize = 16
    valor = float(contrato.get("valor") or 0)
    fiador = _v(contrato, "fiador_nome", "")
    garantia = _v(inquilino, "garantia_tipo", "sem garantia")
    status = (contrato.get("status") or "rascunho").strip().lower()
    gerado_em = datetime.now().strftime("%d/%m/%Y %H:%M")
    contrato_id = str(contrato.get("id") or "")
    id_curto = contrato_id[:8]

    def _build(canvas_obj, doc_obj):
        canvas_obj._contrato_id_curto = id_curto
        canvas_obj._gerado_em = gerado_em

    texto = [
        ("CONTRATO DE LOCAÇÃO", titulo),
    ]
    # Aviso de minuta só quando o contrato ainda é rascunho.
    if status == "rascunho":
        texto.append(("MINUTA PARA CONFERÊNCIA — documento ainda não assinado", estilos["Heading3"]))
    texto += [
        ("CONTRATO DE LOCAÇÃO", titulo),
        (f"Cláusula 1 — Identificação das partes. LOCADOR: {_v(proprietario, 'nome')}, RG {_v(proprietario, 'rg')}, CPF/CNPJ {_v(proprietario, 'cpf_cnpj')}, estado civil {_v(proprietario, 'estado_civil')}, profissão {_v(proprietario, 'profissao')}, endereço {_v(proprietario, 'endereco')}, e-mail {_v(proprietario, 'email')}, telefone {_v(proprietario, 'telefone')}. LOCATÁRIO: {_v(inquilino, 'nome')}, RG {_v(inquilino, 'rg')}, CPF {_v(inquilino, 'cpf')}, estado civil {_v(inquilino, 'estado_civil')}, profissão {_v(inquilino, 'profissao')}, endereço {_v(inquilino, 'endereco')}, e-mail {_v(inquilino, 'email')}, telefone {_v(inquilino, 'telefone')}." + (f" FIADOR: {fiador}, RG {_v(contrato, 'fiador_rg')}, CPF {_v(contrato, 'fiador_cpf')}." if fiador else ""), normal),
        (f"Cláusula 2 — Objeto e finalidade. Imóvel: {_v(imovel, 'endereco')}, {_v(imovel, 'cidade')}/{_v(imovel, 'uf')}, {_v(imovel, 'quartos')} quarto(s), {_v(imovel, 'vagas')} vaga(s), metragem {_v(imovel, 'metragem_m2')} m², cômodos {_v(imovel, 'comodos')}, matrícula {_v(imovel, 'matricula')}, inscrição IPTU {_v(imovel, 'inscricao_iptu')}. Finalidade: {_v(imovel, 'finalidade', 'residencial')} — o uso é exclusivamente para essa finalidade.", normal),
        (f"Cláusula 3 — Prazo. Início em {_data(contrato.get('inicio'))}, término em {_data(contrato.get('fim'))}. Renovação e desocupação seguem a Lei do Inquilinato (Lei 8.245/1991) e o aviso prévio combinado entre as partes.", normal),
        (f"Cláusula 4 — Valor, pagamento e reajuste. Aluguel mensal de R$ {valor:.2f} ({valor_por_extenso(valor)}), vencimento no dia {_v(contrato, 'dia_vencimento', '10')} de cada mês, pago por Pix direto para a chave Pix do locador, com txid único por cobrança e comprovante guardado no app. Reajuste anual pelo índice {_v(contrato, 'indice_reajuste', 'IPCA')} ({_v(contrato, 'reajuste_regra', 'anual')}).", normal),
        (f"Cláusula 5 — Despesas. {_v(contrato, 'despesas', 'IPTU, condomínio ordinário, água, luz e gás ficam com o locatário; condomínio extraordinário e despesas estruturais ficam com o locador, salvo acordo em contrário.')}", normal),
        (f"Cláusula 6 — Garantia locatícia. Apenas uma modalidade por contrato, escolhida pelo locatário: {garantia} — {_v(inquilino, 'garantia_detalhe', 'Caução de 1 mês de aluguel')}. Caução, quando usada, é limitada a até 3 meses de aluguel, conforme a Lei do Inquilinato — geralmente, só 1 mês.", normal),
        (f"Cláusula 7 — Multas e rescisão. Multa por rescisão antecipada: {_v(contrato, 'multa_pct', '0')}% do valor, proporcional ao prazo restante. Multa por atraso no pagamento: {_v(contrato, 'multa_atraso_pct', '2')}% ao mês, mais juros. A saída antecipada segue a regra proporcional da lei.", normal),
        ("Cláusula 8 — Manutenção e vistoria. Reparos do dia a dia ficam com o locatário; reparos estruturais, com o locador. O laudo de vistoria de entrada, assinado pelas partes, registra o estado do imóvel e é anexo deste contrato; a vistoria de saída compara com esse laudo.", normal),
        ("Cláusula 9 — Comprovantes e registro. Pagamentos, comprovantes (com hash), vistorias e avisos ficam registrados na linha do tempo do Aluguel Seguro e formam o dossiê do aluguel.", normal),
        ("Cláusula 10 — Assinatura Eletrônica, Comunicações e Foro. As partes reconhecem como válida e plenamente eficaz a assinatura eletrônica deste instrumento por meio da plataforma gov.br (Lei nº 14.063/2020), dispensada a assinatura de testemunhas quando utilizada assinatura eletrônica cuja integridade seja conferida por provedor oficial (art. 784, § 4º, do CPC), ou mediante assinatura física com duas testemunhas. As partes reconhecem como válidos os avisos e comprovantes enviados aos e-mails e telefones informados na Cláusula 1 e registrados no Aluguel Seguro. Fica eleito o foro da comarca do imóvel para dirimir eventuais controvérsias.", normal),
    ]
    story = []
    for conteudo, estilo in texto:
        story.append(Paragraph(conteudo, estilo))
        story.append(Spacer(1, 0.3 * cm))

    # Bloco final de assinatura: nunca se divide entre páginas.
    bloco = []
    bloco.append(Paragraph(f"Local e data: {_v(imovel, 'cidade')}, ____/____/________.", normal))
    bloco.append(Spacer(1, 0.4 * cm))
    tabela = Table(
        [[
            _caixa_assinatura("LOCADOR", _v(proprietario, "nome"), f"CPF/CNPJ: {_v(proprietario, 'cpf_cnpj')}"),
            _caixa_assinatura("LOCATÁRIO", _v(inquilino, "nome"), f"CPF: {_v(inquilino, 'cpf')}"),
        ]],
        colWidths=[8 * cm, 8 * cm],
    )
    tabela.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#dbe2ea")),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#dbe2ea")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.white]),
    ]))
    # Altura mínima de 2,5 cm por célula para o selo do gov.br não cobrir nomes e CPFs.
    tabela._argW = [8 * cm, 8 * cm]
    bloco.append(tabela)
    if fiador:
        bloco.append(Spacer(1, 0.4 * cm))
        tabela_fiador = Table(
            [[_caixa_assinatura("FIADOR", fiador, f"CPF: {_v(contrato, 'fiador_cpf')} · RG: {_v(contrato, 'fiador_rg')}")]],
            colWidths=[8 * cm],
        )
        tabela_fiador.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#dbe2ea")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ]))
        bloco.append(tabela_fiador)
    bloco.append(Spacer(1, 0.4 * cm))
    bloco.append(Paragraph("Validação digital: assinado via gov.br (verificável em validar.iti.gov.br).", normal))
    bloco.append(Paragraph(f"Identificador no Aluguel Seguro: {contrato_id}", normal))
    story.append(KeepTogether(bloco))
    doc.build(story, canvasmaker=_CanvasNumerado, onFirstPage=_build, onLaterPages=_build)
    buf.seek(0)
    return buf
