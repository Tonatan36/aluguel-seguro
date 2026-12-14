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


def _parse_tlv(payload):
    campos, i = {}, 0
    while i < len(payload):
        codigo, tamanho = payload[i:i + 2], int(payload[i + 2:i + 4])
        campos[codigo] = payload[i + 4:i + 4 + tamanho]
        i += 4 + tamanho
    assert i == len(payload)
    return campos


def test_estrutura_brcode_assinatura_49():
    payload = gerar_copia_e_cola(
        "(83) 90000-0000", "Ewerton Natan dos Santos Silva",
        "João Pessoa", 49, "ASSINABC123")
    campos = _parse_tlv(payload)
    assert campos["00"] == "01" and campos["01"] == "11"
    conta = _parse_tlv(campos["26"])
    assert conta["00"] == "br.gov.bcb.pix"
    assert conta["01"] == "+5583900000000"  # telefone vira +55...
    assert campos["53"] == "986" and campos["54"] == "49.00"
    assert campos["58"] == "BR"
    assert campos["59"] == "EWERTON NATAN DOS SANTOS"  # sem acento, até 25
    assert campos["60"] == "JOAO PESSOA"  # até 15
    assert _parse_tlv(campos["62"])["05"] == "ASSINABC123"
    assert campos["63"] == crc16(payload[:-4]) == _crc16_independente(payload[:-4])


def test_normalizacao_chave_digitada_a_mao():
    from pix import normalizar_chave_pix

    assert normalizar_chave_pix("(83) 90000-0000") == "+5583900000000"
    assert normalizar_chave_pix("83 90000 0000") == "+5583900000000"
    assert normalizar_chave_pix("+55 83 90000-0000") == "+5583900000000"
    assert normalizar_chave_pix("123.456.789-00") == "12345678900"
    assert normalizar_chave_pix("12.345.678/0001-90") == "12345678000190"
    assert normalizar_chave_pix(" Teste@Pix.COM ") == "teste@pix.com"
    assert normalizar_chave_pix('"chave@pix.com"') == "chave@pix.com"
    assert normalizar_chave_pix("ASSINATURA_CHAVE_PIX=chave@pix.com") == "chave@pix.com"
    uuid = "123E4567-E89B-12D3-A456-426614174000"
    assert normalizar_chave_pix(uuid) == uuid.lower()
    # Número puro de 11 dígitos pode ser CPF: não inventa +55.
    assert normalizar_chave_pix("12345678900") == "12345678900"


def test_nome_cidade_com_acento_e_aspas():
    payload = gerar_copia_e_cola(
        "chave@pix.com", '"José Ávila Conceição da Silva Sauro"',
        "'São José dos Campos'", 49, "ASSINXYZ")
    campos = _parse_tlv(payload)
    assert len(campos["59"]) <= 25 and campos["59"].isascii()
    assert campos["59"] == campos["59"].upper()
    assert len(campos["60"]) <= 15 and campos["60"] == "SAO JOSE DOS CA"
    assert campos["63"] == _crc16_independente(payload[:-4])
