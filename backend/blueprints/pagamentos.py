"""Pagamentos do proprietário: cobranças, Pix, comprovante e recibo."""
from flask import Blueprint

import core
from core import *  # noqa: F401,F403 - app, helpers e imports do núcleo

bp = Blueprint("pagamentos", __name__)


@bp.get("/api/pagamentos/<pagamento_id>/recibo.pdf")
def recibo_proprietario(pagamento_id):
    """Recibo de quitação para o proprietário logado (só pago, com checagem de dono)."""
    dono = _dono_id()
    try:
        dados = _dados_recibo(pagamento_id)
        if not dados:
            return jsonify({"erro": "Pagamento não encontrado"}), 404
        pagamento, contrato, proprietario, inquilino = dados
        if dono and str(contrato.get("proprietario_id")) != str(dono):
            return _sem_acesso()
        if pagamento.get("status") != "pago":
            return jsonify({"erro": "Recibo disponível só após a confirmação do pagamento"}), 404
        pdf = gerar_pdf_recibo(pagamento, contrato, proprietario, inquilino)
        return send_file(
            pdf, mimetype="application/pdf", as_attachment=True,
            download_name=f"recibo-{pagamento_id[:8]}.pdf",
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/pagamentos")
def listar_pagamentos():
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    cur.execute(
                        "select p.id, p.contrato_id, p.vencimento, p.valor, p.meio, "
                        "p.asaas_charge_id, p.txid, p.comprovante_hash, p.comprovante_nome, "
                        "p.status, p.pago_em, p.criado_em, i.telefone as telefone_inquilino "
                        "from pagamentos p "
                        "join contratos c on c.id = p.contrato_id "
                        "left join inquilinos i on i.id = c.inquilino_id "
                        "where c.proprietario_id=%s order by p.vencimento asc limit 100",
                        (dono,),
                    )
                else:
                    cur.execute(
                        "select p.id, p.contrato_id, p.vencimento, p.valor, p.meio, "
                        "p.asaas_charge_id, p.txid, p.comprovante_hash, p.comprovante_nome, "
                        "p.status, p.pago_em, p.criado_em, i.telefone as telefone_inquilino "
                        "from pagamentos p "
                        "left join contratos c on c.id = p.contrato_id "
                        "left join inquilinos i on i.id = c.inquilino_id "
                        "order by p.vencimento asc limit 100"
                    )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/pagamentos")
def criar_pagamento():
    dados = request.get_json(silent=True) or {}
    contrato_id = (dados.get("contrato_id") or "").strip()
    vencimento = (dados.get("vencimento") or "").strip()
    valor = dados.get("valor")
    if not contrato_id or not vencimento or valor in (None, ""):
        return jsonify({"erro": "Faltam contrato_id, vencimento ou valor"}), 400
    try:
        valor = float(valor)
    except (TypeError, ValueError):
        return jsonify({"erro": "valor precisa ser número"}), 400
    if valor <= 0:
        return jsonify({"erro": "valor precisa ser maior que zero"}), 400
    meio = (dados.get("meio") or "pix").lower()
    dono = _dono_id()
    if _inquilino_sessao_id() and not dono and not _logado_admin():
        return _sem_acesso()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                # Isolamento: só cria cobrança em contrato do próprio
                # dono (admin APP_PASSWORD segue sem dono). Sem isto,
                # outro proprietário gerava Pix com a chave da vítima.
                dono_contrato = _dono_do_contrato(cur, contrato_id)
                if dono_contrato is None:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                if dono and str(dono_contrato) != str(dono):
                    return _sem_acesso()
                cur.execute(
                    "insert into pagamentos "
                    "(contrato_id, vencimento, valor, meio) "
                    "values (%s, %s, %s, %s) returning id, criado_em",
                    (contrato_id, vencimento, valor, meio),
                )
                pagamento = cur.fetchone()
                cur.execute(
                    "select * from contratos where id=%s", (contrato_id,)
                )
                contrato = cur.fetchone()
                inquilino = {}
                proprietario = {}
                imovel = {}
                if contrato:
                    cur.execute(
                        "select * from inquilinos where id=%s",
                        (contrato["inquilino_id"],),
                    )
                    inquilino = cur.fetchone() or {}
                    cur.execute(
                        "select * from proprietarios where id=%s",
                        (contrato["proprietario_id"],),
                    )
                    proprietario = cur.fetchone() or {}
                    cur.execute(
                        "select * from imoveis where id=%s",
                        (contrato["imovel_id"],),
                    )
                    imovel = cur.fetchone() or {}
            conn.commit()

        # Pix direto (prioridade do MVP): chave Pix do proprietário,
        # BR Code gerado no backend, dinheiro direto para ele.
        pix_direto = None
        chave_pix = (proprietario.get("chave_pix") or "").strip()
        if meio == "pix" and chave_pix:
            txid = gerar_txid(str(pagamento["id"]), vencimento)
            cidade = proprietario.get("cidade") or imovel.get("cidade") or "Joao Pessoa"
            copia_e_cola = gerar_copia_e_cola(
                chave_pix, proprietario.get("nome"), cidade, valor, txid
            )
            pix_direto = {"txid": txid, "copia_e_cola": copia_e_cola}
            with core.get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "update pagamentos set txid=%s where id=%s",
                        (txid, pagamento["id"]),
                    )
                    cur.execute(
                        "insert into eventos_timeline "
                        "(contrato_id, tipo, descricao, ator) "
                        "values (%s, 'pagamento', %s, 'app')",
                        (
                            contrato_id,
                            f"Pix direto gerado (txid {txid}): R$ {valor:.2f} para a chave Pix do proprietário",
                        ),
                    )
                conn.commit()
            return jsonify(
                {"ok": True, "id": str(pagamento["id"]), "pix_direto": pix_direto, "asaas": None}
            ), 201

        # Asaas sandbox (opcional): só quando a chave de teste está no .env local.
        asaas = None
        if os.environ.get("ASAAS_API_KEY", "").strip():
            customer_id = criar_cliente(inquilino)
            cobranca = criar_cobranca(
                customer_id,
                valor,
                vencimento,
                meio,
                f"Aluguel Seguro — contrato {contrato_id[:8]}",
            )
            pix = {}
            if meio == "pix":
                pix = buscar_pix_qrcode(cobranca["id"])
            asaas = {
                "id": cobranca["id"],
                "invoiceUrl": cobranca.get("invoiceUrl"),
                "bankSlipUrl": cobranca.get("bankSlipUrl"),
                "pix_payload": pix.get("payload"),
            }
            with core.get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "update pagamentos set asaas_charge_id=%s where id=%s",
                        (cobranca["id"], pagamento["id"]),
                    )
                    cur.execute(
                        "insert into eventos_timeline "
                        "(contrato_id, tipo, descricao, ator) "
                        "values (%s, 'pagamento', %s, 'app')",
                        (
                            contrato_id,
                            f"Cobrança Asaas (sandbox) criada: {cobranca['id']} — R$ {valor:.2f} vencimento {vencimento}",
                        ),
                    )
                conn.commit()
        else:
            with core.get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "insert into eventos_timeline "
                        "(contrato_id, tipo, descricao, ator) "
                        "values (%s, 'cadastro', %s, 'app')",
                        (
                            contrato_id,
                            f"Cobrança criada (sem Asaas — sem chave no .env): R$ {valor:.2f} vencimento {vencimento}",
                        ),
                    )
                conn.commit()
        resposta = {"ok": True, "id": str(pagamento["id"]), "asaas": asaas}
        return jsonify(resposta), 201
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/pagamentos/<pagamento_id>/pagar")
def pagar_pagamento(pagamento_id):
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                # Checagem de dono antes do update: o pagamento é do contrato do dono?
                cur.execute(
                    "select c.proprietario_id from pagamentos p "
                    "join contratos c on c.id = p.contrato_id where p.id=%s",
                    (pagamento_id,),
                )
                dono_pag = cur.fetchone()
                if not dono_pag:
                    return jsonify({"erro": "Pagamento não encontrado"}), 404
                if dono and str(dono_pag["proprietario_id"]) != str(dono):
                    return _sem_acesso()
                cur.execute(
                    "select p.valor, p.vencimento, p.status, c.multa_atraso_pct from pagamentos p "
                    "join contratos c on c.id = p.contrato_id where p.id=%s",
                    (pagamento_id,),
                )
                antes = cur.fetchone()
                calc = _valor_atualizado(
                    float(antes["valor"]) if antes and "valor" in antes else 0,
                    antes["vencimento"] if antes else None,
                    antes["status"] if antes else "pendente",
                    antes["multa_atraso_pct"] if antes else None) if antes else None
                # O valor original vem do update; o cálculo usa o vencimento/status de antes.
                cur.execute(
                    "update pagamentos set status='pago', pago_em=now() "
                    "where id=%s returning id, contrato_id, valor",
                    (pagamento_id,),
                )
                row = cur.fetchone()
                if not row:
                    return jsonify({"erro": "Pagamento não encontrado"}), 404
                descricao = f"Pagamento confirmado pelo proprietário: R$ {float(row['valor']):.2f}"
                if calc and calc["dias_atraso"] > 0:
                    descricao += (f" (principal R$ {calc['valor_original']:.2f} + multa "
                                  f"R$ {calc['multa']:.2f} + juros R$ {calc['juros']:.2f} "
                                  f"por {calc['dias_atraso']} dia(s) = R$ {calc['valor_atualizado']:.2f})")
                cur.execute(
                    "insert into eventos_timeline "
                    "(contrato_id, tipo, descricao, ator) "
                    "values (%s, 'pagamento', %s, 'app')",
                    (row["contrato_id"], descricao),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(row["id"])})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/pagamentos/<pagamento_id>/pix")
