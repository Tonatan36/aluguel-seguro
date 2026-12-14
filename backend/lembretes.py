"""Lembretes automáticos de cobrança — regras puras + envio de e-mail.

Honestidade do desenho:
- E-mail só sai se houver provedor configurado no ambiente
  (BREVO_API_KEY ou RESEND_API_KEY + EMAIL_FROM). Sem isso, nenhum
  envio é fingido: o lembrete entra na fila com link de WhatsApp
  pronto para o proprietário tocar e enviar, ou como "sem contato".
- WhatsApp aqui NÃO é envio automático: é link wa.me pronto. Envio
  automático de WhatsApp exigiria API oficial/gateway pago.
"""
import os
import re
from datetime import date, datetime
from urllib.parse import quote

TIPOS = ("3_dias_antes", "vencimento", "atraso")

_ROTULOS = {
    "3_dias_antes": "Lembrete de vencimento (3 dias antes)",
    "vencimento": "Lembrete de vencimento (no dia)",
    "atraso": "Lembrete de atraso",
}


def _data(valor):
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    return date.fromisoformat(str(valor)[:10])


def tipo_lembrete(vencimento, status, hoje=None):
    """Tipo de lembrete devido hoje, ou None.

    Só cobrança em aberto (pendente/atrasado): 3 dias antes, no dia
    do vencimento, ou em atraso (primeira vez que o job vê vencida;
    a fila tem chave única por pagamento+tipo, então não repete).
    """
    if status not in ("pendente", "atrasado"):
        return None
    hoje = hoje or date.today()
    dias = (_data(vencimento) - hoje).days
    if dias == 3:
        return "3_dias_antes"
    if dias == 0:
        return "vencimento"
    if dias < 0:
        return "atraso"
    return None


def _brl(valor):
    return f"R$ {float(valor or 0):.2f}".replace(".", ",")


def _data_br(valor):
    d = _data(valor)
    return d.strftime("%d/%m/%Y")


def mensagem_lembrete(tipo, nome_inquilino, valor, vencimento, link_area=None):
    nome = (nome_inquilino or "").strip().split(" ")[0] if nome_inquilino else ""
    saudacao = f"Olá, {nome}!" if nome else "Olá!"
    if tipo == "3_dias_antes":
        texto = (f"{saudacao} Lembrete: o aluguel de {_brl(valor)} vence em "
                 f"3 dias, em {_data_br(vencimento)}.")
    elif tipo == "vencimento":
        texto = (f"{saudacao} Hoje vence o aluguel de {_brl(valor)} "
                 f"({_data_br(vencimento)}).")
    else:
        texto = (f"{saudacao} O aluguel de {_brl(valor)} venceu em "
                 f"{_data_br(vencimento)} e ainda está em aberto.")
    if link_area:
        texto += f" Pague pelo Pix aqui: {link_area}"
    return texto


def telefone_whatsapp(telefone):
    """Só dígitos com 55 na frente, ou None se não der para usar."""
    digitos = re.sub(r"\D", "", str(telefone or ""))
    if digitos.startswith("55") and len(digitos) in (12, 13):
        return digitos
    if len(digitos) in (10, 11):
        return "55" + digitos
    return None


def link_whatsapp(telefone, mensagem):
    fone = telefone_whatsapp(telefone)
    if not fone:
        return None
    return f"https://wa.me/{fone}?text={quote(mensagem)}"


def provedor_email(env=None):
    """'brevo', 'resend' ou None (desligado sem chave + remetente)."""
    env = os.environ if env is None else env
    if not (env.get("EMAIL_FROM") or "").strip():
        return None
    if (env.get("BREVO_API_KEY") or "").strip():
        return "brevo"
    if (env.get("RESEND_API_KEY") or "").strip():
        return "resend"
    return None


def _remetente(env):
    bruto = (env.get("EMAIL_FROM") or "").strip()
    m = re.match(r"^(.*?)\s*<([^>]+)>$", bruto)
    if m:
        return (m.group(1).strip() or "Aluguel Seguro"), m.group(2).strip()
    return "Aluguel Seguro", bruto


def enviar_email(destinatario, nome_destinatario, assunto, texto,
                 env=None, post=None):
    """Envia pelo provedor configurado. Devolve (ok, detalhe).

    Sem provedor: (False, 'sem_provedor') e NENHUMA chamada de rede.
    `post` é injetável para teste (mock), sem rede real.
    """
    env = os.environ if env is None else env
    provedor = provedor_email(env)
    if not provedor:
        return False, "sem_provedor"
    if not destinatario or "@" not in str(destinatario):
        return False, "sem_email"
    if post is None:
        import requests
        post = requests.post
    nome_rem, email_rem = _remetente(env)
    try:
        if provedor == "brevo":
            resp = post(
                "https://api.brevo.com/v3/smtp/email",
                headers={"api-key": env["BREVO_API_KEY"].strip(),
                         "Content-Type": "application/json",
                         "Accept": "application/json"},
                json={
                    "sender": {"name": nome_rem, "email": email_rem},
                    "to": [{"email": destinatario,
                            "name": nome_destinatario or destinatario}],
                    "subject": assunto,
                    "textContent": texto,
                },
                timeout=15,
            )
        else:
            resp = post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {env['RESEND_API_KEY'].strip()}",
                         "Content-Type": "application/json"},
                json={
                    "from": f"{nome_rem} <{email_rem}>",
                    "to": [destinatario],
                    "subject": assunto,
                    "text": texto,
                },
                timeout=15,
            )
    except Exception as exc:  # noqa: BLE001 - erro vira status na fila
        return False, f"erro_rede: {type(exc).__name__}"
    status = getattr(resp, "status_code", 0)
    if 200 <= status < 300:
        return True, provedor
    return False, f"erro_provedor_http_{status}"


def decidir_canal(email_inquilino, telefone_inquilino, env=None):
    """Canal/status inicial do lembrete, sem fingir envio.

    - provedor + e-mail do inquilino -> tentar e-mail de verdade
    - senão, telefone válido -> fila aguardando WhatsApp (link pronto)
    - senão -> sem contato (fica registrado, proprietário resolve)
    """
    if provedor_email(env) and email_inquilino and "@" in str(email_inquilino):
        return "email", "tentar_email"
    if telefone_whatsapp(telefone_inquilino):
        return "whatsapp", "aguardando_whatsapp"
    return "nenhum", "sem_contato"


def rotulo_tipo(tipo):
    return _ROTULOS.get(tipo, "Lembrete de cobrança")
