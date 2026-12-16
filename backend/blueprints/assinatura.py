"""Assinatura do proprietário (planos, Pix direto, admin)."""
from flask import Blueprint

import core
from core import *  # noqa: F401,F403 - app, helpers e imports do núcleo

bp = Blueprint("assinatura", __name__)


@bp.get("/api/assinatura")
def minha_assinatura():
    """Plano atual, limite, uso, dias de teste, pendência e planos."""
    dono = _dono_id()
    planos = [
        {"id": pid, "nome": d["nome"], "preco": d["preco"],
         "limite_imoveis": d["limite_imoveis"]}
        for pid, d in PLANOS.items()
    ]
    base = {"planos": planos, "cobranca_ativada": _pix_assinatura_config() is not None}
    if not dono:
        if _logado_admin():
            # Admin (senha única) não tem assinatura própria: vê a tela,
            # os planos e as confirmações pendentes, mas não assina por
            # nenhum proprietário (checagem de dono intacta).
            return jsonify({
                **base,
                "ok": True,
                "admin": True,
                "assinatura": None,
                "imoveis_atual": None,
                "pendente": None,
                "aviso": "Você entrou como administrador (senha única), "
                         "não com uma conta de proprietário. Para ver seu "
                         "plano, gerar o QR Code e testar a assinatura, "
                         "saia e entre com o e-mail e a senha da sua conta "
                         "de proprietário. As confirmações pendentes "
                         "aparecem abaixo.",
            })
        return jsonify({**base, "erro": "Entre com sua conta de proprietário "
                        "(e-mail e senha) para ver sua assinatura"}), 401
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                linha = _linha_assinatura(cur, dono)
                imoveis_atual = _contar_imoveis(cur, dono)
        estado = estado_assinatura(linha)
        pendente = None
        if linha and linha.get("plano_pendente") in PLANOS:
            pendente = {
                "plano": linha["plano_pendente"],
                "plano_nome": PLANOS[linha["plano_pendente"]]["nome"],
                "valor": PLANOS[linha["plano_pendente"]]["preco"],
                "txid": linha.get("assinatura_txid"),
                "copia_e_cola": _copia_e_cola_assinatura(linha),
                "qr_url": "/api/assinatura/pix/qr.png",
                "comprovante_enviado": bool(linha.get("assinatura_comprovante_hash")),
                "comprovante_nome": linha.get("assinatura_comprovante_nome"),
            }
        return jsonify({
            **base,
            "ok": True,
            "assinatura": estado,
            "imoveis_atual": imoveis_atual,
            "pendente": pendente,
            "migracao_006_pendente": linha is None,
            "aviso": ("Rode a migração 006 no Neon para ativar plano, teste "
                      "e limite de imóveis." if linha is None else None),
        })
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/assinatura/assinar")
def assinar_plano():
    """Assinar/upgrade pagando Pix direto da mensalidade.

    Gera QR + Copia e Cola para a chave do ambiente e guarda o plano
    como pendente. O plano só ativa depois do comprovante e da
    confirmação manual do admin (30 dias). Sem as variáveis do Pix,
    devolve que a cobrança ainda não foi ativada — sem fingir cobrança.
    """
    dono = _dono_id()
    if not dono:
        if _logado_admin():
            return jsonify({"erro": "Você entrou como administrador (senha "
                            "única). Saia e entre com o e-mail e a senha da "
                            "sua conta de proprietário para assinar e gerar "
                            "o QR Code."}), 403
        return jsonify({"erro": "Entre com sua conta de proprietário "
                        "(e-mail e senha) para assinar"}), 401
    limitado = _limitar("assinar", 10)
    if limitado:
        return limitado
    dados = request.get_json(silent=True) or {}
    plano = (dados.get("plano") or "").strip().lower()
    if plano not in PLANOS:
        return jsonify({"erro": "Plano inválido. Escolha essencial, profissional ou premium."}), 400
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                linha = _linha_assinatura(cur, dono)
                if linha is None:
                    return jsonify({
                        "erro": "Rode a migração 006 no Neon antes de assinar "
                                "(plano/teste/limite ainda não estão ativos).",
                        "migracao_006_pendente": True,
                    }), 409
                if _pix_assinatura_config() is None:
                    return jsonify({
                        "ok": False,
                        "cobranca_ativada": False,
                        "erro": "A cobrança da mensalidade ainda não foi ativada: "
                                "nenhum Pix foi gerado e seu plano não mudou. "
                                "Seu teste grátis continua valendo.",
                    }), 503
                txid = gerar_txid_assinatura(dono)
                cur.execute(
                    "update proprietarios set plano_pendente=%s, assinatura_txid=%s, "
                    "assinatura_comprovante_hash=null, assinatura_comprovante_nome=null, "
                    "assinatura_comprovante_em=null where id=%s "
                    "returning plano_pendente, assinatura_txid",
                    (plano, txid, dono),
                )
                atualizada = cur.fetchone()
            conn.commit()
        email_enviado = _enviar_email_sistema(
            "assinatura_pendente", linha.get("email"), linha.get("nome"),
            templates_email.assinatura_pendente(
                linha.get("nome"), PLANOS[plano]["nome"],
                PLANOS[plano]["preco"],
                link_assinatura=_link_app("/assinatura.html")))
        return jsonify({
            "ok": True,
            "plano_pendente": plano,
            "valor": PLANOS[plano]["preco"],
            "txid": txid,
            "copia_e_cola": _copia_e_cola_assinatura(atualizada),
            "qr_url": "/api/assinatura/pix/qr.png",
            "email_enviado": email_enviado,
            "mensagem": "Pague o Pix da mensalidade pelo QR Code ou Copia e Cola "
                        "e envie o comprovante aqui. O plano ativa por 30 dias "
                        "depois da confirmação.",
        })
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/assinatura/pix/qr.png")
def qr_pix_assinatura():
    """QR Code do Pix da mensalidade pendente do proprietário logado."""
    dono = _dono_id()
    if not dono:
        return jsonify({"erro": "Entre com sua conta de proprietário "
                        "(e-mail e senha) para ver o QR Code da mensalidade"}), 401
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                linha = _linha_assinatura(cur, dono)
        copia_e_cola = _copia_e_cola_assinatura(linha)
        if not copia_e_cola:
            return jsonify({"erro": "Nenhuma mensalidade pendente com Pix gerado"}), 404
        img = qrcode.make(copia_e_cola)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return send_file(buf, mimetype="image/png")
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/assinatura/comprovante")
def comprovante_assinatura():
    """Comprovante do Pix da mensalidade, aguardando confirmação do admin."""
    dono = _dono_id()
    if not dono:
        return jsonify({"erro": "Entre com sua conta de proprietário "
                        "(e-mail e senha) para enviar o comprovante"}), 401
    arquivo = request.files.get("comprovante")
    if not arquivo or not arquivo.filename:
        return jsonify({"erro": "Envie o arquivo do comprovante"}), 400
    try:
        conteudo = arquivo.read()
        # Extensão + magic bytes: arquivo disfarçado é recusado, e o
        # nome gravado é aleatório (sem ID do proprietário nem original).
        extensao, tipo = validar_upload(
            arquivo.filename, conteudo, {"pdf", "jpg", "png"})
    except ValueError as exc:
        return jsonify({"erro": str(exc)}), 400
    try:
        hash_comprovante = hashlib.sha256(conteudo).hexdigest()
        nome_seguro = gerar_nome_arquivo("assinatura-comprovante", extensao)
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                linha = _linha_assinatura(cur, dono)
                if not linha or linha.get("plano_pendente") not in PLANOS:
                    return jsonify({"erro": "Escolha um plano e gere o Pix antes "
                                             "de enviar o comprovante"}), 409
                salvar_arquivo(nome_seguro, conteudo, tipo)
                cur.execute(
                    "update proprietarios set assinatura_comprovante_hash=%s, "
                    "assinatura_comprovante_nome=%s, assinatura_comprovante_em=now() "
                    "where id=%s",
                    (hash_comprovante, nome_seguro, dono),
                )
            conn.commit()
        plano = linha["plano_pendente"]
        email_enviado = _enviar_email_sistema(
            "assinatura_comprovante_recebido",
            linha.get("email"), linha.get("nome"),
            templates_email.assinatura_comprovante_recebido(
                linha.get("nome"), PLANOS[plano]["nome"],
                PLANOS[plano]["preco"]))
        return jsonify({"ok": True, "hash": hash_comprovante,
                        "email_enviado": email_enviado,
                        "mensagem": "Comprovante enviado. O plano ativa por 30 dias "
                                    "depois da confirmação."})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/admin/assinaturas/pendentes")
