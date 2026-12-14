"""Aceite eletrônico registrado no app (além do gov.br).

Registro interno: nome, CPF mascarado (se já houver no cadastro),
data/hora, IP e hash dos dados essenciais do contrato no momento do
aceite. NÃO substitui a assinatura gov.br nem é promessa jurídica —
é prova complementar de que a parte leu e aceitou no app.
"""
import hashlib
import json
import re

TEXTO_ACEITE = (
    "Li o contrato e aceito as condições registradas no Aluguel Seguro. "
    "Sei que este aceite no app é um registro interno e não substitui "
    "a assinatura no gov.br."
)

_CAMPOS_HASH = (
    "id", "imovel_id", "inquilino_id", "proprietario_id", "valor",
    "inicio", "fim", "multa_pct", "multa_atraso_pct", "dia_vencimento",
    "indice_reajuste", "despesas", "fiador_nome", "reajuste_regra",
)


def mascarar_cpf(cpf):
    """123.456.789-09 -> ***.456.789-** ; sem CPF, None."""
    digitos = re.sub(r"\D", "", str(cpf or ""))
    if len(digitos) == 11:
        return f"***.{digitos[3:6]}.{digitos[6:9]}-**"
    if len(digitos) == 14:  # CNPJ
        return f"**.***.{digitos[5:8]}/{digitos[8:12]}-**"
    return None


def hash_contrato(contrato):
    """SHA-256 dos dados essenciais: se o contrato mudar, o hash muda
    e o aceite antigo não vale para a versão nova."""
    dados = {}
    for campo in _CAMPOS_HASH:
        valor = (contrato or {}).get(campo)
        dados[campo] = None if valor is None else str(valor)
    bruto = json.dumps(dados, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(bruto.encode("utf-8")).hexdigest()


def validar_aceite(dados):
    """(nome, erro). Exige nome digitado e aceite explícito marcado."""
    dados = dados or {}
    nome = str(dados.get("nome") or "").strip()
    if len(nome) < 3:
        return None, "Digite seu nome completo para registrar o aceite."
    if dados.get("aceito") is not True:
        return None, ("Marque que você leu e aceita as condições para "
                      "registrar o aceite no app.")
    return nome, None
