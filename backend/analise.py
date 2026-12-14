"""Análise do inquilino — regras puras, sem consulta paga e sem score.

O app NÃO consulta Serasa/SPC nem inventa dado de crédito. O proprietário
registra o que o inquilino informou/entregou e, se ele mesmo fizer uma
consulta externa (com autorização do inquilino), o resultado que viu.
A decisão final é sempre do proprietário: aceitar, aceitar com caução
maior ou recusar — inclusive quando há restrição informada.

Consulta real (Serasa etc.) é etapa futura, paga e com autorização
expressa do inquilino; nada aqui chama provedor externo.
"""
import math
from datetime import date

CONSULTA_RESULTADOS = ("nao_consultado", "sem_restricao", "com_restricao")
DECISOES = ("aceitar", "aceitar_caucao_maior", "recusar")
GARANTIAS = ("fiador", "seguro_fianca", "caucao", "sem_garantia")
DOCUMENTOS = (
    "documento_identidade", "comprovante_renda", "comprovante_residencia",
    "referencias", "contrato_trabalho_ou_extrato",
)
DOCUMENTO_ROTULOS = {
    "documento_identidade": "Documento de identidade",
    "comprovante_renda": "Comprovante de renda",
    "comprovante_residencia": "Comprovante de residência",
    "referencias": "Referências",
    "contrato_trabalho_ou_extrato": "Contrato de trabalho ou extrato",
}
CONSULTA_ROTULOS = {
    "nao_consultado": "Não consultado",
    "sem_restricao": "Sem restrição (consulta externa informada pelo proprietário)",
    "com_restricao": "Com restrição (consulta externa informada pelo proprietário)",
}
DECISAO_ROTULOS = {
    "aceitar": "Aceitar",
    "aceitar_caucao_maior": "Aceitar com caução maior",
    "recusar": "Recusar",
}
GARANTIA_ROTULOS = {
    "fiador": "Fiador", "seguro_fianca": "Seguro fiança",
    "caucao": "Caução", "sem_garantia": "Sem garantia",
}


def _texto(dados, campo, limite=500):
    valor = dados.get(campo)
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise ValueError(f"O campo {campo} precisa ser texto")
    return valor.strip()[:limite] or None


def _numero(dados, campo, rotulo):
    valor = dados.get(campo)
    if valor in (None, ""):
        return None
    try:
        numero = float(str(valor).replace(",", "."))
    except (TypeError, ValueError):
        raise ValueError(f"{rotulo} precisa ser número")
    if not math.isfinite(numero) or numero < 0 or numero > 9999999999.99:
        raise ValueError(f"{rotulo} inválido. Confira o valor e tente de novo.")
    return round(numero, 2)


def _data(dados, campo, rotulo, hoje=None):
    valor = _texto(dados, campo, 10)
    if not valor:
        return None
    try:
        parsed = date.fromisoformat(valor[:10])
    except ValueError:
        raise ValueError(f"{rotulo} inválida. Use uma data válida.")
    if parsed > (hoje or date.today()):
        raise ValueError(f"{rotulo} não pode ser no futuro.")
    return parsed.isoformat()


def normalizar_analise(dados, hoje=None):
    """Valida o payload da tela e devolve dict pronto para gravar.

    Levanta ValueError com mensagem em pt-BR para a rota devolver 400.
    """
    if not isinstance(dados, dict):
        raise ValueError("Dados da análise inválidos")
    autorizacao = dados.get("autorizacao_consulta")
    if autorizacao is not None and not isinstance(autorizacao, bool):
        raise ValueError("Autorização da consulta precisa ser sim ou não")
    consulta = _texto(dados, "consulta_resultado", 30) or "nao_consultado"
    if consulta not in CONSULTA_RESULTADOS:
        raise ValueError("Resultado da consulta inválido")
    if consulta != "nao_consultado" and autorizacao is not True:
        raise ValueError(
            "Para registrar resultado de consulta externa, marque que o "
            "inquilino autorizou a consulta.")
    decisao = _texto(dados, "decisao", 30)
    if decisao and decisao not in DECISOES:
        raise ValueError("Decisão inválida")
    garantia = _texto(dados, "garantia_tipo", 30)
    if garantia and garantia not in GARANTIAS:
        raise ValueError("Tipo de garantia inválido")
    documentos = dados.get("documentos_recebidos") or []
    if not isinstance(documentos, list) or any(
            not isinstance(d, str) for d in documentos):
        raise ValueError("Documentos recebidos inválidos")
    documentos = [d for d in DOCUMENTOS if d in documentos]
    if len(documentos) != len(set(dados.get("documentos_recebidos") or [])):
        raise ValueError("Documento recebido desconhecido")
    caucao = _numero(dados, "caucao_valor", "Valor da caução")
    if decisao == "aceitar_caucao_maior" and not caucao:
        raise ValueError(
            "Para aceitar com caução maior, informe o valor da caução combinada.")
    return {
        "autorizacao_consulta": bool(autorizacao),
        "autorizacao_em": _data(dados, "autorizacao_em", "Data da autorização", hoje),
        "renda_mensal": _numero(dados, "renda_mensal", "Renda mensal"),
        "profissao": _texto(dados, "profissao", 120),
        "garantia_tipo": garantia,
        "caucao_valor": caucao,
        "referencias": _texto(dados, "referencias", 1000),
        "documentos_recebidos": documentos,
        "consulta_resultado": consulta,
        "consulta_data": _data(dados, "consulta_data", "Data da consulta", hoje),
        "consulta_observacao": _texto(dados, "consulta_observacao", 1000),
        "decisao": decisao,
        "decisao_observacao": _texto(dados, "decisao_observacao", 1000),
    }