def admin_assinaturas_pendentes():
    """Admin: mensalidades aguardando confirmação manual."""
    if not _admin_sem_conta_propria():
        return _sem_acesso()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if not _colunas_assinatura_existem(cur):
                    return jsonify({"ok": True, "pendentes": [],
                                    "migracao_006_pendente": True})
                cur.execute(
                    "select id, nome, email, plano, assinatura_status, plano_pendente, "
                    "assinatura_txid, assinatura_comprovante_nome, "
                    "assinatura_comprovante_hash, assinatura_comprovante_em, "
                    "proximo_vencimento from proprietarios "
                    "where plano_pendente is not null "
                    "order by assinatura_comprovante_em nulls last, nome"
                )
                linhas = cur.fetchall()
        pendentes = []
        for linha in linhas:
            plano = linha.get("plano_pendente")
            pendentes.append({
                "proprietario_id": str(linha["id"]),
                "nome": linha.get("nome"),
                "email": linha.get("email"),
                "plano_atual": linha.get("plano"),
                "plano_pendente": plano,
                "valor": PLANOS[plano]["preco"] if plano in PLANOS else None,
                "txid": linha.get("assinatura_txid"),
                "comprovante_enviado": bool(linha.get("assinatura_comprovante_hash")),
                "comprovante_nome": linha.get("assinatura_comprovante_nome"),
                "comprovante_em": (linha["assinatura_comprovante_em"].isoformat()
                                    if linha.get("assinatura_comprovante_em") else None),
            })
        return jsonify({"ok": True, "pendentes": pendentes})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/admin/assinaturas/<proprietario_id>/confirmar")
