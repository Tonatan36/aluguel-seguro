"""Testes do Pix direto: CRC-16, BR Code e valor por extenso."""
import re

from pdf_contrato import valor_por_extenso
from pix import crc16, gerar_copia_e_cola, gerar_txid


def _crc16_independente(payload):
    """CRC-16/CCITT-FALSE recalculado com outra implementação (tabela)."""
    tabela = []
    for i in range(256):
        crc = i << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
        tabela.append(crc)
    resultado = 0xFFFF
    for byte in payload.encode("utf-8"):
        resultado = ((resultado << 8) ^ tabela[((resultado >> 8) ^ byte) & 0xFF]) & 0xFFFF
    return f"{resultado:04X}"


def test_crc16_bate_com_implementacao_independente():
    payload = "00020126580014br.gov.bcb.pix0136chave-teste6304"
    assert crc16(payload) == _crc16_independente(payload)


def test_copia_e_cola_tem_crc_valido():
    payload = gerar_copia_e_cola("teste@pix.com", "Joao Silva", "Joao Pessoa", 1500, "ALUGUEL202612ABC")
    assert payload.endswith("6304" + crc16(payload[:-4]))
    assert crc16(payload[:-4]) == _crc16_independente(payload[:-4])
    assert "ALUGUEL202612ABC" in payload
    assert "1500.00" in payload


def test_copia_e_cola_rejeita_valor_zero_ou_negativo():
    import pytest

    for valor in (0, -10):
        with pytest.raises(ValueError):
            gerar_copia_e_cola("chave", "Nome", "Cidade", valor, "ALUGUEL202612")


def test_txid_so_letras_numeros_e_ate_25():
    txid = gerar_txid("a6ad8502-9005-40bd-94da-ccce12345678", "2026-12-10")
    assert re.fullmatch(r"[A-Z0-9]{1,25}", txid)


def test_valor_por_extenso():
    assert valor_por_extenso(1500) == "um mil e quinhentos reais"
    assert valor_por_extenso(1790) == "um mil e setecentos e noventa reais"
    assert valor_por_extenso(2500.50) == "dois mil e quinhentos reais e 50 centavos"
    assert valor_por_extenso(1) == "um real"
    assert valor_por_extenso(100) == "cem reais"


def test_valor_por_extenso_rejeita_zero_ou_negativo():
    import pytest

    for valor in (0, -100):
        with pytest.raises(ValueError):
            valor_por_extenso(valor)