def _brl(valor):
    return "R$ " + f"{float(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def resumo_risco(analise, valor_aluguel=None):
    """Resumo em linguagem clara, só com o que foi informado.

    Sem score, sem nota e sem dado de crédito inventado: cada frase diz
    de onde veio (informado pelo inquilino / consulta externa registrada
    pelo proprietário / ainda não informado).
    """
    analise = analise or {}
    pontos = []
    renda = analise.get("renda_mensal")
    aluguel = valor_aluguel
    try:
        renda = float(renda) if renda not in (None, "") else None
    except (TypeError, ValueError):
        renda = None
    try:
        aluguel = float(aluguel) if aluguel not in (None, "") else None
    except (TypeError, ValueError):
        aluguel = None
    if renda and aluguel:
        vezes = renda / aluguel
        pct = aluguel / renda * 100
        if vezes >= 3:
            pontos.append(
                f"Renda informada de {_brl(renda)} cobre o aluguel de "
                f"{_brl(aluguel)} com folga ({vezes:.1f}x o aluguel; o aluguel "
                f"é {pct:.0f}% da renda).")
        elif vezes >= 2:
            pontos.append(
                f"Renda informada de {_brl(renda)} cobre o aluguel de "
                f"{_brl(aluguel)} ({vezes:.1f}x o aluguel; o aluguel é "
                f"{pct:.0f}% da renda) — confira as outras despesas dele.")
        else:
            pontos.append(
                f"Renda informada de {_brl(renda)} é apertada para o aluguel "
                f"de {_brl(aluguel)} ({vezes:.1f}x o aluguel; o aluguel é "
                f"{pct:.0f}% da renda).")
    elif renda:
        pontos.append(f"Renda informada: {_brl(renda)} por mês.")
    else:
        pontos.append("Renda ainda não informada — peça o comprovante de renda.")

    consulta = analise.get("consulta_resultado") or "nao_consultado"
    if consulta == "com_restricao":
        pontos.append(
            "Consulta externa registrada pelo proprietário aponta restrição. "
            "Isso não decide sozinho: você pode aceitar, pedir caução maior "
            "ou recusar.")
    elif consulta == "sem_restricao":
        pontos.append(
            "Consulta externa registrada pelo proprietário não apontou restrição.")
    else:
        pontos.append(
            "Nenhuma consulta externa registrada. O app não consulta "
            "Serasa/SPC sozinho.")

    garantia = analise.get("garantia_tipo")
    caucao = analise.get("caucao_valor")
    if garantia == "caucao" and caucao:
        meses = f" ({float(caucao) / aluguel:.1f} mês(es) de aluguel)" if aluguel else ""
        pontos.append(f"Garantia: caução de {_brl(caucao)}{meses}.")
    elif garantia:
        pontos.append(f"Garantia: {GARANTIA_ROTULOS.get(garantia, garantia)}.")
    else:
        pontos.append("Garantia ainda não definida.")

    documentos = analise.get("documentos_recebidos") or []
    if documentos:
        nomes = ", ".join(DOCUMENTO_ROTULOS.get(d, d) for d in documentos)
        pontos.append(f"Documentos marcados como recebidos: {nomes}.")
    else:
        pontos.append("Nenhum documento marcado como recebido ainda.")

    decisao = analise.get("decisao")
    if decisao:
        pontos.append(
            f"Decisão do proprietário: {DECISAO_ROTULOS.get(decisao, decisao)}.")
    else:
        pontos.append("Decisão do proprietário ainda não registrada.")
    return pontos
