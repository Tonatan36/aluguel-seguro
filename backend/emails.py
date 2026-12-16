"""Templates dos e-mails do sistema — texto puro, sem envio aqui.

Eventos cobertos: boas-vindas (proprietário e inquilino), vencimento
(3 dias antes e no dia), atraso, comprovante de pagamento recebido e
assinatura do proprietário (mensalidade pendente, comprovante recebido,
plano ativado e pendência recusada).

Quem envia é ``lembretes.enviar_email``: só sai e-mail de verdade com
BREVO_API_KEY ou RESEND_API_KEY + EMAIL_FROM no ambiente. Sem provedor,
nenhum envio é fingido — as rotas devolvem ``enviado: false`` e o
evento continua registrado no app (painel/timeline), como antes.

Nenhum template leva senha, chave Pix nem Pix Copia e Cola: o e-mail
avisa e aponta para o app, onde a pessoa logada vê o que precisa.
"""
from datetime import date, datetime


def _primeiro_nome(nome):
    partes = (nome or "").strip().split()
    return partes[0] if partes else ""


def _saudacao(nome):
    primeiro = _primeiro_nome(nome)
    return f"Olá, {primeiro}!" if primeiro else "Olá!"


def _brl(valor):
    try:
        return f"R$ {float(valor or 0):.2f}".replace(".", ",")
    except (TypeError, ValueError):
        return "R$ 0,00"


def _data_br(valor):
    if valor is None:
        return ""
    if isinstance(valor, datetime):
        valor = valor.date()
    if isinstance(valor, date):
        return valor.strftime("%d/%m/%Y")
    texto = str(valor)[:10]
    try:
        return date.fromisoformat(texto).strftime("%d/%m/%Y")
    except ValueError:
        return texto


def _montar(assunto, linhas, link=None, rotulo_link=None):
    corpo = [linha for linha in linhas if linha]
    if link:
        corpo.append("")
        corpo.append(f"{rotulo_link or 'Acesse aqui'}: {link}")
    corpo.append("")
    corpo.append("— Aluguel Seguro: contrato, Pix direto e vistoria, "
                 "tudo registrado.")
    return {"assunto": assunto, "texto": "\n".join(corpo)}


def boas_vindas_proprietario(nome, link_app=None):
    """Cadastro de proprietário concluído (30 dias de teste no Essencial)."""
    return _montar(
        "Bem-vindo ao Aluguel Seguro — 30 dias de teste grátis",
        [
            _saudacao(nome),
            "",
            "Sua conta de proprietário foi criada. Você começa com "
            "30 dias de teste grátis no plano Essencial (até 3 imóveis), "
            "sem cartão e sem plano grátis permanente: depois do teste, "
            "a mensalidade é por Pix direto, só se você quiser continuar.",
            "",
            "Primeiros passos: cadastre o imóvel, o inquilino e o "
            "contrato; assine pelo gov.br, faça a vistoria de entrada "
            "com fotos e crie o acesso do inquilino. Todo mês a "
            "cobrança vem pronta com Pix direto para a sua chave.",
        ],
        link=link_app, rotulo_link="Entrar no Aluguel Seguro")


def boas_vindas_inquilino(nome, link_login=None):
    """Login do inquilino criado pelo proprietário (sem senha no e-mail)."""
    return _montar(
        "Seu acesso ao Aluguel Seguro foi criado",
        [
            _saudacao(nome),
            "",
            "O proprietário criou seu acesso ao Aluguel Seguro. Lá você "
            "vê só os seus pagamentos, paga o aluguel pelo Pix, envia "
            "o comprovante, baixa o recibo depois da confirmação e "
            "pode pedir manutenção.",
            "",
            "A senha inicial foi definida pelo proprietário e não vai "
            "por e-mail: peça a ele, entre e troque a senha na sua área.",
        ],
        link=link_login, rotulo_link="Entrar como inquilino")


def vencimento_inquilino(tipo, nome, valor, vencimento, link_area=None):
    """Lembrete de vencimento: tipo '3_dias_antes' ou 'vencimento'."""
    if tipo == "3_dias_antes":
        assunto = "Lembrete: seu aluguel vence em 3 dias"
        frase = (f"Lembrete: o aluguel de {_brl(valor)} vence em 3 dias, "
                 f"em {_data_br(vencimento)}.")
    else:
        assunto = "Hoje vence o seu aluguel"
        frase = (f"Hoje vence o aluguel de {_brl(valor)} "
                 f"({_data_br(vencimento)}).")
    return _montar(
        assunto + " — Aluguel Seguro",
        [
            _saudacao(nome),
            "",
            frase,
            "Pague pelo Pix na sua área do inquilino e envie o "
            "comprovante por lá: fica tudo registrado, com recibo "
            "depois que o proprietário confirmar.",
        ],
        link=link_area, rotulo_link="Pagar pelo Pix aqui")


