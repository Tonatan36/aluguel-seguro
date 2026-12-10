"""Testes das regras de permissão entre proprietários (sem banco).

Usa cursores falsos para _dono_do_contrato e o contexto do Flask
para _sem_acesso. Rotas com banco não são cobertas aqui.
"""
from datetime import date

import server


class _CursorFalso:
    def __init__(self, linha):
        self._linha = linha
        self.sql = None
        self.args = None

    def execute(self, sql, args=None):
        self.sql = sql
        self.args = args

    def fetchone(self):
        return self._linha


def test_dono_do_contrato_dict():
    cur = _CursorFalso({"proprietario_id": "dono-1"})
    assert server._dono_do_contrato(cur, "contrato-1") == "dono-1"
    assert cur.args == ("contrato-1",)


def test_dono_do_contrato_tupla():
    cur = _CursorFalso(("dono-2",))
    assert server._dono_do_contrato(cur, "contrato-2") == "dono-2"


def test_dono_do_contrato_inexistente():
    cur = _CursorFalso(None)
    assert server._dono_do_contrato(cur, "contrato-inexistente") is None


def test_sem_acesso_devolve_403():
    with server.app.test_request_context():
        resposta, codigo = server._sem_acesso()
        assert codigo == 403
        assert resposta.get_json() == {"erro": "Sem acesso a esse registro"}


def test_vencimento_proximo_mes_respeita_dia_do_contrato():
    hoje = date.today()
    ano = hoje.year + (1 if hoje.month == 12 else 0)
    mes = 1 if hoje.month == 12 else hoje.month + 1
    assert server._vencimento_proximo_mes(10) == date(ano, mes, 10)
    assert server._vencimento_proximo_mes(None) == date(ano, mes, 10)
    assert server._vencimento_proximo_mes(0) == date(ano, mes, 10)


def test_vencimento_proximo_mes_ajusta_dia_inexistente():
    # Dia 31 num mês com 30 dias (ou fevereiro) vira o último dia do mês.
    import calendar

    resultado = server._vencimento_proximo_mes(31)
    _, ultimo = calendar.monthrange(resultado.year, resultado.month)
    assert resultado.day == ultimo
