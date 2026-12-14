"""Pix direto proprietário — BR Code (EMV) do Banco Central.

Gera o Pix Copia e Cola offline, sem gateway e sem taxa: o dinheiro
vai direto da conta do inquilino para a chave Pix do proprietário.
Não há confirmação automática — o recebimento é confirmado pelo
proprietário após o comprovante, como no fluxo do MVP.

Normalização (14/12/2026): o banco rejeitou o QR da mensalidade com
"Esse código não é válido". A diferença para o Pix do aluguel é a
origem dos dados: nome/cidade/chave da assinatura são digitados à mão
nas variáveis do Render, então podem vir com acento, espaços, aspas,
telefone formatado "(83) 98712-5580" ou CPF "123.456.789-00" — tudo
isso invalida o BR Code no app do banco. Aqui a chave, o nome e a
cidade são normalizados antes de montar o payload, nos dois fluxos.
"""
import re
import unicodedata


def _sem_acento(texto):
    """BR Code usa ASCII: remove acentos (João -> Joao)."""
    return unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode("ascii")


def _campo(codigo, valor):
    # O padrão EMV conta BYTES UTF-8, não caracteres — com acento, len() errava.
    valor = _sem_acento(valor)
    return f"{codigo}{len(valor.encode('utf-8')):02d}{valor}"


def crc16(payload):
    polinomio = 0x1021
    resultado = 0xFFFF
    for byte in payload.encode("utf-8"):
        resultado ^= byte << 8
        for _ in range(8):
            resultado = ((resultado << 1) ^ polinomio) & 0xFFFF if resultado & 0x8000 else (resultado << 1) & 0xFFFF
    return f"{resultado:04X}"


def _limpar_env(valor):
    """Tira aspas/espaços e um eventual 'NOME_DA_VARIAVEL=' colado junto."""
    texto = (valor or "").strip().strip('"').strip("'").strip()
    texto = re.sub(r"^[A-Z][A-Z0-9_]*\s*=\s*", "", texto)
    return texto.strip().strip('"').strip("'").strip()


def normalizar_chave_pix(chave):
    """Chave Pix no formato que o banco aceita dentro do BR Code.

    - e-mail: minúsculas, sem espaços;
    - telefone formatado "(83) 98712-5580" / "83 98712-5580": vira
      "+5583987125580" (chave telefone exige +55 no BR Code);
    - CPF/CNPJ formatado com pontuação: só dígitos;
    - chave aleatória (UUID): minúsculas, com hífens;
    - já internacional "+55...": mantém só + e dígitos.
    Um número puro de 11 dígitos é mantido como está (pode ser CPF).
    """
    bruto = _limpar_env(chave)
    # Telefone com espaços "83 98712 5580": detecta antes de tirar os espaços.
    digitos_bruto = re.sub(r"\D", "", bruto)
    if "@" not in bruto and " " in bruto and len(digitos_bruto) in (10, 11) \
            and not re.search(r"[./-]", bruto):
        return "+55" + digitos_bruto
    texto = bruto.replace(" ", "")
    if not texto:
        return ""
    if "@" in texto:
        return texto.lower()
    if re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", texto):
        return texto.lower()
    digitos = re.sub(r"\D", "", texto)
    if texto.startswith("+"):
        return "+" + digitos
    # Telefone com máscara de DDD: (83)98712-5580, 83-98712-5580 etc.
    if re.fullmatch(r"\(?\d{2}\)?-?9?\d{4}-?\d{4}", texto) and len(digitos) in (10, 11) \
            and ("(" in texto or "-" in texto):
        return "+55" + digitos
    if re.fullmatch(r"\d{3}\.\d{3}\.\d{3}-\d{2}", texto):  # CPF formatado
        return digitos
    if re.fullmatch(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}", texto):  # CNPJ formatado
        return digitos
    return texto


def _normalizar_texto_brcode(texto, limite, padrao):
    """Nome/cidade do BR Code: ASCII, maiúsculas, só letras/números/espaço."""
    limpo = _sem_acento(_limpar_env(texto)).upper()
    limpo = re.sub(r"[^A-Z0-9 ]", " ", limpo)
    limpo = re.sub(r"\s+", " ", limpo).strip()
    return (limpo or padrao)[:limite].strip() or padrao


def gerar_txid(pagamento_id, vencimento):
    """txid único, só letras/números, até 25 caracteres."""
    base = re.sub(r"[^A-Za-z0-9]", "", f"ALUGUEL{vencimento[:7].replace('-', '')}{pagamento_id[:8]}")
    return base[:25].upper()


def gerar_copia_e_cola(chave_pix, nome, cidade, valor, txid):
    if float(valor) <= 0:
        raise ValueError("Valor do Pix precisa ser maior que zero")
    chave = normalizar_chave_pix(chave_pix)
    if not chave:
        raise ValueError("Chave Pix vazia")
    nome = _normalizar_texto_brcode(nome, 25, "PROPRIETARIO")
    cidade = _normalizar_texto_brcode(cidade, 15, "JOAO PESSOA")
    txid = re.sub(r"[^A-Za-z0-9]", "", txid or "")[:25] or "***"
    conta = _campo("00", "br.gov.bcb.pix") + _campo("01", chave)
    payload = (
        _campo("00", "01")
        + _campo("01", "11")  # QR estático reutilizável (BR Code Pix)
        + _campo("26", conta)
        + _campo("52", "0000")
        + _campo("53", "986")
        + _campo("54", f"{float(valor):.2f}")
        + _campo("58", "BR")
        + _campo("59", nome)
        + _campo("60", cidade)
        + _campo("62", _campo("05", txid))
        + "6304"
    )
    return payload + crc16(payload)
