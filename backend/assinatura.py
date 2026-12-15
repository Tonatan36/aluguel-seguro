"""Planos e assinatura do proprietário — lógica pura, sem banco.

Planos aprovados por Ewerton em 15/12/2026 (sem plano grátis permanente):
- Essencial: R$ 39,90/mês, até 3 imóveis.
- Profissional: R$ 69/mês, até 10 imóveis.
- Premium: R$ 119/mês, até 20 imóveis.
- Quem chega ganha 30 dias de teste no Essencial. Vencido o teste sem
  assinar, bloqueio leve — não apaga nada: entra e vê tudo, o Pix do
  inquilino continua, mas não cadastra imóvel nem contrato novo até
  assinar em Minha assinatura.
- Inadimplente (mensalidade vencida): mesmo bloqueio leve até regularizar.
- Conta antiga no plano "gratis" (desenho anterior) é tratada como
  Essencial sem assinatura ativa: bloqueio leve até assinar, sem apagar
  dados e sem migração nova (o campo plano já é texto livre).
"""
import re
import secrets
from datetime import date, timedelta

PLANOS = {
    "essencial": {"nome": "Essencial", "preco": 39.90, "limite_imoveis": 3},
    "profissional": {"nome": "Profissional", "preco": 69.0, "limite_imoveis": 10},
    "premium": {"nome": "Premium", "preco": 119.0, "limite_imoveis": 20},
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
    plano_legado_sem_assinatura = plano not in PLANOS
    if plano_legado_sem_assinatura:
        # "gratis" do desenho anterior (ou valor desconhecido): não existe
        # mais plano grátis permanente; cai no Essencial e, se não houver
        # teste válido nem mensalidade ativa, o bloqueio leve vale abaixo.
        plano = "essencial"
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
            # Teste vencido sem assinar: bloqueio leve, sem apagar dados.
            status_efetivo = "teste_vencido"
            dias_teste_restantes = 0
    elif status == "ativo":
        if proximo_vencimento is not None and proximo_vencimento < hoje:
            status_efetivo = "inadimplente"
        elif plano_legado_sem_assinatura and proximo_vencimento is None:
            # Conta antiga "gratis" ativa sem vencimento: sem plano grátis
            # permanente, precisa assinar para cadastrar de novo.
            status_efetivo = "teste_vencido"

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
        "bloqueio_leve": status_efetivo in ("inadimplente", "teste_vencido"),
        "plano_pendente": linha.get("plano_pendente"),
    }


def _mensagem_bloqueio(estado, o_que):
    if estado.get("status_efetivo") == "teste_vencido":
        return (
            "Seu teste grátis acabou. Você continua vendo tudo e o Pix do "
            f"inquilino funciona, mas cadastrar {o_que} fica pausado até "
            "assinar um plano em Minha assinatura. Nada foi apagado."
        )
    return (
        "Sua mensalidade está vencida. Você continua vendo tudo e o Pix "
        f"do inquilino funciona, mas cadastrar {o_que} fica pausado "
        "até regularizar em Minha assinatura."
    )


def pode_cadastrar_imovel(estado, imoveis_atual):
    """(pode, mensagem) para cadastrar um imóvel novo."""
    if estado["bloqueio_leve"]:
        return False, _mensagem_bloqueio(estado, "imóvel novo")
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
        return False, _mensagem_bloqueio(estado, "contrato novo")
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
