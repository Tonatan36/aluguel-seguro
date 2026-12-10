"""PDF do contrato — modelo completo do MVP.

Cláusulas baseadas no guia prático do VivaReal / Lei do Inquilinato
(Lei 8.245/1991): identificação das partes, objeto e finalidade,
prazo, valor/reajuste, despesas, garantia (uma só modalidade),
multas/rescisão, manutenção/vistoria, Pix direto e assinaturas.
Isto é um modelo de rascunho — revisar com um modelo jurídico
antes de usar com um inquilino real.
"""
from html import escape as _escape
from io import BytesIO

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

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
    texto = [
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
        ("Cláusula 10 — Local, data e assinaturas. Assinam locador, locatário, fiador (se houver) e duas testemunhas. Vale assinatura eletrônica válida (gov.br) e assinatura física, com reconhecimento de firma opcional, mas recomendado. Foro: comarca do imóvel, salvo acordo em contrário.", normal),
        ("", normal),
        ("_________________________________        _________________________________", normal),
        (f"{_v(proprietario, 'nome')} (Locador)        {_v(inquilino, 'nome')} (Locatário)", normal),
        ("", normal),
        ("_________________________________        _________________________________", normal),
        (f"{fiador or 'Fiador (se houver)'}        Testemunha 1: ___________________  Testemunha 2: ___________________", normal),
        ("", normal),
        (f"Local e data: {_v(imovel, 'cidade')}, ____/____/________. Status no sistema: {contrato.get('status') or 'rascunho'}.", normal),
    ]
    story = []
    for conteudo, estilo in texto:
        story.append(Paragraph(conteudo, estilo))
        story.append(Spacer(1, 0.3 * cm))
    doc.build(story)
    buf.seek(0)
    return buf
