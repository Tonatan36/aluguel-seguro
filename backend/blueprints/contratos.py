"""Contratos: CRUD, análise, gov.br, PDF/dossiê, reajuste, aceite, histórico, vistoria e link do inquilino."""
from flask import Blueprint

import core
from core import *  # noqa: F401,F403 - app, helpers e imports do núcleo

bp = Blueprint("contratos", __name__)


@bp.post("/api/contratos/<contrato_id>/link-inquilino")
def gerar_link_inquilino(contrato_id):
    """Gera link novo da área do inquilino (token revogável, expira).

    Só proprietário dono/admin. Cada geração cria um token novo;
    revogar invalida todos. Sem a migração 009, avisa o que rodar.
    """
    dono = _dono_id()
    if _inquilino_sessao_id() and not dono and not _logado_admin():
        return _sem_acesso()
    dados = request.get_json(silent=True) or {}
    try:
        dias = int(dados.get("dias") or 90)
    except (TypeError, ValueError):
        dias = 90
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                dono_contrato = _dono_do_contrato(cur, contrato_id)
                if dono_contrato is None:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                if dono and str(dono_contrato) != str(dono):
                    return _sem_acesso()
                if not _tabela_existe(cur, "tokens_link_inquilino"):
                    return jsonify({
                        "erro": "Falta a migração 009 no banco. Rode "
                                "migrations/009-token-link-inquilino.sql "
                                "no SQL Editor do Neon e tente de novo.",
                        "migracao_pendente": "009"}), 503
                token, expira = _gerar_token_link(cur, contrato_id, dias)
            conn.commit()
        base = (os.environ.get("APP_BASE_URL") or "").strip().rstrip("/")
        return jsonify({
            "ok": True,
            "link": _link_inquilino_com_token(contrato_id, token, base),
            "expira_em": expira.isoformat(),
            "aviso": "Guarde/envie este link ao inquilino: ele não é "
                     "mostrado de novo. Para invalidar, revogue o link.",
        }), 201
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.delete("/api/contratos/<contrato_id>/link-inquilino")
def revogar_link_inquilino(contrato_id):
    """Revoga todos os links ativos do inquilino deste contrato."""
    dono = _dono_id()
    if _inquilino_sessao_id() and not dono and not _logado_admin():
        return _sem_acesso()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                dono_contrato = _dono_do_contrato(cur, contrato_id)
                if dono_contrato is None:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                if dono and str(dono_contrato) != str(dono):
                    return _sem_acesso()
                if not _tabela_existe(cur, "tokens_link_inquilino"):
                    return jsonify({"ok": True, "revogados": 0,
                                    "migracao_pendente": "009"})
                cur.execute(
                    "update tokens_link_inquilino set revogado_em=now() "
                    "where contrato_id=%s and revogado_em is null "
                    "returning id", (contrato_id,))
                revogados = len(cur.fetchall())
            conn.commit()
        return jsonify({"ok": True, "revogados": revogados})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/contratos")
def listar_contratos():
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    cur.execute(
                        "select * from contratos where proprietario_id=%s order by criado_em desc limit 50",
                        (dono,),
                    )
                else:
                    cur.execute(
                        "select * from contratos order by criado_em desc limit 50"
                    )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/contratos")