def admin_confirmar_assinatura(proprietario_id):
    """Admin confirma o Pix recebido: ativa o plano pendente por 30 dias.

    Renovação antecipada soma 30 dias ao vencimento atual, se ele ainda
    estiver no futuro. Proprietário com conta própria não confirma (403).
    """
    if not _admin_sem_conta_propria():
        return _sem_acesso()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                linha = _linha_assinatura(cur, proprietario_id)
                if not linha:
                    return jsonify({"erro": "Proprietário não encontrado ou "
                                             "migração 006 pendente"}), 404
                plano = linha.get("plano_pendente")
                if plano not in PLANOS:
                    return jsonify({"erro": "Nenhuma mensalidade pendente para confirmar"}), 409
                vencimento = proximo_vencimento_apos_pagamento(
                    linha.get("proximo_vencimento"))
                cur.execute(
                    "update proprietarios set plano=%s, assinatura_status='ativo', "
                    "proximo_vencimento=%s, plano_pendente=null, "
                    "assinatura_confirmada_em=now() where id=%s",
                    (plano, vencimento, proprietario_id),
                )
            conn.commit()
        email_enviado = _enviar_email_sistema(
            "assinatura_ativada", linha.get("email"), linha.get("nome"),
            templates_email.assinatura_ativada(
                linha.get("nome"), PLANOS[plano]["nome"], vencimento,
                link_assinatura=_link_app("/assinatura.html")))
        return jsonify({"ok": True, "plano": plano,
                        "proximo_vencimento": vencimento.isoformat(),
                        "email_enviado": email_enviado,
                        "mensagem": f"Plano {PLANOS[plano]['nome']} ativo até "
                                    f"{vencimento.isoformat()}."})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/admin/assinaturas/<proprietario_id>/recusar")
def admin_recusar_assinatura(proprietario_id):
    """Admin recusa/limpa uma pendência (ex.: comprovante errado)."""
    if not _admin_sem_conta_propria():
        return _sem_acesso()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if not _colunas_assinatura_existem(cur):
                    return jsonify({"erro": "Migração 006 pendente"}), 409
                linha = _linha_assinatura(cur, proprietario_id)
                cur.execute(
                    "update proprietarios set plano_pendente=null, assinatura_txid=null, "
                    "assinatura_comprovante_hash=null, assinatura_comprovante_nome=null, "
                    "assinatura_comprovante_em=null where id=%s returning id",
                    (proprietario_id,),
                )
                if not cur.fetchone():
                    return jsonify({"erro": "Proprietário não encontrado"}), 404
            conn.commit()
        email_enviado = False
        if linha and linha.get("plano_pendente") in PLANOS:
            email_enviado = _enviar_email_sistema(
                "assinatura_recusada", linha.get("email"), linha.get("nome"),
                templates_email.assinatura_recusada(
                    linha.get("nome"),
                    PLANOS[linha["plano_pendente"]]["nome"],
                    link_assinatura=_link_app("/assinatura.html")))
        return jsonify({"ok": True, "email_enviado": email_enviado,
                        "mensagem": "Pendência limpa. O proprietário "
                                    "pode gerar um Pix novo."})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


