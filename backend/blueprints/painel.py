"""Painel, jobs/lembretes, webhook, timeline, relatório, backup e manutenção."""
from flask import Blueprint

import core
from core import *  # noqa: F401,F403 - app, helpers e imports do núcleo

bp = Blueprint("painel", __name__)


@bp.post("/api/jobs/atualizar-atrasos")
@bp.post("/api/jobs/lembretes")
def job_atualizar_atrasos():
    """Job diário: atraso + lembretes automáticos.

    1) pendente vencido vira atrasado (+ evento na timeline);
    2) gera lembretes 3 dias antes / no vencimento / em atraso:
       e-mail de verdade só com Brevo/Resend configurado; sem
       provedor, fila com link de WhatsApp pronto (sem fingir envio).
    Protegido por CRON_TOKEN (header X-Cron-Token). Em produção
    (PORT/RENDER/APP_ENV=production) o token é OBRIGATÓRIO: sem ele
    configurado o job responde 503 e não roda — nunca fica aberto.
    Só no desenvolvimento local sem token ele roda sem header.
    Agendamento: ver README (cron externo ou GitHub Actions 1x/dia).
    """
    token = os.environ.get("CRON_TOKEN", "").strip()
    em_producao = bool(os.environ.get("PORT") or os.environ.get("RENDER")
                       or os.environ.get("APP_ENV", "").strip().lower()
                       in ("production", "producao", "prod"))
    if em_producao and not token:
        logger.error("job recusado: CRON_TOKEN não configurado em produção")
        return jsonify({
            "erro": "CRON_TOKEN não configurado no servidor. Defina a "
                    "variável CRON_TOKEN no ambiente e chame com o "
                    "header X-Cron-Token."}), 503
    if token and not hmac.compare_digest(
            request.headers.get("X-Cron-Token") or "", token):
        return jsonify({"erro": "Token inválido"}), 401
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "update pagamentos set status='atrasado' "
                    "where status='pendente' and vencimento < current_date "
                    "returning id, contrato_id, valor, vencimento"
                )
                vencidos = cur.fetchall()
                for row in vencidos:
                    cur.execute(
                        "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                        "values (%s, 'atraso', %s, 'job')",
                        (
                            row["contrato_id"],
                            f"Cobrança em atraso: R$ {float(row['valor']):.2f} vencimento {row['vencimento']}",
                        ),
                    )
                lembretes = _processar_lembretes(cur)
            conn.commit()
        logger.info("job diario: %d atraso(s), %d lembrete(s)",
                    len(vencidos), lembretes["gerados"])
        return jsonify({"ok": True, "atualizados": len(vencidos),
                        "lembretes": lembretes})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/lembretes")
def listar_lembretes():
    """Fila de lembretes do proprietário (WhatsApp pronto / e-mail)."""
    dono = _dono_id()
    if _inquilino_sessao_id() and not dono and not _logado_admin():
        return _sem_acesso()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if not _tabela_existe(cur, "lembretes_cobranca"):
                    return jsonify({"lembretes": [], "migracao_pendente": True,
                                    "email_configurado": provedor_email() is not None})
                if dono:
                    cur.execute(
                        "select l.*, i.nome as inquilino from lembretes_cobranca l "
                        "left join inquilinos i on i.id = l.inquilino_id "
                        "where l.proprietario_id=%s "
                        "order by l.criado_em desc limit 50", (dono,))
                else:
                    cur.execute(
                        "select l.*, i.nome as inquilino from lembretes_cobranca l "
                        "left join inquilinos i on i.id = l.inquilino_id "
                        "order by l.criado_em desc limit 50")
                linhas = [_serializar_linha(r) for r in cur.fetchall()]
        return jsonify({"lembretes": linhas, "migracao_pendente": False,
                        "email_configurado": provedor_email() is not None})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/webhooks/asaas")