def criar_contrato():
    dados = request.get_json(silent=True) or {}
    imovel_id = (dados.get("imovel_id") or "").strip()
    inquilino_id = (dados.get("inquilino_id") or "").strip()
    proprietario_id = _dono_id() or (dados.get("proprietario_id") or "").strip()
    valor = dados.get("valor")
    inicio = (dados.get("inicio") or "").strip()
    fim = (dados.get("fim") or "").strip()
    if not imovel_id or not inquilino_id or not proprietario_id:
        return jsonify({"erro": "Faltam imovel_id, inquilino_id ou proprietario_id"}), 400
    if valor in (None, "") or not inicio or not fim:
        return jsonify({"erro": "Faltam valor, inicio ou fim"}), 400
    try:
        valor = float(valor)
    except (TypeError, ValueError):
        return jsonify({"erro": "valor precisa ser número"}), 400
    if valor <= 0:
        return jsonify({"erro": "valor precisa ser maior que zero"}), 400
    if fim <= inicio:
        return jsonify({"erro": "A data de fim precisa ser depois do início"}), 400
    multa = dados.get("multa_pct")
    if multa not in (None, ""):
        try:
            multa = float(multa)
        except (TypeError, ValueError):
            return jsonify({"erro": "multa_pct precisa ser número"}), 400
    else:
        multa = None
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                bloqueio = _bloqueio_cadastro(cur, proprietario_id, "contrato")
                if bloqueio:
                    return bloqueio
                # Isolamento: imóvel precisa ser do proprietário e o
                # inquilino não pode estar ligado a outro dono.
                # Inquilino recém-cadastrado (Novo aluguel) ainda não
                # tem contrato, então passa normalmente.
                cur.execute(
                    "select proprietario_id from imoveis where id=%s",
                    (imovel_id,))
                imovel = cur.fetchone()
                if not imovel:
                    return jsonify({"erro": "Imóvel não encontrado"}), 404
                dono_imovel = (imovel["proprietario_id"]
                               if isinstance(imovel, dict) else imovel[0])
                if str(dono_imovel) != str(proprietario_id):
                    return _sem_acesso()
                tem_proprietario = _inquilino_tem_proprietario(cur)
                if tem_proprietario:
                    cur.execute(
                        "select id, proprietario_id, email from inquilinos "
                        "where id=%s", (inquilino_id,))
                else:
                    cur.execute(
                        "select id from inquilinos where id=%s", (inquilino_id,))
                inquilino = cur.fetchone()
                if not inquilino:
                    return jsonify({"erro": "Inquilino não encontrado"}), 404
                dono_inquilino = (inquilino.get("proprietario_id")
                                  if isinstance(inquilino, dict) else None)
                if dono_inquilino and str(dono_inquilino) != str(proprietario_id):
                    # Inquilino cadastrado por outro proprietário
                    # (migração 010), mesmo sem contrato ainda.
                    return _sem_acesso()
                cur.execute(
                    "select 1 from contratos where inquilino_id=%s "
                    "and proprietario_id<>%s limit 1",
                    (inquilino_id, proprietario_id))
                if cur.fetchone():
                    return _sem_acesso()
                if tem_proprietario and not dono_inquilino:
                    # Órfão antigo (admin/antes da 010): o contrato
                    # amarra ao proprietário, se o e-mail não colidir
                    # com outro inquilino do mesmo dono.
                    email_inq = (inquilino.get("email")
                                 if isinstance(inquilino, dict) else None)
                    if email_inq:
                        cur.execute(
                            "select id from inquilinos "
                            "where lower(email)=lower(%s) "
                            "and proprietario_id=%s and id<>%s limit 1",
                            (email_inq, proprietario_id, inquilino_id))
                        if cur.fetchone():
                            return jsonify({
                                "erro": "Esse e-mail já está cadastrado para "
                                        "outro inquilino seu. Confira o "
                                        "cadastro antes de criar o contrato."}), 409
                    cur.execute(
                        "update inquilinos set proprietario_id=%s "
                        "where id=%s and proprietario_id is null",
                        (proprietario_id, inquilino_id))
                cur.execute(
                    "insert into contratos "
                    "(imovel_id, inquilino_id, proprietario_id, valor, inicio, "
                    " fim, multa_pct, multa_atraso_pct, dia_vencimento, indice_reajuste, despesas, "
                    " fiador_nome, fiador_cpf, fiador_rg, reajuste_regra) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id, criado_em",
                    (
                        imovel_id,
                        inquilino_id,
                        proprietario_id,
                        valor,
                        inicio,
                        fim,
                        multa,
                        dados.get("multa_atraso_pct") or 2,
                        dados.get("dia_vencimento") or 10,
                        dados.get("indice_reajuste") or "IPCA",
                        dados.get("despesas") or None,
                        dados.get("fiador_nome") or None,
                        dados.get("fiador_cpf") or None,
                        dados.get("fiador_rg") or None,
                        dados.get("reajuste_regra") or None,
                    ),
                )
                contrato = cur.fetchone()
                cur.execute(
                    "insert into eventos_timeline "
                    "(contrato_id, tipo, descricao, ator) "
                    "values (%s, 'cadastro', %s, 'app')",
                    (
                        contrato["id"],
                        f"Contrato criado: R$ {valor:.2f} de {inicio} a {fim}",
                    ),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(contrato["id"])}), 201
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/contratos/<contrato_id>/analise-inquilino")
def obter_analise_inquilino(contrato_id):
    """Análise interna do inquilino (só proprietário/admin do contrato).

    Sem consulta paga e sem score: devolve o que foi registrado e o
    resumo em linguagem clara. Inquilino não vê análise nem decisão.
    """
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                contrato, inquilino, erro = _contrato_para_analise(cur, contrato_id, dono)
                if erro:
                    return erro
                analise = None
                migracao_pendente = not _tabela_analise_existe(cur)
                if not migracao_pendente:
                    cur.execute(
                        "select * from analises_inquilino where contrato_id=%s",
                        (contrato_id,))
                    linha = cur.fetchone()
                    analise = _serializar_linha(linha) if linha else None
                base = analise or {
                    "renda_mensal": float(inquilino["renda_mensal"])
                    if inquilino.get("renda_mensal") is not None else None,
                    "profissao": inquilino.get("profissao"),
                    "garantia_tipo": inquilino.get("garantia_tipo"),
                }
                return jsonify({
                    "contrato": {"id": str(contrato["id"]),
                                 "valor": float(contrato["valor"]),
                                 "status": contrato.get("status")},
                    "inquilino": {"id": str(inquilino.get("id") or contrato["inquilino_id"]),
                                  "nome": inquilino.get("nome"),
                                  "renda_mensal": base.get("renda_mensal"),
                                  "profissao": inquilino.get("profissao"),
                                  "garantia_tipo": inquilino.get("garantia_tipo"),
                                  "garantia_detalhe": inquilino.get("garantia_detalhe")},
                    "analise": analise,
                    "resumo": resumo_risco(base, contrato["valor"]),
                    "migracao_pendente": migracao_pendente,
                })
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc)
        return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/contratos/<contrato_id>/analise-inquilino")
