"""Pix direto proprietário — BR Code (EMV) do Banco Central.

Gera o Pix Copia e Cola offline, sem gateway e sem taxa: o dinheiro
vai direto da conta do inquilino para a chave Pix do proprietário.
Não há confirmação automática — o recebimento é confirmado pelo
proprietário após o comprovante, como no fluxo do MVP.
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


def gerar_txid(pagamento_id, vencimento):
    """txid único, só letras/números, até 25 caracteres."""
    base = re.sub(r"[^A-Za-z0-9]", "", f"ALUGUEL{vencimento[:7].replace('-', '')}{pagamento_id[:8]}")
    return base[:25].upper()


def gerar_copia_e_cola(chave_pix, nome, cidade, valor, txid):
    if float(valor) <= 0:
        raise ValueError("Valor do Pix precisa ser maior que zero")
    nome = _sem_acento(nome or "Proprietario")[:25]
    cidade = _sem_acento(cidade or "Joao Pessoa")[:15]
    conta = _campo("00", "br.gov.bcb.pix") + _campo("01", chave_pix.strip())
    payload = (
        _campo("00", "01")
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