def webhook_asaas():
    """Webhook Asaas (opcional, aluguel): marca pago quando recebido/confirmado.

    A mensalidade do proprietário NÃO usa Asaas: é Pix direto com
    confirmação manual do admin em /api/admin/assinaturas/.../confirmar.
    """
    token = os.environ.get("ASAAS_WEBHOOK_TOKEN", "").strip()
    if not token:
        return jsonify({"erro": "Webhook desativado: configure ASAAS_WEBHOOK_TOKEN"}), 401
    if request.headers.get("asaas-access-token") != token:
        return jsonify({"erro": "Token inválido"}), 401
    dados = request.get_json(silent=True) or {}
    evento = dados.get("event", "")
    pagamento_asaas = dados.get("payment", {}) or {}
    charge_id = pagamento_asaas.get("id")
    if evento not in ("PAYMENT_RECEIVED", "PAYMENT_CONFIRMED") or not charge_id:
        return jsonify({"ok": True, "ignorado": True})
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "update pagamentos set status='pago', pago_em=now() "
                    "where asaas_charge_id=%s returning id, contrato_id, valor",
                    (charge_id,),
                )
                row = cur.fetchone()
                if row:
                    cur.execute(
                        "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                        "values (%s, 'pagamento', %s, 'asaas-webhook')",
                        (
                            row["contrato_id"],
                            f"Pagamento confirmado pelo Asaas: R$ {float(row['valor']):.2f}",
                        ),
                    )
            conn.commit()
        return jsonify({"ok": True})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/timeline")
def listar_timeline():
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    cur.execute(
                        "select id, tipo, descricao, ator, criado_em "
                        "from eventos_timeline "
                        "where contrato_id in (select id from contratos where proprietario_id=%s) "
                        "or imovel_id in (select id from imoveis where proprietario_id=%s) "
                        "or (contrato_id is null and imovel_id is null) "
                        "order by criado_em desc limit 50",
                        (dono, dono),
                    )
                else:
                    cur.execute(
                        "select id, tipo, descricao, ator, criado_em "
                        "from eventos_timeline order by criado_em desc limit 50"
                    )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/dashboard")