def pix_pagamento(pagamento_id):
    """Pix Copia e Cola — só proprietário dono (ou admin/modo local)."""
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                negado = _pagamento_acessivel_ao_dono(cur, pagamento_id)
                if negado:
                    return negado
        dados = _copia_e_cola_pagamento(pagamento_id)
        if not dados:
            return jsonify({"erro": "Pagamento sem Pix direto (sem txid)"}), 404
        return jsonify(dados)
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/pagamentos/<pagamento_id>/pix/qr.png")
def pix_qr_pagamento(pagamento_id):
    """QR do Pix — só proprietário dono (ou admin/modo local)."""
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                negado = _pagamento_acessivel_ao_dono(cur, pagamento_id)
                if negado:
                    return negado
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


@bp.post("/api/pagamentos/gerar-mensais")
def gerar_mensais():
    """Cria a cobrança do próximo mês só para contratos assinados sem cobrança naquele mês."""
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    cur.execute(
                        "select id, proprietario_id, valor, dia_vencimento from contratos "
                        "where status='assinado' and proprietario_id=%s",
                        (dono,),
                    )
                else:
                    cur.execute(
                        "select id, proprietario_id, valor, dia_vencimento from contratos "
                        "where status='assinado'"
                    )
                contratos = cur.fetchall()
                criadas = []
                for contrato in contratos:
                    vencimento = _vencimento_proximo_mes(contrato.get("dia_vencimento"))
                    # Lock por contrato+mês: dois cliques/aberturas ao
                    # mesmo tempo não duplicam a cobrança (idempotente
                    # mesmo sem unique no banco).
                    cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        (f"cobranca-mes:{contrato['id']}:"
                         f"{vencimento.year}-{vencimento.month:02d}",),
                    )
                    cur.execute(
                        "select 1 from pagamentos where contrato_id=%s "
                        "and date_trunc('month', vencimento) = date_trunc('month', current_date + interval '1 month')",
                        (contrato["id"],),
                    )
                    if cur.fetchone():
                        continue
                    cur.execute(
                        "insert into pagamentos (contrato_id, vencimento, valor, meio) "
                        "values (%s, %s, %s, 'pix') returning id",
                        (contrato["id"], vencimento, contrato["valor"]),
                    )
                    pagamento = cur.fetchone()
                    criadas.append(str(pagamento["id"]))
                    # Pix direto: gera o txid já na criação mensal.
                    cur.execute(
                        "select chave_pix from proprietarios where id=%s",
                        (contrato["proprietario_id"],),
                    )
                    prop = cur.fetchone() or {}
                    if prop.get("chave_pix"):
                        cur.execute(
                            "select vencimento from pagamentos where id=%s",
                            (pagamento["id"],),
                        )
                        venc = cur.fetchone()["vencimento"]
                        txid = gerar_txid(str(pagamento["id"]), str(venc))
                        cur.execute(
                            "update pagamentos set txid=%s where id=%s",
                            (txid, pagamento["id"]),
                        )
                    cur.execute(
                        "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                        "values (%s, 'pagamento', %s, 'app')",
                        (
                            contrato["id"],
                            "Cobrança mensal do próximo mês criada",
                        ),
                    )
            conn.commit()
        return jsonify({"ok": True, "criadas": criadas, "total": len(criadas)})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/pagamentos/<pagamento_id>/comprovante")
def enviar_comprovante(pagamento_id):
    """Comprovante pelo proprietário logado (só do contrato dele)."""
    return _enviar_comprovante(pagamento_id, exigir_dono=True)