def salvar_analise_inquilino(contrato_id):
    """Salva/atualiza a análise e, havendo decisão, registra na timeline.

    Restrição informada não bloqueia nada: quem decide é o proprietário
    (aceitar / aceitar com caução maior / recusar).
    """
    dono = _dono_id()
    try:
        dados = normalizar_analise(request.get_json(silent=True) or {})
    except ValueError as exc:
        return jsonify({"erro": str(exc)}), 400
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                contrato, inquilino, erro = _contrato_para_analise(cur, contrato_id, dono)
                if erro:
                    return erro
                if not _tabela_analise_existe(cur):
                    return jsonify({"erro": "Falta a migração 007 no banco. Rode "
                                            "migrations/007-analise-inquilino.sql no "
                                            "SQL Editor do Neon e tente de novo."}), 500
                cur.execute(
                    "insert into analises_inquilino "
                    "(contrato_id, proprietario_id, inquilino_id, autorizacao_consulta, "
                    " autorizacao_em, renda_mensal, profissao, garantia_tipo, caucao_valor, "
                    " referencias, documentos_recebidos, consulta_resultado, consulta_data, "
                    " consulta_observacao, decisao, decisao_em, decisao_observacao) "
                    "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,"
                    " case when %s is null then null else now() end,%s) "
                    "on conflict (contrato_id) do update set "
                    "autorizacao_consulta=excluded.autorizacao_consulta, "
                    "autorizacao_em=excluded.autorizacao_em, "
                    "renda_mensal=excluded.renda_mensal, profissao=excluded.profissao, "
                    "garantia_tipo=excluded.garantia_tipo, caucao_valor=excluded.caucao_valor, "
                    "referencias=excluded.referencias, "
                    "documentos_recebidos=excluded.documentos_recebidos, "
                    "consulta_resultado=excluded.consulta_resultado, "
                    "consulta_data=excluded.consulta_data, "
                    "consulta_observacao=excluded.consulta_observacao, "
                    "decisao=excluded.decisao, "
                    "decisao_em=case when excluded.decisao is null then null "
                    "when analises_inquilino.decisao is distinct from excluded.decisao "
                    "then now() else analises_inquilino.decisao_em end, "
                    "decisao_observacao=excluded.decisao_observacao, atualizado_em=now() "
                    "returning *",
                    (contrato_id, contrato["proprietario_id"], contrato["inquilino_id"],
                     dados["autorizacao_consulta"], dados["autorizacao_em"],
                     dados["renda_mensal"], dados["profissao"], dados["garantia_tipo"],
                     dados["caucao_valor"], dados["referencias"],
                     dados["documentos_recebidos"], dados["consulta_resultado"],
                     dados["consulta_data"], dados["consulta_observacao"],
                     dados["decisao"], dados["decisao"], dados["decisao_observacao"]),
                )
                analise = _serializar_linha(cur.fetchone())
                if dados["decisao"]:
                    descricao = ("Análise do inquilino — decisão do proprietário: "
                                 + DECISAO_ROTULOS[dados["decisao"]])
                    if dados["decisao"] == "aceitar_caucao_maior":
                        descricao += f" (caução de R$ {dados['caucao_valor']:.2f})"
                    if dados["consulta_resultado"] == "com_restricao":
                        descricao += "; consulta externa informou restrição"
                    cur.execute(
                        "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                        "values (%s, 'analise_inquilino', %s, 'proprietario')",
                        (contrato_id, descricao))
            conn.commit()
        return jsonify({"ok": True, "analise": analise,
                        "resumo": resumo_risco(dados, contrato["valor"])})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc)
        return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/vistorias")
