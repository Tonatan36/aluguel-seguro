"""Planos e assinatura do proprietário — lógica pura, sem banco.

Desenho aprovado (14/12/2026), em modo de teste:
- Grátis: R$ 0, 1 imóvel.
- Essencial: R$ 49/mês, até 10 imóveis.
- Profissional: R$ 99/mês, até 20 imóveis.
- Quem chega ganha 30 dias de teste no Essencial; vencido o teste sem
  assinar, volta ao Grátis (não apaga nada, só não cadastra imóvel novo
  acima do limite).
- Inadimplente (mensalidade vencida): bloqueio leve — entra e vê tudo,
  o Pix do inquilino continua, mas não cadastra imóvel nem contrato novo
  até regularizar em Minha assinatura.
"""
import re
import secrets
from datetime import date, timedelta

PLANOS = {
    "gratis": {"nome": "Grátis", "preco": 0.0, "limite_imoveis": 1},
    "essencial": {"nome": "Essencial", "preco": 49.0, "limite_imoveis": 10},
    "profissional": {"nome": "Profissional", "preco": 99.0, "limite_imoveis": 20},
}

DIAS_TESTE = 30


def _como_data(valor):
    if valor is None or valor == "":
        return None
    if isinstance(valor, date):
        return valor
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def estado_assinatura(linha, hoje=None):
    """Estado efetivo a partir da linha do proprietário (dict ou None).

    Sem linha/colunas (migração 006 ainda não rodada): devolve o teste
    padrão sem bloquear ninguém — o app não pode travar antes da migração.
    """
    hoje = hoje or date.today()
    linha = linha or {}
    plano = (linha.get("plano") or "essencial").strip().lower()
    if plano not in PLANOS:
        plano = "gratis"
    status = (linha.get("assinatura_status") or "teste").strip().lower()
    if status not in ("teste", "ativo", "inadimplente"):
        status = "teste"
    teste_ate = _como_data(linha.get("teste_ate"))
    proximo_vencimento = _como_data(linha.get("proximo_vencimento"))

    plano_efetivo = plano
    status_efetivo = status
    dias_teste_restantes = None
    if status == "teste":
        if teste_ate is None:
            dias_teste_restantes = DIAS_TESTE
        elif teste_ate >= hoje:
            dias_teste_restantes = (teste_ate - hoje).days
        else:
            # Teste vencido sem assinar: volta ao Grátis, sem bloqueio total.
            plano_efetivo = "gratis"
            dias_teste_restantes = 0
    elif status == "ativo":
        if plano != "gratis" and proximo_vencimento is not None and proximo_vencimento < hoje:
            status_efetivo = "inadimplente"

    inadimplente = status_efetivo == "inadimplente"
    return {
        "plano": plano,
        "plano_efetivo": plano_efetivo,
        "plano_nome": PLANOS[plano_efetivo]["nome"],
        "preco": PLANOS[plano_efetivo]["preco"],
        "limite_imoveis": PLANOS[plano_efetivo]["limite_imoveis"],
        "status": status,
        "status_efetivo": status_efetivo,
        "teste_ate": teste_ate.isoformat() if teste_ate else None,
        "dias_teste_restantes": dias_teste_restantes,
        "proximo_vencimento": proximo_vencimento.isoformat() if proximo_vencimento else None,
        "inadimplente": inadimplente,
        "bloqueio_leve": inadimplente,
        "plano_pendente": linha.get("plano_pendente"),
    }


def pode_cadastrar_imovel(estado, imoveis_atual):
    """(pode, mensagem) para cadastrar um imóvel novo."""
    if estado["bloqueio_leve"]:
        return False, (
            "Sua mensalidade está vencida. Você continua vendo tudo e o Pix "
            "do inquilino funciona, mas cadastrar imóvel novo fica pausado "
            "até regularizar em Minha assinatura."
        )
    if imoveis_atual >= estado["limite_imoveis"]:
        return False, (
            f"Seu plano {estado['plano_nome']} permite "
            f"{estado['limite_imoveis']} imóvel(is) e você já tem "
            f"{imoveis_atual}. Faça upgrade em Minha assinatura para "
            "cadastrar mais imóveis."
        )
    return True, ""


def pode_cadastrar_contrato(estado):
    """(pode, mensagem) para cadastrar um contrato novo."""
    if estado["bloqueio_leve"]:
        return False, (
            "Sua mensalidade está vencida. Você continua vendo tudo e o Pix "
            "do inquilino funciona, mas cadastrar contrato novo fica pausado "
            "até regularizar em Minha assinatura."
        )
    return True, ""


def proximo_vencimento_apos_pagamento(vencimento_atual=None, hoje=None):
    """Vencimento após confirmar a mensalidade: +30 dias.

    Renovação antecipada soma ao vencimento atual se ele ainda estiver
    no futuro; vencido/sem vencimento, conta 30 dias de hoje.
    """
    hoje = hoje or date.today()
    atual = _como_data(vencimento_atual)
    base = atual if atual is not None and atual > hoje else hoje
    return base + timedelta(days=30)


def gerar_txid_assinatura(proprietario_id, aleatorio=None):
    """txid do Pix da mensalidade: só letras/números, até 25 caracteres."""
    aleatorio = aleatorio or secrets.token_hex(4)
    base = re.sub(r"[^A-Za-z0-9]", "",
                  f"ASSIN{str(proprietario_id)[:8]}{aleatorio}")
    return base[:25].upper()
