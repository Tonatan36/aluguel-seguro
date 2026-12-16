"""Área do inquilino: sessão dele ou link com token revogável/expirável."""
from flask import Blueprint

import core
from core import *  # noqa: F401,F403 - app, helpers e imports do núcleo

bp = Blueprint("inquilino", __name__)


@bp.get("/api/inquilino/<contrato_id>")
def area_inquilino(contrato_id):
    """Área do inquilino: sessão dele, dono/admin ou link com token válido."""
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                negado = _acesso_contrato_inquilino(cur, contrato_id)
                if negado:
                    return negado
                cur.execute(
                    "select id, valor, inicio, fim, status, pdf_url, multa_atraso_pct from contratos where id=%s",
                    (contrato_id,),
                )
                contrato = cur.fetchone()
                if not contrato:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                cur.execute(
                    "select id, vencimento, valor, meio, txid, status, pago_em, "
                    "comprovante_hash, comprovante_nome "
                    "from pagamentos where contrato_id=%s order by vencimento",
                    (contrato_id,),
                )
                pagamentos = cur.fetchall()
                for pag in pagamentos:
                    pag.update(_valor_atualizado(
                        pag["valor"], pag["vencimento"], pag["status"],
                        contrato.get("multa_atraso_pct")))
        contrato.pop("multa_atraso_pct", None)
        # PDF assinado não é público: nesta área (sessão ou link com token),
        # devolve link assinado temporário só deste contrato. Recarregar
        # a página gera um link novo quando o anterior expirar.
        nome_pdf = _nome_arquivo_de_url(contrato.get("pdf_url"))
        if nome_pdf:
            contrato["pdf_url"] = _link_download_assinado(nome_pdf)
        return jsonify({"contrato": contrato, "pagamentos": pagamentos})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/inquilino/<contrato_id>/pagamentos/<pagamento_id>/pix")
def pix_inquilino(contrato_id, pagamento_id):
    """Pix Copia e Cola para o inquilino, sessão ou link com token (só do próprio contrato)."""
    negado = _acesso_pagamento_inquilino(contrato_id, pagamento_id)
    if negado:
        return negado
    if False:  # pertence já conferido em _acesso_pagamento_inquilino
        return jsonify({"erro": "Pagamento não encontrado"}), 404
    try:
        dados = _copia_e_cola_pagamento(pagamento_id)
        if not dados:
            return jsonify({"erro": "Pagamento sem Pix direto (sem txid)"}), 404
        return jsonify(dados)
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/inquilino/<contrato_id>/pagamentos/<pagamento_id>/pix/qr.png")
def pix_qr_inquilino(contrato_id, pagamento_id):
    """QR Code do Pix para o inquilino, sessão ou link com token (só do próprio contrato)."""
    negado = _acesso_pagamento_inquilino(contrato_id, pagamento_id)
    if negado:
        return negado
    if False:  # pertence já conferido em _acesso_pagamento_inquilino
        return jsonify({"erro": "Pagamento não encontrado"}), 404
    try:
        dados = _copia_e_cola_pagamento(pagamento_id)
        if not dados:
            return jsonify({"erro": "Pagamento sem Pix direto (sem txid)"}), 404
        img = qrcode.make(dados["copia_e_cola"])
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return send_file(buf, mimetype="image/png")
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/inquilino/<contrato_id>/pagamentos/<pagamento_id>/comprovante")
def comprovante_inquilino(contrato_id, pagamento_id):
    """Upload de comprovante pelo inquilino, sessão ou link com token (só do próprio contrato)."""
    negado = _acesso_pagamento_inquilino(contrato_id, pagamento_id)
    if negado:
        return negado
    if False:  # pertence já conferido em _acesso_pagamento_inquilino
        return jsonify({"erro": "Pagamento não encontrado"}), 404
    return _enviar_comprovante(pagamento_id)


@bp.get("/api/inquilino/<contrato_id>/pagamentos/<pagamento_id>/recibo.pdf")
def recibo_inquilino(contrato_id, pagamento_id):
    """Recibo de quitação para o inquilino, sessão ou link com token (só do próprio contrato e só pago)."""
    negado = _acesso_pagamento_inquilino(contrato_id, pagamento_id)
    if negado:
        return negado
    if False:  # pertence já conferido em _acesso_pagamento_inquilino
        return jsonify({"erro": "Pagamento não encontrado"}), 404
    try:
        dados = _dados_recibo(pagamento_id)
        if not dados or dados[0].get("status") != "pago":
            return jsonify({"erro": "Recibo disponível só após a confirmação do pagamento"}), 404
        pagamento, contrato, proprietario, inquilino = dados
        pdf = gerar_pdf_recibo(pagamento, contrato, proprietario, inquilino)
        return send_file(
            pdf, mimetype="application/pdf", as_attachment=True,
            download_name=f"recibo-{pagamento_id[:8]}.pdf",
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/inquilino/<contrato_id>/manutencoes")
def criar_manutencao(contrato_id):
    """Chamado de manutenção do inquilino (sessão ou link com token)."""
    dados = request.get_json(silent=True) or {}
    titulo = (dados.get("titulo") or "").strip()
    if not titulo:
        return jsonify({"erro": "Informe o título do chamado"}), 400
    try:
        fotos = validar_urls_fotos([dados.get("foto_url") or ""])
    except ValueError as exc:
        return jsonify({"erro": str(exc)}), 400
    foto_url = fotos[0] if fotos else None
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                negado = _acesso_contrato_inquilino(cur, contrato_id)
                if negado:
                    return negado
                cur.execute(
                    "insert into manutencoes (contrato_id, titulo, descricao, foto_url) "
                    "values (%s, %s, %s, %s) returning id, criado_em",
                    (contrato_id, titulo, dados.get("descricao") or None,
                     foto_url),
                )
                chamado = cur.fetchone()
                cur.execute(
                    "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                    "values (%s, 'manutencao', %s, 'inquilino')",
                    (contrato_id, f"Chamado de manutenção aberto: {titulo}"),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(chamado["id"])}), 201
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/inquilino/<contrato_id>/aceite")
def aceite_inquilino(contrato_id):
    """Aceite do inquilino logado ou pelo link com token válido."""
    return _registrar_aceite(contrato_id, "inquilino")