def listar_vistorias():
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    cur.execute(
                        "select v.id, v.contrato_id, v.tipo, v.fotos_url, v.observacoes, "
                        "v.realizada_em, v.criada_em from vistorias v "
                        "join contratos c on c.id = v.contrato_id "
                        "where c.proprietario_id=%s order by v.criada_em desc limit 50",
                        (dono,),
                    )
                else:
                    cur.execute(
                        "select id, contrato_id, tipo, fotos_url, observacoes, "
                        "realizada_em, criada_em from vistorias "
                        "order by criada_em desc limit 50"
                    )
                vistorias = cur.fetchall()
                # Foto antiga com URL pública do R2 volta para a rota
                # autenticada /uploads/...; URL externa colada fica.
                for vistoria in vistorias:
                    if vistoria.get("fotos_url"):
                        vistoria["fotos_url"] = [
                            _referencia_interna_arquivo(u)
                            for u in vistoria["fotos_url"]]
                return jsonify(vistorias)
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/vistorias")
def criar_vistoria():
    dados = request.get_json(silent=True) or {}
    contrato_id = (dados.get("contrato_id") or "").strip()
    tipo = (dados.get("tipo") or "").strip()
    if not contrato_id or tipo not in ("entrada", "saida"):
        return jsonify({"erro": "Faltam contrato_id ou tipo entrada/saida"}), 400
    fotos = dados.get("fotos_url") or []
    if isinstance(fotos, str):
        fotos = [f.strip() for f in fotos.splitlines() if f.strip()]
    try:
        fotos = validar_urls_fotos(fotos)
    except ValueError as exc:
        return jsonify({"erro": str(exc)}), 400
    dono = _dono_id()
    if _inquilino_sessao_id() and not dono and not _logado_admin():
        return _sem_acesso()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                dono_contrato = _dono_do_contrato(cur, contrato_id)
                if dono_contrato is None:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                if dono and str(dono_contrato) != str(dono):
                    return _sem_acesso()
                cur.execute(
                    "insert into vistorias "
                    "(contrato_id, tipo, fotos_url, observacoes, realizada_em) "
                    "values (%s, %s, %s, %s, %s) returning id, criada_em",
                    (
                        contrato_id,
                        tipo,
                        fotos or None,
                        dados.get("observacoes") or None,
                        dados.get("realizada_em") or None,
                    ),
                )
                vistoria = cur.fetchone()
                cur.execute(
                    "insert into eventos_timeline "
                    "(contrato_id, tipo, descricao, ator) "
                    "values (%s, 'vistoria', %s, 'app')",
                    (contrato_id, f"Vistoria de {tipo} registrada"),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(vistoria["id"])}), 201
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/vistorias/<vistoria_id>/fotos")
def enviar_fotos_vistoria(vistoria_id):
    arquivos = request.files.getlist("fotos")
    if not arquivos:
        return jsonify({"erro": "Envie ao menos uma foto"}), 400
    dono = _dono_id()
    try:
        # Checagem de dono antes de salvar qualquer arquivo.
        if dono:
            with core.get_conn() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    cur.execute(
                        "select contrato_id from vistorias where id=%s", (vistoria_id,)
                    )
                    vistoria = cur.fetchone()
                    if not vistoria:
                        return jsonify({"erro": "Vistoria não encontrada"}), 404
                    dono_contrato = _dono_do_contrato(cur, vistoria["contrato_id"])
                    if dono_contrato is None or str(dono_contrato) != str(dono):
                        return _sem_acesso()
        # Valida TODAS as fotos (extensão + magic bytes) antes de
        # salvar qualquer uma: lote com arquivo disfarçado não grava
        # metade nem deixa arquivo órfão.
        validadas = []
        for arquivo in arquivos:
            if not arquivo.filename:
                continue
            conteudo = arquivo.read()
            try:
                extensao, tipo = validar_upload(
                    arquivo.filename, conteudo, {"jpg", "png", "webp"})
            except ValueError as exc:
                return jsonify({"erro": f"Uma das fotos: {exc}"}), 400
            validadas.append((conteudo, extensao, tipo))
        if not validadas:
            return jsonify({"erro": "Envie ao menos uma foto"}), 400
        urls = []
        for conteudo, extensao, tipo in validadas:
            nome = gerar_nome_arquivo("foto-vistoria", extensao)
            urls.append(salvar_arquivo(nome, conteudo, tipo))
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "update vistorias set fotos_url = coalesce(fotos_url, '{}') || %s::text[] "
                    "where id=%s returning id",
                    (urls, vistoria_id),
                )
                if not cur.fetchone():
                    return jsonify({"erro": "Vistoria não encontrada"}), 404
            conn.commit()
        return jsonify({"ok": True, "fotos": urls})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/contratos/<contrato_id>/assinatura")
