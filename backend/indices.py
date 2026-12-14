"""Índice de reajuste (IPCA/IGP-M) da fonte pública oficial.

Fonte: SGS do Banco Central do Brasil (api.bcb.gov.br), séries mensais
433 (IPCA) e 189 (IGP-M), variação % do mês. O percentual do reajuste
anual é o acumulado composto dos últimos 12 meses publicados.

Nada aqui aplica reajuste: só busca e calcula para o proprietário
conferir fonte/período e confirmar. Se a fonte falhar, o caminho é
informar o percentual manualmente (fallback na tela).
"""
import time
from datetime import date, datetime

SERIES = {"IPCA": 433, "IGP-M": 189, "IGPM": 189}
FONTE = "Banco Central do Brasil (SGS)"
_CACHE = {}
_CACHE_SEG = 12 * 3600


def normalizar_indice(indice):
    nome = str(indice or "IPCA").strip().upper().replace(" ", "")
    if nome in ("IGP-M", "IGPM"):
        return "IGP-M"
    if nome == "IPCA":
        return "IPCA"
    raise ValueError(
        "Índice automático só para IPCA ou IGP-M. "
        "Para outro índice, informe o percentual manualmente.")


def acumulado_12_meses(meses):
    """Acumulado composto (%) de [(data, variacao_pct), ...]."""
    fator = 1.0
    for _data, variacao in meses:
        fator *= 1 + float(variacao) / 100
    return round((fator - 1) * 100, 4)


def _parse_resposta(dados):
    meses = []
    for item in dados or []:
        try:
            d = datetime.strptime(item["data"], "%d/%m/%Y").date()
            v = float(str(item["valor"]).replace(",", "."))
        except (KeyError, TypeError, ValueError):
            continue
        meses.append((d, v))
    meses.sort(key=lambda x: x[0])
    return meses


def buscar_indice(indice, get=None, hoje=None, usar_cache=True):
    """Últimos 12 meses do índice. Devolve dict com fonte e período.

    `get` injetável para teste (mock), sem rede real.
    Levanta RuntimeError com mensagem clara se a fonte não responder.
    """
    nome = normalizar_indice(indice)
    codigo = SERIES[nome]
    agora = time.time()
    if usar_cache and nome in _CACHE and agora - _CACHE[nome][0] < _CACHE_SEG:
        return dict(_CACHE[nome][1])
    if get is None:
        import requests
        get = requests.get
    url = (f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{codigo}"
           "/dados/ultimos/12?formato=json")
    try:
        resp = get(url, timeout=15,
                   headers={"Accept": "application/json"})
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "Não consegui buscar o índice na fonte oficial agora. "
            "Informe o percentual manualmente.") from exc
    if getattr(resp, "status_code", 0) != 200:
        raise RuntimeError(
            "A fonte oficial do índice não respondeu agora. "
            "Informe o percentual manualmente.")
    try:
        meses = _parse_resposta(resp.json())
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "A fonte oficial devolveu dados que não consegui ler. "
            "Informe o percentual manualmente.") from exc
    if len(meses) < 12:
        raise RuntimeError(
            "A fonte oficial ainda não tem 12 meses para acumular. "
            "Informe o percentual manualmente.")
    meses = meses[-12:]
    resultado = {
        "indice": nome,
        "percentual_acumulado": acumulado_12_meses(meses),
        "periodo_inicio": meses[0][0].isoformat(),
        "periodo_fim": meses[-1][0].isoformat(),
        "meses": [{"mes": d.strftime("%m/%Y"), "variacao_pct": v}
                  for d, v in meses],
        "fonte": f"{FONTE}, série {codigo} ({nome}, variação mensal)",
        "fonte_url": url,
        "consultado_em": (hoje or date.today()).isoformat(),
    }
    if usar_cache:
        _CACHE[nome] = (agora, dict(resultado))
    return resultado