def dashboard():
    dono = _dono_id()
    # Filtro por dono: só os dados do proprietário logado com conta própria.
    f_imovel = " where proprietario_id=%s" if dono else ""
    f_contrato = " where proprietario_id=%s" if dono else ""
    f_contrato_e = " and proprietario_id=%s" if dono else ""
    f_pag = (
        " join contratos c on c.id = pagamentos.contrato_id where c.proprietario_id=%s and"
        if dono
        else " where"
    )
    args = (dono,) if dono else ()
    cobrancas_mes_geradas = 0
    cobrancas_mes_erro = False
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                # Cobranças do mês na virada: abrir o painel gera as que
                # faltam (idempotente). Só para o proprietário dono (ou
                # modo local aberto): admin só olhando não gera cobrança
                # para todos os proprietários. Savepoint: se a geração
                # falhar, o painel abre mesmo assim e avisa no payload.
                if dono or not os.environ.get("APP_PASSWORD", "").strip():
                    cur.execute("savepoint cobrancas_mes")
                    try:
                        criadas = _gerar_cobrancas_mes_atual(cur, dono)
                        cur.execute("release savepoint cobrancas_mes")
                        cobrancas_mes_geradas = len(criadas)
                    except Exception:  # noqa: BLE001
                        cur.execute("rollback to savepoint cobrancas_mes")
                        cur.execute("release savepoint cobrancas_mes")
                        logger.exception(
                            "dashboard: falha ao gerar cobranças do mês")
                        cobrancas_mes_erro = True
                cur.execute(f"select count(*) as total from imoveis{f_imovel}", args)
                imoveis = cur.fetchone()["total"]
                if dono:
                    cur.execute(
                        "select count(*) as total from inquilinos "
                        "where id in (select inquilino_id from contratos where proprietario_id=%s)",
                        (dono,),
                    )
                else:
                    cur.execute("select count(*) as total from inquilinos")
                inquilinos = cur.fetchone()["total"]
                cur.execute(
                    f"select count(*) as total from contratos where status='assinado'{f_contrato_e}",
                    args,
                )
                contratos_ativos = cur.fetchone()["total"]
                cur.execute(f"select count(*) as total from contratos{f_contrato}", args)
                contratos_total = cur.fetchone()["total"]
                cur.execute(
                    f"select coalesce(sum(valor),0) as total from pagamentos{f_pag} "
                    "status='pendente' and date_trunc('month', vencimento) = date_trunc('month', current_date)",
                    args,
                )
                a_receber_mes = float(cur.fetchone()["total"])
                cur.execute(
                    f"select coalesce(sum(valor),0) as total from pagamentos{f_pag} "
                    "status='pago' and date_trunc('month', pago_em) = date_trunc('month', current_date)",
                    args,
                )
                recebido_mes = float(cur.fetchone()["total"])
                cur.execute(
                    f"select coalesce(sum(valor),0) as total from pagamentos{f_pag} "
                    "status='pendente' and vencimento < current_date",
                    args,
                )
                atrasado = float(cur.fetchone()["total"])
                cur.execute(
                    f"select coalesce(sum(valor),0) as total from pagamentos{f_pag} "
                    "status='atrasado'",
                    args,
                )
                atrasado_total = float(cur.fetchone()["total"])
                if dono:
                    cur.execute(
                        "select p.id, p.contrato_id, p.vencimento, p.valor, p.status, i.nome as inquilino, i.telefone as telefone_inquilino "
                        "from pagamentos p join contratos c on c.id = p.contrato_id "
                        "left join inquilinos i on i.id = c.inquilino_id "
                        "where c.proprietario_id=%s and p.status='pendente' "
                        "order by p.vencimento asc limit 5",
                        (dono,),
                    )
                else:
                    cur.execute(
                        "select p.id, p.contrato_id, p.vencimento, p.valor, p.status, i.nome as inquilino, i.telefone as telefone_inquilino "
                        "from pagamentos p left join contratos c on c.id = p.contrato_id "
                        "left join inquilinos i on i.id = c.inquilino_id "
                        "where p.status='pendente' "
                        "order by p.vencimento asc limit 5"
                    )
                proximos = cur.fetchall()
                cur.execute(
                    f"select id, fim from contratos where status='assinado'{f_contrato_e} "
                    "and fim between current_date and current_date + interval '60 days' "
                    "order by fim asc limit 10",
                    args,
                )
                vencendo = cur.fetchall()
                # Reajuste anual próximo: contrato assinado que começou há 11 a 13 meses.
                cur.execute(
                    f"select id, inicio, indice_reajuste, valor as valor_atual from contratos where status='assinado'{f_contrato_e} "
                    "and inicio between current_date - interval '13 months' and current_date - interval '11 months' "
                    "order by inicio asc limit 10",
                    args,
                )
                reajustes = cur.fetchall()
                # Alertas: vencendo em até 3 dias e vencidos, com telefone
                # para o link de WhatsApp pronto no painel.
                base_alerta = (
                    "select p.id, p.contrato_id, p.vencimento, p.valor, p.status, "
                    "i.nome as inquilino, i.telefone as telefone_inquilino "
                    "from pagamentos p join contratos c on c.id = p.contrato_id "
                    "left join inquilinos i on i.id = c.inquilino_id where "
                )
                f_dono = "c.proprietario_id=%s and " if dono else ""
                cur.execute(
                    base_alerta + f_dono +
                    "p.status='pendente' and p.vencimento between current_date "
                    "and current_date + interval '3 days' order by p.vencimento asc limit 20",
                    args,
                )
                vencendo_3 = cur.fetchall()
                cur.execute(
                    base_alerta + f_dono +
                    "p.status in ('pendente','atrasado') and p.vencimento < current_date "
                    "order by p.vencimento asc limit 20",
                    args,
                )
                vencidos = cur.fetchall()
                lembretes_pendentes = []
                if _tabela_existe(cur, "lembretes_cobranca"):
                    if dono:
                        cur.execute(
                            "select l.id, l.contrato_id, l.tipo, l.canal, l.status, "
                            "l.mensagem, l.whatsapp_url, l.criado_em, i.nome as inquilino "
                            "from lembretes_cobranca l "
                            "left join inquilinos i on i.id = l.inquilino_id "
                            "where l.proprietario_id=%s and l.status in "
                            "('aguardando_whatsapp','erro_email','sem_contato') "
                            "order by l.criado_em desc limit 20", (dono,))
                    else:
                        cur.execute(
                            "select l.id, l.contrato_id, l.tipo, l.canal, l.status, "
                            "l.mensagem, l.whatsapp_url, l.criado_em, i.nome as inquilino "
                            "from lembretes_cobranca l "
                            "left join inquilinos i on i.id = l.inquilino_id "
                            "where l.status in "
                            "('aguardando_whatsapp','erro_email','sem_contato') "
                            "order by l.criado_em desc limit 20")
                    lembretes_pendentes = [_serializar_linha(r) for r in cur.fetchall()]
                # Cards por imóvel (depois das cobranças do mês, para
                # já refletir a cobrança recém-gerada na virada).
                imoveis_detalhe = _imoveis_detalhe(cur, dono)
            # Persiste as cobranças do mês geradas acima (se houve).
            conn.commit()
        return jsonify(
            {
                "cobrancas_mes_geradas": cobrancas_mes_geradas,
                "cobrancas_mes_erro": cobrancas_mes_erro,
                "imoveis_detalhe": imoveis_detalhe,
                "lembretes_pendentes": lembretes_pendentes,
                "email_lembretes_configurado": provedor_email() is not None,
                "imoveis": imoveis,
                "inquilinos": inquilinos,
                "contratos_ativos": contratos_ativos,
                "contratos_total": contratos_total,
                "a_receber_mes": a_receber_mes,
                "recebido_mes": recebido_mes,
                "atrasado": atrasado,
                "atrasado_total": atrasado_total,
                "proximos_vencimentos": proximos,
                "contratos_vencendo": vencendo,
                "reajustes_proximos": reajustes,
                "alertas": {
                    "vencendo_3_dias": vencendo_3,
                    "vencidos": vencidos,
                    "contratos_vencendo": vencendo,
                    "reajustes_proximos": reajustes,
                },
            }
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500



@bp.get("/api/relatorio-anual")
def relatorio_anual():
    """Relatório anual de recebimentos (para o Imposto de Renda).

    GET /api/relatorio-anual?ano=2026 -> total recebido no ano, por mês
    e por inquilino (só pagamentos pagos).
    """
    dono = _dono_id()
    try:
        ano = int(request.args.get("ano") or date.today().year)
    except (TypeError, ValueError):
        return jsonify({"erro": "Ano inválido"}), 400
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                filtro = " and c.proprietario_id=%s" if dono else ""
                args = (ano, dono) if dono else (ano,)
                cur.execute(
                    "select coalesce(sum(p.valor),0) as total from pagamentos p "
                    "join contratos c on c.id = p.contrato_id "
                    "where p.status='pago' and extract(year from p.pago_em)=%s" + filtro,
                    args,
                )
                total = float(cur.fetchone()["total"])
                cur.execute(
                    "select extract(month from p.pago_em)::int as mes, "
                    "coalesce(sum(p.valor),0) as total from pagamentos p "
                    "join contratos c on c.id = p.contrato_id "
                    "where p.status='pago' and extract(year from p.pago_em)=%s" + filtro +
                    " group by mes order by mes",
                    args,
                )
                por_mes = [{"mes": int(r["mes"]), "total": float(r["total"])} for r in cur.fetchall()]
                cur.execute(
                    "select i.nome as inquilino, coalesce(sum(p.valor),0) as total "
                    "from pagamentos p join contratos c on c.id = p.contrato_id "
                    "left join inquilinos i on i.id = c.inquilino_id "
                    "where p.status='pago' and extract(year from p.pago_em)=%s" + filtro +
                    " group by i.nome order by total desc",
                    args,
                )
                por_inquilino = [
                    {"inquilino": r["inquilino"] or "sem nome", "total": float(r["total"])}
                    for r in cur.fetchall()
                ]
        return jsonify({"ano": ano, "total_recebido": total,
                        "por_mes": por_mes, "por_inquilino": por_inquilino})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/backup")
def backup():
    """Backup/exportação dos dados do proprietário (JSON).

    Conta própria exporta só os dados dela; admin (APP_PASSWORD)
    exporta tudo.
    """
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                dados = {}
                tabelas = ["proprietarios", "imoveis", "inquilinos", "contratos",
                           "pagamentos", "vistorias", "eventos_timeline"]
                if _tabela_analise_existe(cur):
                    tabelas.append("analises_inquilino")
                for extra in ("lembretes_cobranca", "aceites_contrato"):
                    if _tabela_existe(cur, extra):
                        tabelas.append(extra)
                for tabela in tabelas:
                    if tabela == "proprietarios":
                        where, args = (" where id=%s", (dono,)) if dono else ("", ())
                    elif tabela in ("imoveis", "contratos"):
                        where, args = (" where proprietario_id=%s", (dono,)) if dono else ("", ())
                    elif tabela == "inquilinos":
                        where, args = (
                            " where id in (select inquilino_id from contratos where proprietario_id=%s)",
                            (dono,)) if dono else ("", ())
                    elif tabela == "pagamentos":
                        where, args = (
                            " where contrato_id in (select id from contratos where proprietario_id=%s)",
                            (dono,)) if dono else ("", ())
                    elif tabela == "vistorias":
                        where, args = (
                            " where contrato_id in (select id from contratos where proprietario_id=%s)",
                            (dono,)) if dono else ("", ())
                    elif tabela in ("analises_inquilino", "lembretes_cobranca",
                                    "aceites_contrato"):
                        where, args = (" where proprietario_id=%s", (dono,)) if dono else ("", ())
                    else:  # eventos_timeline
                        where, args = (
                            " where contrato_id in (select id from contratos where proprietario_id=%s)"
                            " or imovel_id in (select id from imoveis where proprietario_id=%s)",
                            (dono, dono)) if dono else ("", ())
                    cur.execute(f"select * from {tabela}{where}", args)
                    dados[tabela] = [_serializar_linha(r) for r in cur.fetchall()]
        dados["_meta"] = {"app": "Aluguel Seguro", "gerado_em": date.today().isoformat()}
        return jsonify(dados)
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/manutencoes")
def listar_manutencoes():
    """Chamados de manutenção do proprietário logado (filtro por dono)."""
    dono = _dono_id()
    status = (request.args.get("status") or "").strip()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                where = "where c.proprietario_id=%s" if dono else ""
                args = [dono] if dono else []
                if status:
                    where += " and" if where else "where"
                    where += " m.status=%s"
                    args.append(status)
                cur.execute(
                    "select m.id, m.contrato_id, m.titulo, m.descricao, m.foto_url, "
                    "m.status, m.criado_em, i.nome as inquilino "
                    "from manutencoes m join contratos c on c.id = m.contrato_id "
                    "left join inquilinos i on i.id = c.inquilino_id "
                    f"{where} order by m.criado_em desc limit 50",
                    args,
                )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/manutencoes/<manutencao_id>/status")
def mudar_status_manutencao(manutencao_id):
    dono = _dono_id()
    dados = request.get_json(silent=True) or {}
    novo = (dados.get("status") or "").strip()
    if novo not in ("aberto", "em_andamento", "resolvido"):
        return jsonify({"erro": "Status precisa ser aberto, em_andamento ou resolvido"}), 400
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select m.contrato_id, m.titulo, c.proprietario_id from manutencoes m "
                    "join contratos c on c.id = m.contrato_id where m.id=%s",
                    (manutencao_id,),
                )
                row = cur.fetchone()
                if not row:
                    return jsonify({"erro": "Chamado não encontrado"}), 404
                if dono and str(row["proprietario_id"]) != str(dono):
                    return _sem_acesso()
                cur.execute(
                    "update manutencoes set status=%s where id=%s", (novo, manutencao_id)
                )
                cur.execute(
                    "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                    "values (%s, 'manutencao', %s, 'app')",
                    (row["contrato_id"], f"Chamado '{row['titulo']}' mudou para {novo}"),
                )
            conn.commit()
        return jsonify({"ok": True, "status": novo})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


# --- Aceite no app (além do gov.br) e histórico do inquilino ---