def enviar_assinatura(contrato_id):
    arquivo = request.files.get("pdf_assinado")
    codigo = (request.form.get("govbr_codigo") or "").strip()
    if not arquivo or not arquivo.filename:
        return jsonify({"erro": "Envie o PDF assinado no gov.br"}), 400
    dono = _dono_id()
    try:
        conteudo_pdf = arquivo.read()
        try:
            extensao, tipo = validar_upload(
                arquivo.filename, conteudo_pdf, {"pdf"})
        except ValueError as exc:
            return jsonify({"erro": str(exc)}), 400
        # Checagem de dono antes de salvar o PDF.
        if dono:
            with core.get_conn() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    dono_contrato = _dono_do_contrato(cur, contrato_id)
                    if dono_contrato is None:
                        return jsonify({"erro": "Contrato não encontrado"}), 404
                    if str(dono_contrato) != str(dono):
                        return _sem_acesso()
        # Nome aleatório: o PDF assinado não fica em URL adivinhável
        # (antes era contrato-<8 chars do id>-assinado.pdf, público).
        nome = gerar_nome_arquivo("contrato-assinado", extensao)
        url_pdf = salvar_arquivo(nome, conteudo_pdf, tipo)
        with core.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "update contratos set pdf_url=%s, govbr_codigo_validacao=%s, "
                    "status='assinado', assinado_em=now() where id=%s returning id",
                    (url_pdf, codigo or None, contrato_id),
                )
                if not cur.fetchone():
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                cur.execute(
                    "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                    "values (%s, 'contrato_assinado', %s, 'app')",
                    (
                        contrato_id,
                        f"Contrato assinado no gov.br — código {codigo or 'sem código informado'}",
                    ),
                )
            conn.commit()
        return jsonify({"ok": True, "pdf": url_pdf})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/contratos/<contrato_id>/pdf")