def atraso_inquilino(nome, valor, vencimento, link_area=None):
    """Lembrete de cobrança vencida e ainda em aberto."""
    return _montar(
        "Aluguel vencido em aberto — Aluguel Seguro",
        [
            _saudacao(nome),
            "",
            f"O aluguel de {_brl(valor)} venceu em "
            f"{_data_br(vencimento)} e ainda está em aberto. O valor "
            "atualizado (com multa e juros do contrato, se houver) "
            "aparece no Pix da sua área do inquilino.",
            "Se você já pagou, envie o comprovante por lá para o "
            "proprietário confirmar e liberar seu recibo.",
        ],
        link=link_area, rotulo_link="Ver e pagar aqui")


def comprovante_recebido_proprietario(nome_proprietario, nome_inquilino,
                                      valor, vencimento, link_painel=None):
    """Inquilino enviou comprovante: proprietário confere e confirma."""
    quem = _primeiro_nome(nome_inquilino) or "O inquilino"
    return _montar(
        "Comprovante de aluguel recebido — confira e confirme",
        [
            _saudacao(nome_proprietario),
            "",
            f"{quem} enviou o comprovante do aluguel de {_brl(valor)} "
            f"(vencimento {_data_br(vencimento)}).",
            "Confira o valor na sua conta e, estando certo, confirme "
            "o pagamento no app: só aí o recibo do inquilino é "
            "liberado. O comprovante fica guardado com hash SHA-256 "
            "no dossiê do contrato.",
        ],
        link=link_painel, rotulo_link="Conferir no painel")


def assinatura_pendente(nome, plano_nome, valor, link_assinatura=None):
    """Mensalidade gerada (Pix pendente) — sem chave/Copia e Cola aqui."""
    return _montar(
        f"Mensalidade do plano {plano_nome} gerada — Aluguel Seguro",
        [
            _saudacao(nome),
            "",
            f"Você escolheu o plano {plano_nome} ({_brl(valor)}/mês). "
            "O QR Code e o Pix Copia e Cola da mensalidade estão na "
            "tela Minha assinatura, dentro do app.",
            "Depois de pagar, envie o comprovante na mesma tela. O "
            "plano ativa por 30 dias após a confirmação do pagamento "
            "— sem cartão e sem renovação automática.",
        ],
        link=link_assinatura, rotulo_link="Pagar em Minha assinatura")


def assinatura_comprovante_recebido(nome, plano_nome, valor):
    """Comprovante da mensalidade enviado, aguardando confirmação."""
    return _montar(
        "Comprovante da mensalidade recebido — Aluguel Seguro",
        [
            _saudacao(nome),
            "",
            f"Recebemos o comprovante da mensalidade do plano "
            f"{plano_nome} ({_brl(valor)}). Ele está aguardando a "
            "confirmação do pagamento.",
            "Assim que confirmar, o plano ativa por 30 dias e você "
            "recebe outro e-mail avisando. Se algo estiver errado, "
            "avisamos para você gerar um Pix novo.",
        ])


def assinatura_ativada(nome, plano_nome, proximo_vencimento,
                       link_assinatura=None):
    """Admin confirmou o Pix: plano ativo por 30 dias."""
    ate = _data_br(proximo_vencimento)
    return _montar(
        f"Plano {plano_nome} ativo — Aluguel Seguro",
        [
            _saudacao(nome),
            "",
            f"Pagamento confirmado: seu plano {plano_nome} está ativo"
            + (f" até {ate}." if ate else "."),
            "Perto do vencimento, renove em Minha assinatura pagando "
            "a mensalidade por Pix direto. Sem renovação automática: "
            "se não renovar, você continua vendo tudo e o Pix do "
            "inquilino funciona, só cadastrar imóvel/contrato novo "
            "fica pausado até regularizar.",
        ],
        link=link_assinatura, rotulo_link="Ver Minha assinatura")


def assinatura_recusada(nome, plano_nome, link_assinatura=None):
    """Pendência recusada/limpa pelo admin: gerar Pix novo."""
    return _montar(
        "Pendência da mensalidade recusada — Aluguel Seguro",
        [
            _saudacao(nome),
            "",
            f"A pendência do plano {plano_nome} foi recusada/limpa "
            "(por exemplo, comprovante que não confere com o valor). "
            "Nenhum plano foi ativado e nada foi cobrado de novo.",
            "Quando quiser, gere um Pix novo em Minha assinatura, "
            "pague e envie o comprovante outra vez.",
        ],
        link=link_assinatura, rotulo_link="Gerar Pix novo")
