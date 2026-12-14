"""Histórico do inquilino — resumo puro, só para o proprietário dono.

Pagamentos em dia/atrasados com dias de atraso, manutenção e decisão
da análise. Sem score inventado: só conta o que está registrado.
"""
from datetime import date, datetime


def _data(valor):
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def resumo_pagamentos(pagamentos, hoje=None):
    hoje = hoje or date.today()
    pagos = em_dia = pagos_atrasados = 0
    vencidos_abertos = a_vencer = 0
    dias_atraso_pagos = []
    total_recebido = total_aberto = 0.0
    for p in pagamentos or []:
        valor = float(p.get("valor") or 0)
        venc = _data(p.get("vencimento"))
        status = p.get("status")
        if status == "pago":
            pagos += 1
            total_recebido += valor
            pago_em = _data(p.get("pago_em"))
            if venc and pago_em and pago_em > venc:
                pagos_atrasados += 1
                dias_atraso_pagos.append((pago_em - venc).days)
            else:
                em_dia += 1
        elif status in ("pendente", "atrasado"):
            total_aberto += valor
            if venc and venc < hoje:
                vencidos_abertos += 1
            else:
                a_vencer += 1
    return {
        "total_cobrancas": len(pagamentos or []),
        "pagos": pagos,
        "pagos_em_dia": em_dia,
        "pagos_atrasados": pagos_atrasados,
        "percentual_em_dia": (round(em_dia * 100 / pagos, 1)
                              if pagos else None),
        "media_dias_atraso": (round(sum(dias_atraso_pagos)
                                    / len(dias_atraso_pagos), 1)
                              if dias_atraso_pagos else 0),
        "maior_atraso_dias": max(dias_atraso_pagos) if dias_atraso_pagos else 0,
        "vencidos_em_aberto": vencidos_abertos,
        "a_vencer": a_vencer,
        "total_recebido": round(total_recebido, 2),
        "total_em_aberto": round(total_aberto, 2),
    }


def dias_atraso_pagamento(pagamento, hoje=None):
    """Dias de atraso de uma cobrança (paga atrasada ou vencida aberta)."""
    hoje = hoje or date.today()
    venc = _data((pagamento or {}).get("vencimento"))
    if not venc:
        return 0
    if pagamento.get("status") == "pago":
        pago_em = _data(pagamento.get("pago_em"))
        return max(0, (pago_em - venc).days) if pago_em else 0
    if pagamento.get("status") in ("pendente", "atrasado"):
        return max(0, (hoje - venc).days)
    return 0


def resumo_manutencoes(manutencoes):
    contagem = {"aberto": 0, "em_andamento": 0, "resolvido": 0}
    for m in manutencoes or []:
        if m.get("status") in contagem:
            contagem[m["status"]] += 1
    return {"total": len(manutencoes or []), **contagem}