def baixar_pdf_contrato(contrato_id):
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select * from contratos where id=%s",
                    (contrato_id,),
                )
                contrato = cur.fetchone()
                if not contrato:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                if dono and str(contrato["proprietario_id"]) != str(dono):
                    return _sem_acesso()
                cur.execute("select * from proprietarios where id=%s", (contrato["proprietario_id"],))
                proprietario = cur.fetchone() or {}
                cur.execute("select * from imoveis where id=%s", (contrato["imovel_id"],))
                imovel = cur.fetchone() or {}
                cur.execute("select * from inquilinos where id=%s", (contrato["inquilino_id"],))
                inquilino = cur.fetchone() or {}
        pdf = gerar_pdf_contrato(contrato, proprietario, imovel, inquilino)
        return send_file(
            pdf,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"contrato-{contrato_id[:8]}.pdf",
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/contratos/<contrato_id>/dossie.pdf")
def baixar_dossie_contrato(contrato_id):
    """Dossiê probatório do aluguel (Cláusula 9): contrato, gov.br,
    vistorias, pagamentos com hashes e linha do tempo, num só PDF."""
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("select * from contratos where id=%s", (contrato_id,))
                contrato = cur.fetchone()
                if not contrato:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                if dono and str(contrato["proprietario_id"]) != str(dono):
                    return _sem_acesso()
                cur.execute("select * from proprietarios where id=%s", (contrato["proprietario_id"],))
                proprietario = cur.fetchone() or {}
                cur.execute("select * from imoveis where id=%s", (contrato["imovel_id"],))
                imovel = cur.fetchone() or {}
                cur.execute("select * from inquilinos where id=%s", (contrato["inquilino_id"],))
                inquilino = cur.fetchone() or {}
                cur.execute(
                    "select * from vistorias where contrato_id=%s order by criada_em",
                    (contrato_id,),
                )
                vistorias = cur.fetchall()
                cur.execute(
                    "select id, vencimento, valor, meio, txid, status, pago_em, "
                    "comprovante_hash, comprovante_nome from pagamentos "
                    "where contrato_id=%s order by vencimento",
                    (contrato_id,),
                )
                pagamentos = cur.fetchall()
                cur.execute(
                    "select tipo, descricao, ator, criado_em from eventos_timeline "
                    "where contrato_id=%s order by criado_em",
                    (contrato_id,),
                )
                eventos = cur.fetchall()
                aceites = []
                if _tabela_existe(cur, "aceites_contrato"):
                    cur.execute(
                        "select papel, nome, cpf_mascarado, ip, hash_contrato, aceito_em "
                        "from aceites_contrato where contrato_id=%s order by aceito_em",
                        (contrato_id,))
                    aceites = cur.fetchall()
                analise = None
                if _tabela_analise_existe(cur):
                    cur.execute(
                        "select * from analises_inquilino where contrato_id=%s",
                        (contrato_id,))
                    analise = cur.fetchone()
        pdf = gerar_pdf_dossie(contrato, proprietario, imovel, inquilino, vistorias, pagamentos, eventos, analise=analise, aceites=aceites)
        return send_file(
            pdf,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"dossie-{contrato_id[:8]}.pdf",
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/contratos/<contrato_id>/reajuste/indice")
def previa_indice_reajuste(contrato_id):
    """Prévia do reajuste pelo índice oficial (BCB SGS), SEM aplicar.

    Devolve percentual acumulado de 12 meses, período, fonte e novo
    valor estimado. Aplicar continua exigindo confirmação explícita
    do proprietário no POST. Se a fonte falhar: 502 + fallback manual.
    """
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                contrato, erro = _contrato_reajuste(cur, contrato_id, dono)
                if erro:
                    return erro
        indice = request.args.get("indice") or contrato.get("indice_reajuste") or "IPCA"
        try:
            dados_indice = core.buscar_indice(indice)
        except ValueError as exc:
            return jsonify({"erro": str(exc), "fallback_manual": True}), 400
        except RuntimeError as exc:
            return jsonify({"erro": str(exc), "fallback_manual": True}), 502
        valor_atual = float(contrato["valor"])
        percentual = dados_indice["percentual_acumulado"]
        return jsonify({
            "ok": True, "aplicado": False,
            "valor_atual": valor_atual,
            "novo_valor": round(valor_atual * (1 + percentual / 100), 2),
            "percentual": percentual,
            **dados_indice,
            "aviso": ("Confira fonte e período. Nada foi aplicado: "
                      "o reajuste só vale após sua confirmação."),
        })
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/contratos/<contrato_id>/reajuste")
def aplicar_reajuste(contrato_id):
    """Reajuste anual, sempre com confirmação do proprietário.

    POST {"percentual": 4.5} -> só estima (manual).
    POST {"usar_indice": true} -> estima pelo índice oficial (BCB).
    POST {..., "aplicar": true, "confirmado": true} -> aplica e
    registra na timeline com índice/fonte/período quando houver.
    Sem "confirmado": true, NUNCA aplica.
    """
    dono = _dono_id()
    dados = request.get_json(silent=True) or {}
    if dados.get("aplicar") and dados.get("confirmado") is not True:
        return jsonify({"erro": "Confirme o reajuste para aplicar. "
                                "Nada foi alterado."}), 400
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                contrato, erro = _contrato_reajuste(cur, contrato_id, dono)
                if erro:
                    return erro
                dados_indice = None
                if dados.get("percentual") in (None, "") and dados.get("usar_indice"):
                    try:
                        dados_indice = core.buscar_indice(
                            dados.get("indice")
                            or contrato.get("indice_reajuste") or "IPCA")
                    except ValueError as exc:
                        return jsonify({"erro": str(exc),
                                        "fallback_manual": True}), 400
                    except RuntimeError as exc:
                        return jsonify({"erro": str(exc),
                                        "fallback_manual": True}), 502
                    percentual = dados_indice["percentual_acumulado"]
                else:
                    try:
                        percentual = float(dados.get("percentual"))
                    except (TypeError, ValueError):
                        return jsonify({"erro": "Informe o percentual do reajuste "
                                                "(ex.: 4.5) ou busque o índice oficial."}), 400
                if percentual <= -100 or percentual > 100 or percentual == 0:
                    return jsonify({"erro": "Percentual precisa ser diferente de zero "
                                            "e estar entre -100 e 100"}), 400
                valor_atual = float(contrato["valor"])
                novo_valor = round(valor_atual * (1 + percentual / 100), 2)
                if dados.get("aplicar"):
                    descricao = (f"Reajuste aplicado: R$ {valor_atual:.2f} → "
                                 f"R$ {novo_valor:.2f} ({percentual}%)")
                    if dados_indice:
                        descricao += (
                            f" pelo {dados_indice['indice']} acumulado de "
                            f"{dados_indice['periodo_inicio']} a "
                            f"{dados_indice['periodo_fim']} "
                            f"(fonte: {dados_indice['fonte']}, consultado em "
                            f"{dados_indice['consultado_em']}), confirmado "
                            "pelo proprietário")
                    else:
                        descricao += " (percentual manual, confirmado pelo proprietário)"
                    cur.execute(
                        "update contratos set valor=%s where id=%s",
                        (novo_valor, contrato_id))
                    cur.execute(
                        "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                        "values (%s, 'reajuste', %s, 'proprietario')",
                        (contrato_id, descricao))
                    conn.commit()
        resposta = {
            "ok": True, "aplicado": bool(dados.get("aplicar")),
            "valor_atual": valor_atual, "novo_valor": novo_valor,
            "percentual": percentual,
            "indice": (dados_indice or {}).get("indice")
                      or contrato.get("indice_reajuste") or "IPCA",
        }
        if dados_indice:
            resposta.update(dados_indice)
        return jsonify(resposta)
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/contratos/<contrato_id>/manutencoes")
def listar_manutencoes_contrato(contrato_id):
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                dono_contrato = _dono_do_contrato(cur, contrato_id)
                if dono_contrato is None:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                if dono and str(dono_contrato) != str(dono):
                    return _sem_acesso()
                cur.execute(
                    "select id, contrato_id, titulo, descricao, foto_url, status, criado_em "
                    "from manutencoes where contrato_id=%s order by criado_em desc",
                    (contrato_id,),
                )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.get("/api/contratos/<contrato_id>/aceite")
def status_aceite(contrato_id):
    """Status do aceite no app (proprietário dono/admin ou inquilino do contrato)."""
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                contrato, _prop, _inq = _contrato_com_partes(cur, contrato_id)
                if not contrato:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                inq_sessao = _inquilino_sessao_id()
                if dono and str(contrato["proprietario_id"]) != str(dono):
                    return _sem_acesso()
                if (inq_sessao and not dono and not _logado_admin()
                        and str(contrato["inquilino_id"]) != str(inq_sessao)):
                    return _sem_acesso()
                hash_atual = hash_contrato(contrato)
                aceites = _aceites_do_contrato(cur, contrato_id, hash_atual)
        return jsonify({
            "hash_contrato": hash_atual,
            "texto_aceite": TEXTO_ACEITE,
            "aceites": aceites or [],
            "migracao_pendente": aceites is None,
            "aviso": ("Aceite no app é registro interno complementar e "
                      "não substitui a assinatura no gov.br."),
        })
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/contratos/<contrato_id>/aceite/proprietario")
def aceite_proprietario(contrato_id):
    return _registrar_aceite(contrato_id, "proprietario")


@bp.get("/api/inquilinos/<inquilino_id>/historico")
def historico_inquilino(inquilino_id):
    """Histórico do inquilino — só proprietário dono (ou admin).

    Pagamentos em dia/atrasados com dias de atraso, manutenção e
    decisão da análise. Inquilino e outro proprietário: 403.
    """
    dono = _dono_id()
    if _inquilino_sessao_id() and not dono and not _logado_admin():
        return _sem_acesso()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select id, nome, email, telefone, garantia_tipo "
                    "from inquilinos where id=%s", (inquilino_id,))
                inquilino = cur.fetchone()
                if not inquilino:
                    return jsonify({"erro": "Inquilino não encontrado"}), 404
                if dono:
                    cur.execute(
                        "select id, valor, inicio, fim, status from contratos "
                        "where inquilino_id=%s and proprietario_id=%s "
                        "order by criado_em desc", (inquilino_id, dono))
                else:
                    cur.execute(
                        "select id, valor, inicio, fim, status from contratos "
                        "where inquilino_id=%s order by criado_em desc",
                        (inquilino_id,))
                contratos = cur.fetchall()
                if dono and not contratos:
                    return _sem_acesso()
                ids = [str(c["id"]) for c in contratos]
                pagamentos, manutencoes, analises = [], [], []
                if ids:
                    cur.execute(
                        "select id, contrato_id, vencimento, valor, status, "
                        "pago_em, comprovante_hash from pagamentos "
                        "where contrato_id = any(%s::uuid[]) "
                        "order by vencimento desc limit 200", (ids,))
                    pagamentos = cur.fetchall()
                    if _tabela_existe(cur, "manutencoes"):
                        cur.execute(
                            "select id, contrato_id, titulo, status, criado_em "
                            "from manutencoes where contrato_id = any(%s::uuid[]) "
                            "order by criado_em desc limit 50", (ids,))
                        manutencoes = cur.fetchall()
                    if _tabela_existe(cur, "analises_inquilino"):
                        cur.execute(
                            "select contrato_id, consulta_resultado, decisao, "
                            "decisao_em, decisao_observacao, caucao_valor "
                            "from analises_inquilino "
                            "where contrato_id = any(%s::uuid[]) "
                            "order by atualizado_em desc", (ids,))
                        analises = cur.fetchall()
        pagamentos_json = []
        for p in pagamentos:
            item = _serializar_linha(p)
            item["valor"] = float(p["valor"] or 0)
            item["dias_atraso"] = dias_atraso_pagamento(p)
            item["em_dia"] = (p["status"] == "pago"
                              and item["dias_atraso"] == 0)
            pagamentos_json.append(item)
        return jsonify({
            "inquilino": _serializar_linha(inquilino),
            "contratos": [_serializar_linha(c) for c in contratos],
            "resumo": resumo_pagamentos(pagamentos),
            "pagamentos": pagamentos_json,
            "manutencao_resumo": resumo_manutencoes(manutencoes),
            "manutencoes": [_serializar_linha(m) for m in manutencoes],
            "analises": [_serializar_linha(a) for a in analises],
            "aviso": ("Histórico interno do proprietário, só com o que "
                      "está registrado no app."),
        })
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


